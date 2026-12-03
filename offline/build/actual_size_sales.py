#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回测用：指定年份各月 SKU × 仓 × 尺码 实际销量（尺码级回测对账）。
→ <cache>/actual_size_sales_<年>.pkl   列 月份, sku, wh, size, 实际尺码销量

口径同月度销量主数据（EC 仓、历史仓码并入、只取正向销售、全品类），额外保留尺码。
V4 来源：build_actual_size_sales.py（V4 固定 2026 年 1~end_month 月；这里取该年全部已有月份）。
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from offline import settings                                         # noqa: E402
from offline.common import WarehouseMap, existing, log, read_chunks  # noqa: E402

USECOLS = [0, 2, 3, 7, 16, 22]
COL_NAMES = ["date", "natural_month", "warehouse_code", "sku", "sales_qty", "size"]


def build(files, year, out_path, end_month=12):
    whmap = WarehouseMap()
    keep_months = {f"{m:02d}" for m in range(1, end_month + 1)}
    parts, total, valid = [], 0, 0
    for f in existing(files):
        log(f"  读取：{f.name}")
        for i, ch in enumerate(read_chunks(f, USECOLS, COL_NAMES)):
            total += len(ch)
            ch["warehouse_code"] = pd.to_numeric(ch["warehouse_code"], errors="coerce")
            ch = ch[ch["warehouse_code"].isin(whmap.ec_codes)].copy()
            if ch.empty:
                continue
            ch["wh"] = ch["warehouse_code"].map(whmap.code_merge)
            ch["date"] = pd.to_datetime(ch["date"], errors="coerce")
            ch = ch[ch["date"].notna() & (ch["date"].dt.year == year)]
            if ch.empty:
                continue
            ch["month"] = ch["natural_month"].astype(str).str.zfill(2)
            ch = ch[ch["month"].isin(keep_months)]
            if ch.empty:
                continue
            ch = ch[~ch["sku"].isin([r"\N", "", "N"])]
            ch = ch[ch["size"].notna() & ~ch["size"].isin([r"\N", "", "N"])]
            ch["sales_qty"] = pd.to_numeric(ch["sales_qty"], errors="coerce").fillna(0)
            ch = ch[ch["sales_qty"] > 0]
            if ch.empty:
                continue
            ch["月份"] = f"{year}-" + ch["month"]
            valid += len(ch)
            parts.append(ch[["月份", "sku", "wh", "size", "sales_qty"]])
            if (i + 1) % 20 == 0:
                log(f"    已读 {total:,} 行 | 有效 {valid:,} 行")
    out = (pd.concat(parts, ignore_index=True)
           .groupby(["月份", "sku", "wh", "size"], as_index=False)["sales_qty"].sum()
           .rename(columns={"sales_qty": "实际尺码销量"}))
    out["实际尺码销量"] = out["实际尺码销量"].round().astype("int64")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    out.to_pickle(out_path)
    log(f"✅ {Path(out_path).name}：{len(out):,} 行，覆盖 {sorted(out['月份'].unique())}")
    return out


def main():
    ap = argparse.ArgumentParser(description="回测用实际尺码销量")
    ap.add_argument("--end-month", type=int, default=12)
    args = ap.parse_args()
    cfg = settings.offline_config()
    year = cfg["windows"]["actual_size_year"]
    build([settings.raw(f) for f in cfg["sales_files"]], year,
          settings.CACHE_DIR / f"actual_size_sales_{year}.pkl", args.end_month)


if __name__ == "__main__":
    main()
