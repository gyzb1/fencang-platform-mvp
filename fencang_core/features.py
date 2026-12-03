"""GB 推理用的单 SKU 特征构造（与 V4 validate_ml.py 训练口径一致，复用训练时的 encoder）。"""
import numpy as np
import pandas as pd


def build_single_feature(sku, history_rows, sku_meta, feat_cols, encoders, model_codes, ref_date=None):
    s25 = history_rows
    wh_sales = s25.groupby("wh")["sales_qty"].sum()
    total = wh_sales.sum()
    if total == 0:
        return None

    meta = sku_meta.loc[sku] if sku in sku_meta.index else {}
    dalei = meta.get("dalei", "") if hasattr(meta, "get") else ""
    zhonglei = meta.get("zhonglei", "") if hasattr(meta, "get") else ""
    xiaolei = meta.get("xiaolei", "") if hasattr(meta, "get") else ""
    sku_age = meta.get("days", 0) if hasattr(meta, "get") else 0
    if ref_date is not None and hasattr(meta, "get"):
        fed = meta.get("first_entry_date", pd.NaT)
        if pd.notna(fed):
            sku_age = max(0, (pd.Timestamp(ref_date) - fed).days)

    wh_ratios = {wh: float(wh_sales.get(wh, 0)) / total for wh in model_codes}
    if "ym" not in s25.columns:
        s25 = s25.copy()
        s25["ym"] = s25["year"].astype(int) * 12 + s25["month"].astype(int)
    min_ym = int(s25["ym"].min())
    max_ym = int(s25["ym"].max())
    mid_ym = min_ym + (max_ym - min_ym) // 2
    h1_s = s25[s25["ym"] <= mid_ym].groupby("wh")["sales_qty"].sum()
    h2_s = s25[s25["ym"] > mid_ym].groupby("wh")["sales_qty"].sum()
    h1t, h2t = h1_s.sum(), h2_s.sum()
    h1r = {wh: float(h1_s.get(wh, 0)) / h1t if h1t > 0 else 0 for wh in model_codes}
    h2r = {wh: float(h2_s.get(wh, 0)) / h2t if h2t > 0 else 0 for wh in model_codes}

    feat_row = {}
    for cat_col, cat_val in [("dalei", dalei), ("zhonglei", zhonglei), ("xiaolei", xiaolei)]:
        le = encoders[cat_col]
        if cat_val in le.classes_:
            feat_row[cat_col + "_enc"] = int(le.transform([cat_val])[0])
        elif "unknown" in le.classes_:
            feat_row[cat_col + "_enc"] = int(le.transform(["unknown"])[0])
        else:
            feat_row[cat_col + "_enc"] = 0

    feat_row["sku_age"] = float(sku_age)
    feat_row["total_sales"] = float(total)
    for wh in model_codes:
        feat_row[f"ratio_{wh}"] = wh_ratios[wh]
        feat_row[f"h1ratio_{wh}"] = h1r[wh]
        feat_row[f"h2ratio_{wh}"] = h2r[wh]

    arr = np.array([[feat_row[c] for c in feat_cols]], dtype=float)
    return np.nan_to_num(arr, nan=0.0)
