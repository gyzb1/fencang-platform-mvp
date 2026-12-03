#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
月度回测：模型 vs 现有系统 vs 实际销量（调用 fencang_core，与线上分仓同一份算法）。

口径：
  · 对 2026 每个交货月 M、每个当月有销量的 SKU：
      下单时点 asof = M − 生产周期(大类) − data_lag，用截至 asof 的数据算比例；
      模型分配 = 比例 × 当月该 SKU 实际总销量（"假如当时按实际总量下单，会怎么拆仓"）。
  · 现有系统分配 = 该 SKU 历史库存占比 × 当月实际总数（代理口径，来自 inventory_wh_avg）。
  · 只在「现有系统可比」的行上算指标（该 SKU 有库存占比）。

取整（--rounding）：
  largest_remainder  与线上分仓一致，每个 SKU 的仓合计 == 实际总量（默认，正式口径）
  v4_round           复刻 V4 export_monthly_allocation：逐仓独立 round()，合计可能差几件

规则（--rules）：
  none    只评估模型比例（默认；衡量模型贴合实际销量的能力）
  config  叠加当前配置里的比例层规则（geo / 地区权重 / 仓合并），评估规则的影响；
          可用 --geo on|off、--region conservative|full|off 临时覆盖开关做方案对比
          （取代 V4 apply_region_reweight.py 的离线评估）

指标：
  准确度  绝对差异 Σ|分配 − 实际|，越小越贴合；改善率 = (现有 − 模型) / 现有
  口径A   Σ max(实际 − 分配, 0) × 该仓跨仓溢价(元/件)，即缺口需要跨仓发货的运费代价

用法：
  ./venv/bin/python offline/evaluate/backtest.py --months 2026-01:2026-08
  ... --source v4 --rounding v4_round --out <目录>   # 用 V4 缓存、V4 取整，与 V4 对照
  ... --data-dir <产物包> --model-dir <旧模型目录>     # 旧模型 × 新数据：平台训练时与生效模型对照
"""
import argparse
from dataclasses import replace
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from fencang_core import Allocator                         # noqa: E402
from fencang_core.io import master, seed, v4_cache          # noqa: E402
from fencang_core.rounding import largest_remainder         # noqa: E402
from offline import settings                                # noqa: E402
from offline.common import WarehouseMap                     # noqa: E402

DETAIL_COLS = ["SKU", "大类", "中类", "小类", "仓", "模型分配", "实际销量", "现有系统分配"]


def parse_months(spec):
    """'2026-01:2026-08' 或 '2026-03' → [ym, ...]（ym = 年*12 + 月）。"""
    def ym(s):
        y, m = s.strip().split("-")
        return int(y) * 12 + int(m)
    if ":" in spec:
        a, b = spec.split(":")
        return list(range(ym(a), ym(b) + 1))
    return [ym(spec)]


def load_current_system(path, model_codes):
    """现有系统代理：SKU × 仓 历史库存合计（行内占比在用时再算）。"""
    inv = pd.read_pickle(path)
    return (inv.groupby(["sku", "wh"])["total_inventory"].sum()
            .unstack(fill_value=0).reindex(columns=model_codes, fill_value=0))


def load_premium(path):
    prem = pd.read_pickle(path)
    return {r["仓"]: float(r["溢价元/件_kg等效"]) for _, r in prem.iterrows()}


def actual_sales(art, ym):
    """当月 SKU × 仓 实际销量（按 SKU 排序，与 V4 pivot 口径一致）。"""
    m = art.monthly
    sub = m[m.ym == ym]
    return (sub.groupby(["sku", "wh"])["sales_qty"].sum()
            .unstack("wh").reindex(columns=art.model_codes).fillna(0))


def month_detail(alloc, ym, current, rounding, apply_rules):
    art, names = alloc.art, alloc.names
    act = actual_sales(art, ym)
    rows = []
    for sku, arow in act.iterrows():
        tot = float(arow.sum())
        if tot <= 0:
            continue
        meta = art.sku_meta.loc[sku] if sku in art.sku_meta.index else None
        dalei = meta.get("dalei", "") if meta is not None else ""
        zhonglei = meta.get("zhonglei", "") if meta is not None else ""
        xiaolei = meta.get("xiaolei", "") if meta is not None else ""
        asof = ym - alloc.lead_of(dalei) - art.hp.data_lag
        r = alloc.ratio(sku, dalei, zhonglei, xiaolei, asof, apply_rules=apply_rules)[0]

        if rounding == "v4_round":
            model = [round(r[j] * tot) for j in range(len(names))]
        else:
            model = [int(x) for x in largest_remainder(r, int(round(tot)))]

        ir = None
        if sku in current.index:
            iv = current.loc[sku].values.astype(float)
            if iv.sum() > 0:
                ir = iv / iv.sum()
        for j, wc in enumerate(art.model_codes):
            rows.append({"SKU": sku, "大类": dalei, "中类": zhonglei, "小类": xiaolei,
                         "仓": names[j], "模型分配": model[j], "实际销量": int(arow[wc]),
                         "现有系统分配": round(ir[j] * tot) if ir is not None else None})
    return pd.DataFrame(rows, columns=DETAIL_COLS)


def accuracy(df, by=None):
    comp = df[df["现有系统分配"].notna()]

    def agg(g):
        m_abs = float((g["模型分配"] - g["实际销量"]).abs().sum())
        e_abs = float((g["现有系统分配"] - g["实际销量"]).abs().sum())
        return pd.Series({"实际销量": int(g["实际销量"].sum()), "模型分配": int(g["模型分配"].sum()),
                          "现有分配": int(g["现有系统分配"].sum()),
                          "模型绝对差异": int(m_abs), "现有绝对差异": int(e_abs),
                          "改善率": round((e_abs - m_abs) / e_abs, 4) if e_abs else 0.0,
                          "行数": int(len(g))})
    if by is None:
        return agg(comp).to_frame().T
    return comp.groupby(by, sort=False).apply(agg, include_groups=False).reset_index()


def cost_a(df, premium):
    comp = df[df["现有系统分配"].notna()]
    p = comp["仓"].map(premium)
    return {"现有": round(float(((comp["实际销量"] - comp["现有系统分配"]).clip(lower=0) * p).sum())),
            "模型": round(float(((comp["实际销量"] - comp["模型分配"]).clip(lower=0) * p).sum()))}


def run(alloc, months, current, premium, rounding="largest_remainder", apply_rules=False, log=print):
    frames = {}
    for ym in months:
        t = time.time()
        label = alloc.art.ym_label(ym)
        frames[label] = month_detail(alloc, ym, current, rounding, apply_rules)
        log(f"  {label}: {frames[label]['SKU'].nunique():,} 个 SKU  {time.time() - t:.1f}s")
    allrows = pd.concat([d.assign(月份=k) for k, d in frames.items()], ignore_index=True)
    cost = [{"月份": k, **cost_a(d, premium)} for k, d in frames.items()]
    cost.append({"月份": "合计", "现有": sum(c["现有"] for c in cost), "模型": sum(c["模型"] for c in cost)})
    return {
        "detail": frames,
        "overall": accuracy(allrows),
        "by_month": accuracy(allrows, "月份"),
        "by_wh": accuracy(allrows, "仓"),
        "by_dalei": accuracy(allrows, "大类"),
        "cost_a": pd.DataFrame(cost),
    }


def save(res, out_dir, meta):
    out_dir = Path(out_dir)
    (out_dir / "明细").mkdir(parents=True, exist_ok=True)
    for k, d in res["detail"].items():
        d.to_csv(out_dir / "明细" / f"{k}.csv", index=False, encoding="utf-8-sig")
    for name in ("overall", "by_month", "by_wh", "by_dalei", "cost_a"):
        res[name].to_csv(out_dir / f"{name}.csv", index=False, encoding="utf-8-sig")
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="月度回测（调用 fencang_core）")
    ap.add_argument("--months", required=True, help="如 2026-01:2026-08")
    ap.add_argument("--rounding", choices=["largest_remainder", "v4_round"], default="largest_remainder")
    ap.add_argument("--rules", choices=["none", "config"], default="none")
    ap.add_argument("--geo", choices=["on", "off"], help="临时覆盖配置里的 geo 开关（需配合 --rules config）")
    ap.add_argument("--region", choices=["conservative", "full", "off"],
                    help="临时覆盖地区归属权重：口径或 off（需配合 --rules config）")
    ap.add_argument("--source", choices=["workspace", "v4"], default="workspace",
                    help="模型产物与缓存来源：workspace=离线工作目录（默认），v4=初始模型 models/initial（对照用）")
    ap.add_argument("--data-dir", help="数据与尺码分布取自这个目录（如平台训练产物包），优先于 --source")
    ap.add_argument("--model-dir", help="GB 模型三件套另取的目录（缺省同数据目录）")
    ap.add_argument("--ratio", choices=["model", "fallback"], default="model",
                    help="fallback = 全部用兜底比例（评估应急切换后的效果）")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    t0 = time.time()
    cfg = seed.load_config(settings.RAW_DIR)
    if args.geo or args.region:
        if args.rules != "config":
            raise SystemExit("--geo / --region 需要同时指定 --rules config")
        cfg = seed.with_switches(
            cfg, geo=None if args.geo is None else args.geo == "on",
            region=None if args.region is None else args.region != "off",
            region_mode=args.region if args.region in ("conservative", "full") else None)
    if args.ratio == "fallback":
        cfg = replace(cfg, fallback=replace(cfg.fallback, active=True))
    code_to_name = {w.model_code: w.name for w in cfg.warehouses}
    code_to_name.update(WarehouseMap().short)       # 训练仓口径（平台生成时可含新仓）
    if args.data_dir:
        cache = Path(args.data_dir)
        # 混合权重网格：数据目录里有就用（产物包、V4 缓存），否则用模型目录的，再否则用配置里的
        grid = next((p for p in (cache / "ml_weight_grid.csv", Path(args.model_dir or cache) / "ml_weight_grid.csv")
                     if p.exists()), settings.ML_WEIGHT_GRID)
        art = v4_cache.load_artifact_from_cache(cache, grid, cache / "size_wh_dist.csv",
                                                code_to_name, version=Path(args.model_dir or cache).name,
                                                model_dir=args.model_dir)
    elif args.source == "v4":
        cache = settings.INITIAL_MODEL_DIR
        art = v4_cache.load_artifact(cache, code_to_name)
    else:
        cache = settings.CACHE_DIR
        art = v4_cache.load_artifact_from_cache(cache, settings.ML_WEIGHT_GRID,
                                                cache / "size_wh_dist.csv", code_to_name)
    products = master.load_products(settings.RAW_DIR / "品牌分类.csv")
    alloc = Allocator(art, cfg, products=products)
    current = load_current_system(cache / "inventory_wh_avg.pkl", art.model_codes)
    premium = load_premium(cache / "wh_cross_premium.pkl")
    print(f"加载 {time.time() - t0:.1f}s  数据截止 {art.ym_label(art.latest_ym)}  "
          f"取整={args.rounding}  规则={args.rules}  比例={args.ratio}")

    res = run(alloc, parse_months(args.months), current, premium,
              rounding=args.rounding, apply_rules=args.rules == "config")
    out = Path(args.out) if args.out else (
        settings.OUTPUT_DIR / f"回测_{datetime.now():%Y%m%d_%H%M%S}")
    save(res, out, {"months": args.months, "rounding": args.rounding, "rules": args.rules, "ratio": args.ratio,
                    "geo": cfg.geo.enabled, "region_weight": cfg.region_weight.enabled and cfg.region_weight.mode,
                    "source": args.data_dir or args.source, "model_dir": args.model_dir, "artifact": art.version, "data_cutoff": art.ym_label(art.latest_ym),
                    "elapsed_sec": round(time.time() - t0, 1)})
    print(res["overall"].to_string(index=False))
    print(res["cost_a"].to_string(index=False))
    print(f"→ {out}  用时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
