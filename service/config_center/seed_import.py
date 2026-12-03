"""
初始快照：把迁移期的种子配置（config/seed/*.json + 业务表格）转成配置中心的第一个版本。

只在数据库里还没有任何配置版本时调用一次；之后一切修改都在配置中心里做。
"""
import json
from pathlib import Path

import pandas as pd

from service.haiding.columns import ORDER_WH_COLS

PROD = Path(__file__).resolve().parents[2]
SEED = PROD / "config" / "seed"


def _json(name):
    return json.loads((SEED / name).read_text(encoding="utf-8"))


def _clean(v):
    return None if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "" else str(v).strip()


def build_initial(data_dir):
    data_dir = Path(data_dir)
    wh, rules, p = _json("warehouses.json"), _json("rules.json"), _json("params.json")
    group_of = {n: g for g, names in wh["region_groups"].items() if not g.startswith("_") for n in names}
    warehouses = [{
        "name": w["name"], "model_code": int(w["model_code"]), "receive_code": int(w["receive_code"]),
        "order_col": w["order_col"], "sccp_name": w["sccp_name"], "group": group_of.get(w["name"], ""),
        "successor": None, "backup": [], "size_profile": None, "initial_status": "正常",
        "history_codes": w.get("history_codes", []), "history_names": w.get("history_names", []),
    } for w in wh["warehouses"]]

    cov = pd.read_csv(data_dir / "地区仓对应关系.csv", dtype=str)
    coverage = [{"id": f"cov{i + 1}", "area_code": _clean(r.get("区域")), "name": _clean(r.get("名称")),
                 "province": _clean(r["省"]), "city": _clean(r.get("市")), "group": _clean(r["组"]),
                 "note": _clean(r.get("备注"))} for i, r in cov.iterrows()]

    lead = pd.read_csv(data_dir / "品类生产周期.csv", dtype=str)
    merge = [{**{k: v for k, v in r.items() if k != "依据"}, "enabled": True, "basis": r.get("依据", "")}
             for r in rules["merge_rules"]]
    return {
        "warehouses": warehouses,
        "order_wh_columns": list(ORDER_WH_COLS),
        "status_changes": [],
        "coverage": coverage,
        "coverage_changes": [],
        "merge_rules": merge,
        "supplier_rules": [dict(r) for r in rules["supplier_rules"]],
        "qfl_fallback": dict(p["qfl_fallback"]),
        "params": {
            "lead_months": {r["大类"]: int(r["生产周期月"]) for _, r in lead.iterrows()},
            "default_lead": int(p["default_lead"]),
            "qfl_default": int(p["qfl_default"]),
            "geo": dict(p["geo_debias"]),
            "region_weight": dict(p["region_weight"]),
        },
        "paused": [],
        "ratio_fallback": {"active": None, "fixed": {}},
    }
