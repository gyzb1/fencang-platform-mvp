"""运行时数据加载：童装清单（商品主数据）、库存快照。上线后改由海鼎/数据中心同步。"""
from pathlib import Path

import pandas as pd

from ..inventory import InventorySnapshot
from ..model import ProductMaster


def load_products(brand_file):
    """品牌分类表（列 sku, 品牌分类），编码可能是 GBK / UTF-8。"""
    kids = set()
    path = Path(brand_file)
    if path.exists():
        bdf = None
        for enc in ("gbk", "utf-8-sig", "utf-8"):
            try:
                bdf = pd.read_csv(path, dtype=str, encoding=enc)
                break
            except (UnicodeDecodeError, pd.errors.ParserError):
                bdf = None
        if bdf is not None and {"sku", "品牌分类"} <= set(bdf.columns):
            kids = set(bdf.loc[bdf["品牌分类"].str.strip() == "童装", "sku"].str.strip())
    return ProductMaster(frozenset(kids))


def load_inventory(snapshot_pkl, date_file, code_to_name, big_categories):
    """SKU × 仓 当前库存快照 + 仓 × 大类 汇总。文件不存在返回空快照。"""
    snap_p = Path(snapshot_pkl)
    inv = InventorySnapshot(
        by_dalei={dl: {n: 0.0 for n in code_to_name.values()} for dl in big_categories})
    if not snap_p.exists():
        return inv
    date_p = Path(date_file)
    if date_p.exists():
        inv.snapshot_date = date_p.read_text(encoding="utf-8").strip()[:10]
    snap = pd.read_pickle(snap_p)
    inv.stock = {(s, int(w)): float(q) for s, w, q in zip(snap["sku"], snap["wh"], snap["stock"])}
    for dl, g in snap.groupby("dalei"):
        if str(dl) in inv.by_dalei:
            by = g.groupby("wh")["stock"].sum()
            for c, n in code_to_name.items():
                inv.by_dalei[str(dl)][n] = float(by.get(c, 0))
    return inv
