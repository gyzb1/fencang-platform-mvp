#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
尺码分布（仓内按尺码拆分用）：
  sku    SKU × 仓 × 尺码 销量（windows 的 SKU 尺码月份，缺省 = 训练目标期）→ <cache>/sku_size_dist.pkl  列 sku, wh, size, qty
  category 品类(小类/中类/大类) × 尺码 的各仓分布（截至目标期最后一个月）→ <cache>/size_wh_dist.csv
         （另存明细 size_wh_detail.csv 供审查）

线上拆尺码：SKU 级优先，缺失回退品类级（小类 → 中类 → 大类）。
口径同 V4 build_sku_size_dist.py / build_size_region_dist.py。
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from offline import settings                                                           # noqa: E402
from offline import windows as W                                                       # noqa: E402
from offline.common import WarehouseMap, existing, load_brand_filter, log, read_chunks  # noqa: E402

MIN_SKU_XIAOLEI = 3
MIN_SKU_ZHONGLEI = 5


# ---------------------------------------------------------------- SKU 级
def build_sku(files, span, out_path, brand_skus=None):
    """span：(起, 止)，年*12+月。"""
    whmap = WarehouseMap()
    usecols, names = [0, 3, 7, 16, 22], ["date", "warehouse_code", "sku", "sales_qty", "size"]
    parts, total = [], 0
    for f in existing(files):
        log(f"  读取：{f.name}")
        for i, chunk in enumerate(read_chunks(f, usecols, names)):
            total += len(chunk)
            chunk["date"] = pd.to_datetime(chunk["date"], errors="coerce")
            chunk = chunk[chunk["date"].notna()]
            ymv = chunk["date"].dt.year * 12 + chunk["date"].dt.month
            chunk = chunk[(ymv >= span[0]) & (ymv <= span[1])].copy()
            if chunk.empty:
                continue
            chunk["warehouse_code"] = pd.to_numeric(chunk["warehouse_code"], errors="coerce")
            chunk = chunk[chunk["warehouse_code"].isin(whmap.ec_codes)].copy()
            chunk["wh"] = chunk["warehouse_code"].astype(int).map(whmap.code_merge)
            chunk = chunk[~chunk["sku"].isin([r"\N", "N", ""])]
            chunk = chunk[~chunk["size"].isin([r"\N", "N", "", "000"])]
            chunk.dropna(subset=["sku", "size", "wh"], inplace=True)
            if brand_skus is not None:
                chunk = chunk[chunk["sku"].isin(brand_skus)]
            chunk["sales_qty"] = pd.to_numeric(chunk["sales_qty"], errors="coerce").fillna(0)
            chunk = chunk[chunk["sales_qty"] > 0]
            if chunk.empty:
                continue
            parts.append(chunk.groupby(["sku", "wh", "size"])["sales_qty"].sum().reset_index())
            if (i + 1) % 20 == 0:
                log(f"    [{f.name}] 已读 {total:,} 行")
    if not parts:
        raise SystemExit("SKU 尺码分布：过滤后无数据")
    result = (pd.concat(parts, ignore_index=True)
              .groupby(["sku", "wh", "size"])["sales_qty"].sum().reset_index()
              .rename(columns={"sales_qty": "qty"}))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    result.to_pickle(out_path)
    log(f"✅ {Path(out_path).name}：{len(result):,} 条，{result['sku'].nunique():,} 个SKU（{W.text(*span)}）")
    return result


# ---------------------------------------------------------------- 品类级
def _load_category_rows(files, until, whmap):
    usecols = [0, 3, 7, 10, 11, 12, 16, 22]
    names = ["date", "warehouse_code", "sku", "dalei", "zhonglei", "xiaolei", "sales_qty", "size"]
    labels = {c: whmap.label(m) for c, m in whmap.code_merge.items()}
    frames = []
    for f in existing(files):
        log(f"  读取：{f.name}")
        chunks, total = [], 0
        for i, chunk in enumerate(read_chunks(f, usecols, names)):
            total += len(chunk)
            chunk["date"] = pd.to_datetime(chunk["date"], errors="coerce")
            chunk = chunk[chunk["date"].notna()]
            chunk = chunk[chunk["date"].dt.year * 12 + chunk["date"].dt.month <= until].copy()
            if chunk.empty:
                continue
            chunk["warehouse_code"] = pd.to_numeric(chunk["warehouse_code"], errors="coerce")
            chunk = chunk[chunk["warehouse_code"].isin(whmap.ec_codes)].copy()
            chunk = chunk[~chunk["sku"].isin([r"\N", "", "N"])]
            chunk = chunk[~chunk["size"].isin([r"\N", "", "N"])]
            chunk.dropna(subset=["sku", "size", "dalei", "zhonglei", "xiaolei"], inplace=True)
            chunk["wh_label"] = chunk["warehouse_code"].map(labels)
            chunk["sales_qty"] = pd.to_numeric(chunk["sales_qty"], errors="coerce").fillna(0)
            chunk = chunk[chunk["sales_qty"] > 0]
            chunks.append(chunk[["sku", "dalei", "zhonglei", "xiaolei", "size", "wh_label", "sales_qty"]])
            if (i + 1) % 20 == 0:
                log(f"    已处理 {total:,} 行")
        frames.append(pd.concat(chunks, ignore_index=True))
    return pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]


def _size_ratio(size_wh_df, group_cols, sku_df, min_sku, wh_cols):
    total = (size_wh_df.groupby(group_cols + ["size"])["sales_qty"].sum()
             .reset_index().rename(columns={"sales_qty": "total_sales"}))
    df = size_wh_df.merge(total, on=group_cols + ["size"])
    df["ratio"] = df["sales_qty"] / df["total_sales"]
    df = df.merge(sku_df, on=group_cols)
    all_wh = set(wh_cols)
    has_all = (df.groupby(group_cols)["wh_label"].apply(lambda x: all_wh.issubset(set(x)))
               .reset_index().rename(columns={"wh_label": "has_all_wh"}))
    df = df.merge(has_all, on=group_cols)
    df["is_sufficient"] = (df["sku_count"] >= min_sku) & df["has_all_wh"]
    return df


def build_category(files, until, out_dir, brand_skus=None):
    """until：截至哪个月（年*12+月）。"""
    whmap = WarehouseMap()
    wh_cols = [whmap.label(c) for c in whmap.model_codes]
    df = _load_category_rows(files, until, whmap)
    if brand_skus is not None:
        df = df[df["sku"].isin(brand_skus)]

    keys = {"小类": ["dalei", "zhonglei", "xiaolei"], "中类": ["dalei", "zhonglei"], "大类": ["dalei"]}
    mins = {"小类": MIN_SKU_XIAOLEI, "中类": MIN_SKU_ZHONGLEI, "大类": 1}
    parts = {}
    for level in ("小类", "中类", "大类"):
        k = keys[level]
        agg = df.groupby(k + ["size", "wh_label"])["sales_qty"].sum().reset_index()
        skus = df.groupby(k if len(k) > 1 else k[0])["sku"].nunique().reset_index() \
            .rename(columns={"sku": "sku_count"})
        r = _size_ratio(agg, k, skus, mins[level], wh_cols)
        r["level"] = level
        r = r.rename(columns={"dalei": "大类", "zhonglei": "中类", "xiaolei": "小类"})
        for c in ("中类", "小类"):
            if c not in r.columns:
                r[c] = ""
        parts[level] = r
    cols = ["level", "大类", "中类", "小类", "size", "wh_label",
            "sales_qty", "total_sales", "ratio", "sku_count", "is_sufficient"]
    df_all = pd.concat([parts["大类"][cols], parts["中类"][cols], parts["小类"][cols]], ignore_index=True)

    pivot = df_all.pivot_table(
        index=["level", "大类", "中类", "小类", "size", "sku_count", "is_sufficient"],
        columns="wh_label", values="ratio", aggfunc="first").reset_index()
    pivot.columns.name = None
    for wh in wh_cols:
        if wh not in pivot.columns:
            pivot[wh] = 0.0
    pivot = pivot.fillna(0)
    id_cols = ["level", "大类", "中类", "小类", "size", "sku_count", "is_sufficient"]
    pivot = pivot[id_cols + wh_cols]
    pivot["ratio_sum"] = pivot[wh_cols].sum(axis=1)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pivot.to_csv(out_dir / "size_wh_dist.csv", index=False, encoding="utf-8-sig")
    df_all.to_csv(out_dir / "size_wh_detail.csv", index=False, encoding="utf-8-sig")
    log(f"✅ size_wh_dist.csv：{len(pivot):,} 条（截至 {W.label(until)}）")
    return pivot


def main():
    ap = argparse.ArgumentParser(description="尺码分布构建")
    ap.add_argument("what", choices=["sku", "category", "all"])
    args = ap.parse_args()
    cfg = settings.offline_config()
    files = [settings.raw(f) for f in cfg["size_history_files"]]
    w = W.normalize(cfg["windows"])
    if args.what in ("sku", "all"):
        build_sku(files, w["size_sku"], settings.CACHE_DIR / "sku_size_dist.pkl")
    if args.what in ("category", "all"):
        build_category(files, w["size_until"], settings.CACHE_DIR)


if __name__ == "__main__":
    main()
