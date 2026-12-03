"""
配置快照：配置中心里一份完整业务配置的 JSON 结构，以及它与 fencang_core.AllocationConfig 之间的转换。

快照是纯 JSON（日期用 ISO 字符串），存数据库、做版本、算差异都用它；计算时转成 AllocationConfig。

结构：
  warehouses        仓库主数据（含 仓组 / 继任仓 / 替补仓 / 尺码参考仓 / 初始状态 / 历史仓码）
  order_wh_columns  订单汇总仓列（顺序即导出顺序）
  status_changes    仓状态变更 [{id, wh, status, effective, basis}]
  coverage          区域 → 仓组 现行覆盖表 [{id, area_code, name, province, city, group, note}]
  coverage_changes  覆盖变更 [{id, label, regions[{province, city}], from{type,name}, to{type,name},
                    effective, share_mode(auto|manual), manual_share{仓: 份额}, computed{仓: {share, note}},
                    absorbed, basis}]
  merge_rules       品类临时规则（仓合并）
  supplier_rules    供应商直发
  qfl_fallback      起分量兜底 {main_wh, sub_wh, sub_min_share}
  params            {lead_months{大类: 月}, default_lead, qfl_default, geo{...}, region_weight{...}}
  paused            应急暂停 [{wh, since, reason, by}]
  ratio_fallback    兜底比例 {active: null | {since, reason, by}（应急切换：全部计算改用兜底比例）,
                    fixed{仓: 份额}（第 3 级固定比例）}；早期版本没有此段，按缺省读
"""
from datetime import date

from fencang_core.model import (AllocationConfig, CoverageTransfer, FallbackConfig, GeoDebiasConfig, QflFallback, QflTable,
                                RegionWeightConfig, SupplierForceRule, Warehouse, WarehouseMergeRule,
                                WarehouseStatusChange)
from fencang_core.rules.coverage_transfer import share_of

STATUSES = ["筹备", "爬坡", "正常", "迁出中", "停止分货", "关闭"]


def group_members(snap, group):
    return [w["name"] for w in snap["warehouses"] if w.get("group") == group]


def side_whs(snap, side):
    """覆盖变更的一端 {type: wh|group, name} → 仓列表。"""
    if side["type"] == "group":
        return group_members(snap, side["name"])
    return [side["name"]]


def lane_shipments(lane):
    """lane_base.json → {(仓, 省, None): 件数}。"""
    return {(wh, prov, None): q for wh, provs in lane["shipments"].items() for prov, q in provs.items()}


def compute_shares(snap, change, lane):
    """覆盖变更 → 每个原发货仓的承接比例 {仓: {share, note}}。"""
    regions = [(r["province"], r.get("city") or None) for r in change["regions"]]
    out = {}
    for wh in side_whs(snap, change["from"]):
        if change.get("share_mode") == "manual":
            out[wh] = {"share": float(change.get("manual_share", {}).get(wh, 0.0)), "note": "手工填写"}
            continue
        if lane is None:
            out[wh] = {"share": 0.0, "note": "缺少基期发货数据"}
            continue
        share, note = share_of(lane_shipments(lane), wh, regions)
        if any(c for _, c in regions):
            note = "基期只有省级数据，市级区域无法自动计算，请改为手工填写"
        out[wh] = {"share": round(share, 6), "note": note}
    return out


def ratio_fallback(snap):
    return {"active": None, "fixed": {}, **(snap.get("ratio_fallback") or {})}


def _d(s):
    return date.fromisoformat(s) if isinstance(s, str) else s


def to_core(snap, base=None):
    """快照 → AllocationConfig。base 提供快照里没有的部分（起分量表），沿用种子加载的结果；
    只做预览 / 校验时可不给，起分量表为空。"""
    whs = tuple(Warehouse(
        w["name"], int(w["model_code"]), int(w["receive_code"]), w["order_col"], w["sccp_name"],
        group=w.get("group", ""), successor=w.get("successor") or None,
        backup=tuple(w.get("backup") or ()), size_profile=w.get("size_profile") or None,
        initial_status=w.get("initial_status") or "正常")
        for w in snap["warehouses"])
    transfers = []
    for c in snap["coverage_changes"]:
        if c.get("absorbed"):
            continue
        to_whs = tuple(side_whs(snap, c["to"]))
        for wh, v in (c.get("computed") or {}).items():
            if v["share"] > 0:
                transfers.append(CoverageTransfer(f'{c["id"]}:{wh}', c["label"], wh, to_whs, float(v["share"]),
                                                  _d(c["effective"]),
                                                  "、".join(r["province"] + (r.get("city") or "") for r in c["regions"])))
    p = snap["params"]
    rw = p["region_weight"]
    qf = snap["qfl_fallback"]
    fb = ratio_fallback(snap)
    return AllocationConfig(
        warehouses=whs,
        lead_months={k: int(v) for k, v in p["lead_months"].items()},
        qfl=base.qfl if base is not None else QflTable({}, {}, int(p["qfl_default"])),
        qfl_fallback=QflFallback(qf["main_wh"], qf["sub_wh"], float(qf["sub_min_share"])),
        geo=GeoDebiasConfig(enabled=bool(p["geo"]["enabled"]), skip_dalei=frozenset(p["geo"]["skip_dalei"])),
        region_weight=RegionWeightConfig(
            enabled=bool(rw["enabled"]), mode=rw["mode"],
            base={k: tuple(v) for k, v in rw["base"].items() if not k.startswith("_")},
            receiver=tuple(rw["receiver"]), donors={k: tuple(v) for k, v in rw["donors"].items()},
            moved_province=rw.get("moved_province", ""), moved_cities=tuple(rw.get("moved_cities", ()))),
        merge_rules=tuple(WarehouseMergeRule(
            key=r["key"], label=r["label"], from_wh=r["from_wh"], to_wh=r["to_wh"],
            dalei=tuple(r["dalei"]) if r.get("dalei") else None, exclude_kids=bool(r.get("exclude_kids")))
            for r in snap["merge_rules"] if r.get("enabled", True)),
        supplier_rules=tuple(SupplierForceRule(
            key=r["key"], label=r["label"], wh=r["wh"], suppliers=tuple(r["suppliers"]),
            order_col=r.get("order_col"), sccp_name=r.get("sccp_name"),
            receive_code=r.get("receive_code"), note=r.get("note", "")) for r in snap["supplier_rules"]),
        default_lead=int(p["default_lead"]),
        status_changes=tuple(WarehouseStatusChange(s["wh"], s["status"], _d(s["effective"]), s.get("basis", ""))
                             for s in snap["status_changes"]),
        transfers=tuple(transfers),
        paused=frozenset(x["wh"] for x in snap["paused"]),
        order_wh_columns=tuple(snap["order_wh_columns"]),
        fallback=FallbackConfig(active=bool(fb["active"]), fixed={k: float(v) for k, v in fb["fixed"].items()},
                                reason=(fb["active"] or {}).get("reason", "")),
    )
