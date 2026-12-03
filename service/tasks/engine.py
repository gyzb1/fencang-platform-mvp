"""
计算引擎：加载模型产物（首次计算时，约 15 秒），按指定配置快照对一份订单明细做分仓。

  compute()        订单明细 → 结果（订单汇总、SCCP 明细、逐批结果、守恒自检）
  summarize()      结果 → 汇总指标（列表、大盘用）
  compare()        结果 → 与现有系统的差异（现有系统 = 该 SKU 截至 2025 年底的历史库存在各仓的占比，近似值）
"""
import io
import json
import threading
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from fencang_core import Allocator
from fencang_core.io import master, seed, v4_cache
from fencang_core.rounding import largest_remainder

from .. import settings
from ..config_center.snapshot import to_core
from ..haiding.columns import SCCP_HEADER, routes
from ..haiding.order_builder import build_orders
from ..haiding.upload import read_upload_table


def jsonable(v):
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, datetime):          # 含 pandas.Timestamp；零点的按日期显示
        return v.strftime("%Y-%m-%d") if (v.hour, v.minute, v.second) == (0, 0, 0) else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, float) and np.isnan(v):
        return None
    return v


class Engine:
    """source_fn() 给出当前生效模型 {kind: v4|bundle, dir, version}；发布新模型后 reset() 重新加载。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._loaded = None
        self.source_fn = lambda: {"kind": "v4", "dir": settings.MODEL_DIR, "version": "V4 初始模型"}

    @property
    def ready(self):
        return self._loaded is not None

    def reset(self):
        with self._lock:
            self._loaded = None

    def load(self):
        with self._lock:
            if self._loaded is None:
                src = self.source_fn()
                d = Path(src["dir"])
                base = seed.load_config(settings.DATA_DIR)
                code_to_name = {w.model_code: w.name for w in base.warehouses}
                if src["kind"] == "bundle":
                    whmap = json.loads((d / "warehouse_map.json").read_text(encoding="utf-8"))
                    code_to_name.update({int(w["model_code"]): w["name"] for w in whmap["warehouses"]})
                    art = v4_cache.load_artifact_from_cache(d, d / "ml_weight_grid.csv", d / "size_wh_dist.csv",
                                                            code_to_name, version=src["version"])
                else:
                    art = v4_cache.load_artifact(d, code_to_name)
                inv = master.load_inventory(d / "inventory_current_snapshot.pkl", d / "inventory_snapshot_date.txt",
                                            code_to_name, seed.big_categories())
                products = master.load_products(settings.DATA_DIR / "品牌分类.csv")
                cur = pd.read_pickle(d / "inventory_wh_avg.pkl")
                cur = cur.groupby(["sku", "wh"])["total_inventory"].sum().unstack(fill_value=0)
                cur.columns = [code_to_name.get(int(c), str(c)) for c in cur.columns]
                self._loaded = {"base": base, "art": art, "inv": inv, "products": products, "current": cur,
                                "model_version": f"{src['version']}（数据截止 {art.ym_label(art.latest_ym)}）"}
        return self._loaded

    def compute(self, snapshot, content, filename, options):
        L = self.load()
        cfg = to_core(snapshot, L["base"])
        alloc = Allocator(L["art"], cfg, inventory=L["inv"], products=L["products"])
        rts = routes(cfg)
        df = read_upload_table(io.BytesIO(content), filename=filename)
        res = build_orders(df, alloc, rts, use_inventory=bool(options.get("use_inventory")),
                           supplier_force_keys=set(options.get("supplier_force_keys") or ()))
        out = {
            "summary": [{"仓": w, "合计": int(q)} for w, q in res["summary"].items()],
            "sku_summary": res["sku_summary"],
            "order_header": rts.header, "order_rows": [[r.get(c) for c in rts.header] for r in res["order_rows"]],
            "sccp_header": SCCP_HEADER, "sccp_rows": res["sccp_rows"],
            "warnings": res["warnings"], "stats": res["stats"], "checks": res["checks"],
            "forced_detail": res["forced_detail"],
        }
        return jsonable(out), L["model_version"]

    def current_ratio(self, sku):
        cur = self.load()["current"]
        if sku not in cur.index:
            return None
        row = cur.loc[sku]
        return row / row.sum() if row.sum() > 0 else None


ENGINE = Engine()


STATS_VERSION = 2      # 2 = 增加看板聚合（board）；低版本的记录启动时从结果重算
BOARD_DIMS = ["大类", "中类", "颜色", "性别", "品牌", "系列", "工厂"]
PRICE_BANDS = [(100, "≤100"), (200, "100-200"), (400, "200-400"), (800, "400-800"), (float("inf"), ">800")]


def _f(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _order_rows(result):
    """订单汇总 → [dict]（表头取自结果，缺列时为空）。"""
    oh = result.get("order_header") or []
    return [dict(zip(oh, r)) for r in result.get("order_rows") or []]


def board(result, whs, rows):
    """看板聚合（沿用 V4 计算工具的看板口径）。都存可相加的量，大盘跨任务直接求和。

      deliver      交期日 → {仓: 件数}          newold      交期日 → {新款, 老款}
      cat_wh       大类 → {仓: 件数}            dims        维度 → {取值: 需求件数}（订单汇总口径）
      suppliers    工厂 → {units, cost, tag, batches, skus[], wh{}}
      money        采购成本额、吊牌额、单价 / 吊牌价 / 折扣的件数加权和、吊牌价档位件数
    """
    orders = _order_rows(result)
    sku_cat, sku_sup = {}, {}
    for o in orders:
        sku = str(o.get("SKU号") or "").strip()
        if sku:
            sku_cat.setdefault(sku, str(o.get("大类") or "").strip())
            sku_sup.setdefault(sku, str(o.get("工厂") or "").strip() or "（未填）")
    deliver, newold, cat_wh, sup_wh = {}, {}, {}, {}
    for r in rows:
        q = {w: int(r.get(w) or 0) for w in whs}
        n = sum(q.values())
        cat = str(r.get("大类") or "").strip() or sku_cat.get(str(r.get("SKU")), "") or "未记录大类"
        for tgt in [cat_wh.setdefault(cat, {})] + ([sup_wh.setdefault(sku_sup[str(r["SKU"])], {})] if str(r.get("SKU")) in sku_sup else []):
            for w, x in q.items():
                tgt[w] = tgt.get(w, 0) + x
        d = str(r.get("确认交期") or "")[:10]
        if len(d) == 10:
            cell = deliver.setdefault(d, {})
            for w, x in q.items():
                cell[w] = cell.get(w, 0) + x
            no = newold.setdefault(d, {"新款": 0, "老款": 0})
            no["新款" if r.get("新老") == "新款" else "老款"] += n
    dims = {d: {} for d in BOARD_DIMS}
    sups = {}
    money = {"units": 0, "cost": 0.0, "tag": 0.0, "w_price": 0.0, "w_tag": 0.0, "w_disc": 0.0, "disc_units": 0,
             "bands": {b: 0 for _, b in PRICE_BANDS}}
    for o in orders:
        q = int(_f(o.get("合计需求数量")))
        if q <= 0:
            continue
        for d in BOARD_DIMS:
            if d in o:
                k = str(o.get(d) or "").strip() or "未填"
                dims[d][k] = dims[d].get(k, 0) + q
        cost, tag = _f(o.get("合计采购成本额")), _f(o.get("合计需求吊牌额"))
        sup = str(o.get("工厂") or "").strip() or "（未填）"
        c = sups.setdefault(sup, {"units": 0, "cost": 0.0, "tag": 0.0, "batches": 0, "skus": set()})
        c["units"] += q
        c["cost"] += cost
        c["tag"] += tag
        c["batches"] += 1
        c["skus"].add(str(o.get("SKU号") or ""))
        money["units"] += q
        money["cost"] += cost
        money["tag"] += tag
        money["w_price"] += _f(o.get("采购单价")) * q
        tg = _f(o.get("吊牌价"))
        money["w_tag"] += tg * q
        disc = _f(o.get("采购折扣"))
        if disc > 0:                 # 没填折扣的行不参与平均，否则会拉低成「2.8 折」这种数
            money["w_disc"] += disc * q
            money["disc_units"] += q
        if tg > 0:
            money["bands"][next(b for hi, b in PRICE_BANDS if tg <= hi)] += q
    return {"deliver": deliver, "newold": newold, "cat_wh": cat_wh, "dims": dims, "money": money,
            "suppliers": {k: {**v, "skus": sorted(v["skus"]), "wh": sup_wh.get(k, {})} for k, v in sups.items()}}


def summarize(result):
    """结果 → 汇总指标。历史导入的 V4 结果与平台计算的结果结构相同。"""
    rows = result.get("sku_summary") or []
    whs = [x["仓"] for x in result.get("summary", [])]
    units = sum(int(x["合计"]) for x in result.get("summary", []))
    b = board(result, whs, rows)
    dalei = {k: sum(v.values()) for k, v in b["cat_wh"].items()}
    zhonglei, new_old = set(), {"新款": set(), "老款": set()}
    for r in rows:
        zhonglei.add((r.get("大类"), r.get("中类")))
        if r.get("新老") in new_old:
            new_old[r["新老"]].add(r["SKU"])
    days = sorted({r.get("确认交期") for r in rows if r.get("确认交期")})
    st = result.get("stats") or {}
    ck = result.get("checks") or {}
    return {
        "v": STATS_VERSION,
        "units": units, "batches": len(rows), "skus": len({r["SKU"] for r in rows}),
        "styles": len({str(r["SKU"]).rsplit("-", 1)[0] for r in rows}),
        "orders": len({r.get("订单编号") for r in rows}), "categories": len(zhonglei),
        "warehouses": {x["仓"]: int(x["合计"]) for x in result.get("summary", [])},
        "dalei": dalei, "new_skus": len(new_old["新款"]), "old_skus": len(new_old["老款"]),
        "delivery_from": days[0] if days else None, "delivery_to": days[-1] if days else None,
        "fallback_batches": int(st.get("fallback_batch", 0)), "forced_batches": int(st.get("forced_batch", 0)),
        "ratio_fallback_batches": int(st.get("ratio_fallback_batch", 0)),
        "degraded_batches": int(st.get("degraded_batch", 0)),
        "warnings": len(result.get("warnings") or []),
        "sccp_rows": len(result.get("sccp_rows") or []),
        "suppliers": sorted(b["suppliers"], key=lambda k: -b["suppliers"][k]["units"]),
        # 大盘去重统计用（避免每次读整份结果）
        "sku_list": sorted({str(r["SKU"]) for r in rows}),
        "new_sku_list": sorted(str(x) for x in new_old["新款"]),
        "cat_list": sorted({f'{r.get("大类") or ""}/{r.get("中类") or ""}' for r in rows}),
        "order_list": sorted({str(r.get("订单编号")) for r in rows if r.get("订单编号")}),
        "checks_ok": bool(ck.get("sku_match", True) and ck.get("wh_match", True) and ck.get("size_match", True)),
        "board": b,
    }


def compare(result):
    """模型结果 vs 现有系统（近似）。逐批按 SKU 历史库存占比拆同一总量，再比较各仓件数。

    供应商直发的批次不参与比较；SKU 没有 2025 年库存记录（新款）时无法比较。
    """
    whs = [x["仓"] for x in result.get("summary", [])]
    model_tot = {w: 0 for w in whs}
    cur_tot = {w: 0 for w in whs}
    batches, moved, comparable_units, total_units, skipped_new, skipped_forced = [], 0, 0, 0, 0, 0
    for r in result.get("sku_summary") or []:
        q = {w: int(r.get(w) or 0) for w in whs}
        n = sum(q.values())
        total_units += n
        if r.get("强制入仓"):
            skipped_forced += n
            continue
        ratio = ENGINE.current_ratio(r["SKU"])
        if ratio is None:
            skipped_new += n
            continue
        vec = np.array([float(ratio.get(w, 0.0)) for w in whs])
        if vec.sum() <= 0:
            skipped_new += n
            continue
        cq = dict(zip(whs, (int(x) for x in largest_remainder(vec / vec.sum(), n))))
        diff = sum(abs(q[w] - cq[w]) for w in whs) // 2
        moved += diff
        comparable_units += n
        for w in whs:
            model_tot[w] += q[w]
            cur_tot[w] += cq[w]
        batches.append({"订单编号": r.get("订单编号"), "SKU": r["SKU"], "确认交期": r.get("确认交期"),
                        "大类": r.get("大类"), "件数": n, "差异件数": diff,
                        "模型": q, "现有系统": cq})
    batches.sort(key=lambda b: -b["差异件数"])
    return {
        "warehouses": whs, "model": model_tot, "current": cur_tot,
        "comparable_units": comparable_units, "total_units": total_units,
        "skipped_new_units": skipped_new, "skipped_forced_units": skipped_forced,
        "moved_units": moved, "moved_rate": moved / comparable_units if comparable_units else None,
        "batches": batches,
        "note": "现有系统为近似：按该 SKU 截至 2025 年底的历史库存在各仓的占比拆分同一总量，不是现有系统真实的分仓结果。",
    }
