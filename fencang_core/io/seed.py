"""业务配置加载：种子 JSON + 业务表格 → AllocationConfig。"""
import json
from datetime import date
from dataclasses import replace
from pathlib import Path

import pandas as pd

from ..model import (AllocationConfig, CoverageTransfer, GeoDebiasConfig, QflFallback, QflTable,
                     RegionWeightConfig, SupplierForceRule, Warehouse, WarehouseMergeRule,
                     WarehouseStatusChange)

SEED_DIR = Path(__file__).resolve().parents[2] / "config" / "seed"


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def pick_excel(xlsx, xls):
    """映射管理改动会写出 .xlsx，优先读它；没有则回退原始 .xls。"""
    return xlsx if Path(xlsx).exists() else Path(xls)


def load_qfl_table(path, default):
    """起分量表：列「大类,中类,小类,交付期分数」。小类为空的行作中类兜底。"""
    by_xiao, by_zhong = {}, {}
    path = Path(path)
    if not path.exists():
        return QflTable(by_xiao, by_zhong, default)
    qdf = pd.read_excel(path, sheet_name=0)
    qdf.columns = [str(c).strip() for c in qdf.columns]
    for _, r in qdf.iterrows():
        score = r.get("交付期分数")
        if pd.isna(score):
            continue
        score = int(score)
        dl = str(r.get("大类") or "").strip()
        zl = str(r.get("中类") or "").strip()
        xl_v = r.get("小类")
        if pd.isna(xl_v) or str(xl_v).strip() == "":
            by_zhong[(dl, zl)] = score
        else:
            by_xiao[(dl, zl, str(xl_v).strip())] = score
    return QflTable(by_xiao, by_zhong, default)


def load_lead_months(path):
    """大类生产周期：列「大类,生产周期月」。"""
    lead = pd.read_csv(path, dtype=str)
    return {r["大类"]: int(r["生产周期月"]) for _, r in lead.iterrows()}


def load_config(data_dir, seed_dir=SEED_DIR):
    """data_dir：业务表格所在目录（缺省 data/）。"""
    data_dir, seed_dir = Path(data_dir), Path(seed_dir)
    wh = _read_json(seed_dir / "warehouses.json")
    rules = _read_json(seed_dir / "rules.json")
    p = _read_json(seed_dir / "params.json")

    group_of = {n: g for g, names in wh.get("region_groups", {}).items() if not g.startswith("_")
                for n in names}
    warehouses = tuple(Warehouse(
        w["name"], int(w["model_code"]), int(w["receive_code"]), w["order_col"], w["sccp_name"],
        group=w.get("group") or group_of.get(w["name"], ""),
        successor=w.get("successor"), backup=tuple(w.get("backup", ())),
        size_profile=w.get("size_profile")) for w in wh["warehouses"])
    status_changes = tuple(WarehouseStatusChange(
        c["wh"], c["status"], date.fromisoformat(c["effective"]), c.get("依据", ""))
        for c in wh.get("status_changes", ()))
    transfers = tuple(CoverageTransfer(
        t["key"], t["label"], t["from_wh"], tuple(t["to_whs"]), float(t["share"]),
        date.fromisoformat(t["effective"]), t.get("region", ""))
        for t in rules.get("coverage_transfers", ()))
    merge_rules = tuple(WarehouseMergeRule(
        key=r["key"], label=r["label"], from_wh=r["from_wh"], to_wh=r["to_wh"],
        dalei=tuple(r["dalei"]) if r.get("dalei") is not None else None,
        exclude_kids=bool(r.get("exclude_kids"))) for r in rules["merge_rules"])
    supplier_rules = tuple(SupplierForceRule(
        key=r["key"], label=r["label"], wh=r["wh"], suppliers=tuple(r["suppliers"]),
        order_col=r.get("order_col"), sccp_name=r.get("sccp_name"),
        receive_code=r.get("receive_code"), note=r.get("note", "")) for r in rules["supplier_rules"])

    rw = p["region_weight"]
    region = RegionWeightConfig(
        enabled=bool(rw["enabled"]), mode=rw["mode"],
        base={k: tuple(v) for k, v in rw["base"].items() if not k.startswith("_")},
        receiver=tuple(rw["receiver"]),
        donors={k: tuple(v) for k, v in rw["donors"].items()},
        moved_province=rw.get("moved_province", ""), moved_cities=tuple(rw.get("moved_cities", ())))
    qf = p["qfl_fallback"]
    qfl_file = pick_excel(data_dir / "最新起分量.xlsx", data_dir / "最新起分量.xls")
    return AllocationConfig(
        warehouses=warehouses,
        lead_months=load_lead_months(data_dir / "品类生产周期.csv"),
        qfl=load_qfl_table(qfl_file, int(p["qfl_default"])),
        qfl_fallback=QflFallback(qf["main_wh"], qf["sub_wh"], float(qf["sub_min_share"])),
        geo=GeoDebiasConfig(enabled=bool(p["geo_debias"]["enabled"]),
                            skip_dalei=frozenset(p["geo_debias"]["skip_dalei"])),
        region_weight=region,
        merge_rules=merge_rules,
        supplier_rules=supplier_rules,
        default_lead=int(p["default_lead"]),
        status_changes=status_changes,
        transfers=transfers,
        paused=frozenset(p.get("paused", ())),
        order_wh_columns=tuple(wh.get("order_wh_columns", ())),
    )


def with_switches(cfg, geo=None, region=None, region_mode=None):
    """返回切换了 geo / 地区权重开关的新配置（原配置不变）。"""
    if geo is not None:
        cfg = replace(cfg, geo=replace(cfg.geo, enabled=bool(geo)))
    if region is not None or region_mode is not None:
        rw = cfg.region_weight
        cfg = replace(cfg, region_weight=replace(
            rw, enabled=rw.enabled if region is None else bool(region),
            mode=region_mode or rw.mode))
    return cfg


def big_categories(seed_dir=SEED_DIR):
    return list(_read_json(Path(seed_dir) / "params.json")["big_categories"])
