#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
物流数据：顺丰运费明细 → 发货 lane 聚合 → 地区需求 + 各仓跨仓溢价。

  lane     ym × 发货仓 × 收货省 × 事业部 × 单据类型 的件数/运费/计费重量
           → <cache>/sf_lane_monthly_v2.pkl
  demand   每月「省应发仓组 → 仓」地区需求向量（只取零售事业部，剔除 2B 大货）
           → <cache>/province_wh_monthly.pkl
           组内多仓（如上海组 嘉定+奉贤）按各仓当月历史销量比例拆分
  premium  各仓跨仓缺货溢价（元/件，kg 等效）：跨组发 元/kg − 本组发 元/kg，× 本组平均件重
           → <cache>/wh_cross_premium.pkl     回测口径A 的单价

省 → 区域组来自 原始数据目录的 省仓对应关系.csv（GBK）；区域组 → 仓来自 config/seed/warehouses.json。
口径同 V4 build_sf_lane_cache_v2.py / build_province_demand.py。
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from fencang_core.io.seed import SEED_DIR                                # noqa: E402
from offline import settings                                              # noqa: E402
from offline.common import WarehouseMap, existing, log, read_chunks       # noqa: E402

LANE_COLS = [0, 2, 3, 4, 11, 15, 18, 20, 31, 46]
LANE_NAMES = ["ship_time", "channel", "bu", "shop", "qty", "bill_wt", "ship_wh", "prov", "fee", "bill_type"]
LANE_KEYS = ["ym", "wh", "prov", "bu", "bill_type"]


def region_groups(whmap, seed_dir=SEED_DIR):
    """区域组 → [当前仓码]，保持配置里的顺序。"""
    d = json.loads((Path(seed_dir) / "warehouses.json").read_text(encoding="utf-8"))["region_groups"]
    name_to_code = {v: k for k, v in whmap.short.items()}
    return {g: [name_to_code[w] for w in whs] for g, whs in d.items() if not g.startswith("_")}


def load_prov_map(path):
    """省 → 区域组标签。"""
    df = pd.read_csv(path, encoding="gbk", dtype=str)
    df.columns = [c.strip('"') for c in df.columns]
    return {str(r["省"]).strip(): str(r["仓库"]).strip() for _, r in df.iterrows()}


def _drop_anomalies(df, anomalies):
    for a in anomalies:
        df = df[~((df["ym"] == a["ym"]) & (df["prov"] == a["prov"]))]
    return df


# ---------------------------------------------------------------- lane
def build_lane(files, out_path):
    whmap = WarehouseMap()
    parts, total = [], 0
    for f in existing(files):
        log(f"  扫描 {f.name} ...")
        for i, ch in enumerate(read_chunks(f, LANE_COLS, LANE_NAMES, chunksize=1_000_000, na_values="\\N")):
            total += len(ch)
            ch = ch.copy()
            ch["ym"] = ch["ship_time"].str[:7]
            ch = ch[ch["ym"].str.match(r"^20\d{2}-\d{2}$", na=False)]
            for c in ("qty", "fee", "bill_wt"):
                ch[c] = pd.to_numeric(ch[c], errors="coerce")
            ch["ship_wh"] = pd.to_numeric(ch["ship_wh"], errors="coerce")
            ch = ch.dropna(subset=["qty", "fee", "ship_wh", "prov"])
            ch = ch[(ch["qty"] > 0) & (ch["fee"] > 0)]
            if ch.empty:
                continue
            ch["wh"] = ch["ship_wh"].astype(int).map(whmap.code_merge)
            ch = ch.dropna(subset=["wh"])
            ch["prov"] = ch["prov"].astype(str).str.strip()
            for c in ("bu", "bill_type", "channel", "shop"):
                ch[c] = ch[c].astype(str).str.strip().replace({"nan": "空"})
            ch["bill_wt"] = ch["bill_wt"].fillna(0)
            agg = ch.groupby(LANE_KEYS, as_index=False)[["qty", "fee", "bill_wt"]].sum()
            agg["orders"] = ch.groupby(LANE_KEYS).size().values
            parts.append(agg)
            if (i + 1) % 20 == 0:
                log(f"    已扫 {total:,} 行")
    df = (pd.concat(parts, ignore_index=True)
          .groupby(LANE_KEYS, as_index=False)[["qty", "fee", "bill_wt", "orders"]].sum())
    df["wh"] = df["wh"].astype(int)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    df.to_pickle(out_path)
    log(f"✅ {Path(out_path).name}：{len(df):,} 条，覆盖 {df['ym'].min()} ~ {df['ym'].max()}")
    return df


# ---------------------------------------------------------------- demand + premium
def build_demand_premium(lane, monthly, prov_map, logi_cfg, out_demand, out_premium):
    whmap = WarehouseMap()
    groups = region_groups(whmap)
    short = whmap.short
    codes = whmap.model_codes

    retail = lane[lane["bu"] == logi_cfg["retail_bu"]].copy()
    retail["组"] = retail["prov"].map(prov_map)
    retail = retail[retail["组"].notna()]

    m = monthly.copy()
    m["ym"] = m["year"].astype(int) * 12 + m["month"].astype(int)
    # 组内多仓：按当月各仓销量比例拆分
    split = {}
    for g, whs in groups.items():
        if len(whs) > 1:
            t = m[m["wh"].isin(whs)].groupby(["ym", "wh"])["sales_qty"].sum().unstack("wh").fillna(0)
            split[g] = t.div(t.sum(axis=1), axis=0)

    def ym_int(s):
        y, mo = s.split("-")
        return int(y) * 12 + int(mo)

    grp_demand = retail.groupby(["ym", "组"])["qty"].sum().reset_index()
    rows = []
    for ym_str, sub in grp_demand.groupby("ym"):
        ymi = ym_int(ym_str)
        wh_qty = {w: 0.0 for w in codes}
        for _, r in sub.iterrows():
            whs = groups[r["组"]]
            q = float(r["qty"])
            if len(whs) == 1:
                wh_qty[whs[0]] += q
            elif ymi in split[r["组"]].index:
                rr = split[r["组"]].loc[ymi]
                for w in whs:
                    wh_qty[w] += q * float(rr.get(w, 1.0 / len(whs)))
            else:
                for w in whs:
                    wh_qty[w] += q * (1.0 / len(whs))
        tot = sum(wh_qty.values())
        for w in codes:
            rows.append({"ym": ym_str, "ymi": ymi, "wh": w, "仓": short[w], "demand": wh_qty[w],
                         "share": (wh_qty[w] / tot) if tot > 0 else np.nan})
    demand = pd.DataFrame(rows)
    demand.to_pickle(out_demand)
    log(f"✅ {Path(out_demand).name}：{demand['ym'].nunique()} 个月 × {len(codes)} 仓")

    d = _drop_anomalies(retail, logi_cfg["exclude_anomalies"]).copy()
    d = d[d["ym"] >= logi_cfg["premium_from_month"]]
    d["本组"] = d.apply(lambda r: r["wh"] in groups.get(r["组"], []), axis=1)
    g = d.groupby(["组", "本组"])[["qty", "fee", "bill_wt"]].sum()
    g["元/kg"] = g["fee"] / g["bill_wt"]
    g["kg/件"] = g["bill_wt"] / g["qty"]
    prem_rows = []
    for grp, whs in groups.items():
        try:
            home_kgpp = g.loc[(grp, True), "元/kg"]
            cross_kgpp = g.loc[(grp, False), "元/kg"]
            home_wt = g.loc[(grp, True), "kg/件"]
        except KeyError:
            continue
        prem_kg = cross_kgpp - home_kgpp
        for w in whs:
            prem_rows.append({"wh": w, "仓": short[w], "组": grp,
                              "溢价元/kg": round(float(prem_kg), 4),
                              "本组件重kg": round(float(home_wt), 4),
                              "溢价元/件_kg等效": round(float(prem_kg * home_wt), 4)})
    prem = pd.DataFrame(prem_rows).set_index("wh").reindex(codes).reset_index()
    prem.to_pickle(out_premium)
    log(f"✅ {Path(out_premium).name}：" + "  ".join(
        f"{r['仓']} {r['溢价元/件_kg等效']}" for _, r in prem.iterrows()))
    return demand, prem


def main():
    ap = argparse.ArgumentParser(description="物流数据构建")
    ap.add_argument("what", choices=["lane", "demand", "all"])
    args = ap.parse_args()
    cfg = settings.offline_config()
    c = settings.CACHE_DIR
    if args.what in ("lane", "all"):
        build_lane([settings.raw(f) for f in cfg["sf_fee_files"]], c / "sf_lane_monthly_v2.pkl")
    if args.what in ("demand", "all"):
        build_demand_premium(pd.read_pickle(c / "sf_lane_monthly_v2.pkl"),
                             pd.read_pickle(c / "warehouse_monthly.pkl"),
                             load_prov_map(settings.raw("省仓对应关系.csv")), cfg["logistics"],
                             c / "province_wh_monthly.pkl", c / "wh_cross_premium.pkl")


if __name__ == "__main__":
    main()
