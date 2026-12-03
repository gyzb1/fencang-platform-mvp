#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
月度销量主数据：全部销售明细 → SKU × 仓 × 年月 销量（模型的历史特征来源）。

口径（V4 prepare_data.py）：
  · 只保留 EC 仓，历史仓码并入当前仓（config/seed/warehouses.json 的 history_codes）
  · 只保留正向销售 sales_qty > 0（退货不计）
  · year 取自 date 列，month 取自 natural_month 列
  · SKU 元数据（大类/中类/小类取众数、首次入库取最早）在全部行上算，再并回月度表

新增：月份覆盖检查。每个月的数据应几乎全部来自同一个文件；若同一月份在两个文件里都有
大量数据（例如把 6 月数据重导成「8 月文件」放进来），会被重复计数——这里直接报错拦住。

输出：<cache>/warehouse_monthly.pkl  列 sku, wh, year, month, sales_qty, dalei, zhonglei, xiaolei, first_entry_date
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from offline import settings                                         # noqa: E402
from offline.common import WarehouseMap, existing, log, read_chunks  # noqa: E402

USECOLS = [0, 2, 3, 7, 10, 11, 12, 13, 16]
COL_NAMES = ["date", "natural_month", "warehouse_code", "sku",
             "dalei", "zhonglei", "xiaolei", "first_entry_date", "sales_qty"]
# 某月最大来源文件的行占比低于此值 → 判定为多个文件重复覆盖同一月份
MIN_SINGLE_SOURCE_SHARE = 0.99


class MonthOverlapError(RuntimeError):
    pass


def scan(files, whmap):
    chunks, coverage = [], []
    total = valid = 0
    for fi, f in enumerate(files):
        log(f"  [{fi + 1}/{len(files)}] {f.name}")
        for i, chunk in enumerate(read_chunks(f, USECOLS, COL_NAMES)):
            total += len(chunk)
            chunk["warehouse_code"] = pd.to_numeric(chunk["warehouse_code"], errors="coerce")
            chunk = chunk[chunk["warehouse_code"].isin(whmap.ec_codes)].copy()
            chunk = chunk[~chunk["sku"].isin([r"\N", "", "N"])]
            chunk.dropna(subset=["sku", "date"], inplace=True)
            chunk["date"] = pd.to_datetime(chunk["date"], errors="coerce")
            chunk.dropna(subset=["date"], inplace=True)
            chunk["year"] = chunk["date"].dt.year
            chunk["month"] = chunk["natural_month"].astype(str).str.zfill(2)
            chunk["first_entry_date"] = pd.to_datetime(chunk["first_entry_date"].str[:10], errors="coerce")
            chunk["wh"] = chunk["warehouse_code"].map(whmap.code_merge)
            chunk["sales_qty"] = pd.to_numeric(chunk["sales_qty"], errors="coerce").fillna(0)
            chunk = chunk[chunk["sales_qty"] > 0]
            valid += len(chunk)
            coverage.append(chunk.groupby(["year", "month"]).size().rename("rows")
                            .reset_index().assign(file=f.name))
            chunks.append(chunk[["sku", "dalei", "zhonglei", "xiaolei",
                                 "first_entry_date", "wh", "year", "month", "sales_qty"]])
            if (i + 1) % 20 == 0:
                log(f"    已处理 {total:,} 行 | 有效 {valid:,} 行")
    log(f"  读取完毕：总行数 {total:,}，有效行数 {valid:,}")
    cov = (pd.concat(coverage, ignore_index=True)
           .groupby(["year", "month", "file"], as_index=False)["rows"].sum())
    return chunks, cov


def check_coverage(cov, min_share=MIN_SINGLE_SOURCE_SHARE):
    """返回 (覆盖表, 问题列表)。覆盖表：每月 主来源文件 / 行数 / 主来源占比。"""
    rows, problems = [], []
    for (y, m), g in cov.groupby(["year", "month"]):
        g = g.sort_values("rows", ascending=False)
        share = g["rows"].iloc[0] / g["rows"].sum()
        rows.append({"月份": f"{y}-{m}", "主来源文件": g["file"].iloc[0], "行数": int(g["rows"].sum()),
                     "主来源占比": round(float(share), 4), "来源文件数": len(g)})
        if share < min_share:
            detail = "、".join(f"{r.file}({r.rows:,}行)" for r in g.itertuples())
            problems.append(f"{y}-{m} 同时出现在多个文件：{detail}")
    return pd.DataFrame(rows), problems


def aggregate(chunks):
    df = pd.concat(chunks, ignore_index=True)
    sku_meta = df.groupby("sku").agg(
        dalei=("dalei", lambda x: x.mode()[0] if len(x) > 0 else ""),
        zhonglei=("zhonglei", lambda x: x.mode()[0] if len(x) > 0 else ""),
        xiaolei=("xiaolei", lambda x: x.mode()[0] if len(x) > 0 else ""),
        first_entry_date=("first_entry_date", "min"),
    ).reset_index()
    monthly = df.groupby(["sku", "wh", "year", "month"], as_index=False)["sales_qty"].sum()
    return monthly.merge(sku_meta, on="sku", how="left")


def build(files, out_path, allow_overlap=False):
    whmap = WarehouseMap()
    files = existing(files)
    if not files:
        raise SystemExit("没有找到任何销售明细文件，请检查 offline.json 的 sales_files 与 FENCANG_RAW_DIR")
    chunks, cov = scan(files, whmap)
    cov_table, problems = check_coverage(cov)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cov_table.to_csv(out_path.with_name("sales_month_coverage.csv"), index=False, encoding="utf-8-sig")
    if problems:
        msg = "销售明细月份重叠，可能重复计数：\n  " + "\n  ".join(problems)
        if not allow_overlap:
            raise MonthOverlapError(msg + "\n请核对文件内容（ingest/inspect_data_file.py），确认无误可加 --allow-overlap")
        log("⚠️  " + msg)
    monthly = aggregate(chunks)
    monthly.to_pickle(out_path)
    log(f"✅ {out_path.name}：{len(monthly):,} 条，{monthly['sku'].nunique():,} 个SKU，"
        f"覆盖 {cov_table['月份'].min()} ~ {cov_table['月份'].max()}")
    return monthly


def main():
    ap = argparse.ArgumentParser(description="月度销量主数据构建")
    ap.add_argument("--out", default=str(settings.CACHE_DIR / "warehouse_monthly.pkl"))
    ap.add_argument("--allow-overlap", action="store_true", help="确认月份重叠无误时放行（慎用）")
    args = ap.parse_args()
    cfg = settings.offline_config()
    build([settings.raw(f) for f in cfg["sales_files"]], args.out, args.allow_overlap)


if __name__ == "__main__":
    main()
