#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
覆盖变更的基期发货：各仓发往各省的件数 → config/model/lane_base.json。

配置中心用它算覆盖变更的承接比例（share = 原发货仓发往被转区域的件数 ÷ 原发货仓总发货）。
口径同地区归属权重的 base：顺丰承运、零售事业部，取迁仓完成后的稳定期（默认 2026-01~2026-06）。
目前只有省级；要按市承接，需在 logistics.build_lane 里补收货市后重建。

  ./venv/bin/python offline/build/lane_base.py [--from 2026-01] [--to 2026-06]
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from offline import settings                    # noqa: E402
from offline.common import WarehouseMap, log    # noqa: E402

OUT = PROD / "config" / "model" / "lane_base.json"


def build(lane_path, out_path, ym_from, ym_to):
    cfg = settings.offline_config()["logistics"]
    lane = pd.read_pickle(lane_path)
    lane = lane[(lane["bu"] == cfg["retail_bu"]) & (lane["ym"] >= ym_from) & (lane["ym"] <= ym_to)]
    for a in cfg.get("exclude_anomalies", []):
        lane = lane[~((lane["ym"] == a["ym"]) & (lane["prov"] == a["prov"]))]
    short = WarehouseMap().short
    agg = lane.groupby(["wh", "prov"])["qty"].sum()
    shipments = {}
    for (wh, prov), q in agg.items():
        shipments.setdefault(short[int(wh)], {})[prov] = int(q)
    doc = {"_说明": "各仓发往各省件数（基期），配置中心计算覆盖变更承接比例用。由 offline/build/lane_base.py 生成。",
           "window": [ym_from, ym_to], "level": "省", "source": "顺丰运费明细 / " + cfg["retail_bu"],
           "built_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "shipments": shipments}
    Path(out_path).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"基期 {ym_from}~{ym_to}：{len(shipments)} 个仓，{lane['prov'].nunique()} 个省 → {out_path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="ym_from", default="2026-01")
    ap.add_argument("--to", dest="ym_to", default="2026-06")
    ap.add_argument("--lane", default=str(settings.CACHE_DIR / "sf_lane_monthly_v2.pkl"))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    build(a.lane, a.out, a.ym_from, a.ym_to)


if __name__ == "__main__":
    main()
