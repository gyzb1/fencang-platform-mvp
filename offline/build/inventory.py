#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
库存相关缓存：
  current_system  回测用「现有系统」代理：SKU × 仓 历史库存合计（截至 cutoff，防泄漏）
                  → <cache>/inventory_wh_avg.pkl   列 sku, wh, dalei, total_inventory
                  也用于训练样本筛选（有库存记录的 SKU）。
  snapshot        当前库存快照：取库存文件最后一天的正常库存
                  → <cache>/inventory_current_snapshot.pkl  列 sku, wh, dalei, stock
                    <cache>/inventory_snapshot_date.txt
                  上线后由海鼎/数据中心的库存接口取代。

库存明细只有仓名没有仓码，按 config/seed/warehouses.json 的 history_names 映射到当前仓。
口径同 V4 build_human_dist.py / build_inventory_snapshot.py。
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


def build_current_system(files, cutoff, out_path, brand_skus=None):
    whmap = WarehouseMap()
    cutoff_ts = pd.Timestamp(cutoff)
    usecols = [0, 3, 6, 11, 14, 16]
    names = ["date", "sku", "dalei", "wh_name", "bad_status", "daily_stock"]
    parts, total, kept = [], 0, 0
    for f in existing(files):
        log(f"  读取：{f.name}（库存日期 ≤ {cutoff}）")
        for i, chunk in enumerate(read_chunks(f, usecols, names)):
            total += len(chunk)
            chunk["date"] = pd.to_datetime(chunk["date"], errors="coerce")
            chunk = chunk[chunk["date"].notna() & (chunk["date"] <= cutoff_ts)].copy()
            if chunk.empty:
                continue
            chunk["wh"] = chunk["wh_name"].map(whmap.name_to_code)
            chunk = chunk[chunk["wh"].notna()].copy()
            chunk["wh"] = chunk["wh"].astype(int)
            if brand_skus is not None:
                chunk = chunk[chunk["sku"].isin(brand_skus)]
            chunk = chunk[chunk["bad_status"] == "正常库存"]
            chunk["daily_stock"] = pd.to_numeric(chunk["daily_stock"], errors="coerce").fillna(0)
            chunk = chunk[chunk["daily_stock"] > 0]
            chunk.dropna(subset=["sku", "wh"], inplace=True)
            if chunk.empty:
                continue
            parts.append(chunk.groupby(["sku", "wh", "dalei"])["daily_stock"].sum().reset_index())
            kept += len(chunk)
            if (i + 1) % 20 == 0:
                log(f"    已读 {total:,} 行 | 有效 {kept:,} 行")
    if not parts:
        raise SystemExit("现有系统代理：过滤后无数据，请检查截止日期与库存文件")
    out = (pd.concat(parts, ignore_index=True)
           .groupby(["sku", "wh", "dalei"])["daily_stock"].sum().reset_index()
           .rename(columns={"daily_stock": "total_inventory"}))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    out.to_pickle(out_path)
    log(f"✅ {Path(out_path).name}：{len(out):,} 条，{out['sku'].nunique():,} 个SKU")
    return out


def build_snapshot(path, out_path, date_path):
    whmap = WarehouseMap()
    last = None
    for ch in read_chunks(path, [0], ["date"], chunksize=1_000_000):
        d = ch["date"].dropna().max()
        if last is None or d > last:
            last = d
    log(f"  库存快照日期（文件最后一天）：{last}")
    usecols = [0, 3, 6, 9, 11, 14, 16]
    names = ["date", "sku", "dalei", "brand", "wh_name", "bad", "stock"]
    parts = []
    for ch in read_chunks(path, usecols, names):
        ch = ch[ch["date"] == last]
        if ch.empty:
            continue
        ch = ch[ch["bad"] == "正常库存"]
        ch["wh"] = ch["wh_name"].map(whmap.name_to_code)
        ch = ch[ch["wh"].notna()]
        ch["stock"] = pd.to_numeric(ch["stock"], errors="coerce").fillna(0)
        ch = ch[ch["stock"] > 0]
        parts.append(ch[["sku", "wh", "dalei", "stock"]])
    out = pd.concat(parts, ignore_index=True).groupby(["sku", "wh", "dalei"], as_index=False)["stock"].sum()
    out["wh"] = out["wh"].astype(int)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    out.to_pickle(out_path)
    Path(date_path).write_text(str(last), encoding="utf-8")
    log(f"✅ {Path(out_path).name}：{len(out):,} 条，合计 {int(out['stock'].sum()):,} 件（{last}）")
    return out


def main():
    ap = argparse.ArgumentParser(description="库存缓存构建")
    ap.add_argument("what", choices=["current_system", "snapshot", "all"])
    args = ap.parse_args()
    cfg = settings.offline_config()
    if args.what in ("current_system", "all"):
        brand = load_brand_filter(settings.raw("品牌分类.csv"), cfg["brand_include"]["current_system"])
        build_current_system([settings.raw(f) for f in cfg["current_system_inventory_files"]],
                             W.normalize(cfg["windows"])["current_system_cutoff"],
                             settings.CACHE_DIR / "inventory_wh_avg.pkl", brand)
    if args.what in ("snapshot", "all"):
        build_snapshot(settings.raw(cfg["snapshot_inventory_file"]),
                       settings.CACHE_DIR / "inventory_current_snapshot.pkl",
                       settings.CACHE_DIR / "inventory_snapshot_date.txt")


if __name__ == "__main__":
    main()
