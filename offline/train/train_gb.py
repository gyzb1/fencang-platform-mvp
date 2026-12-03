#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
训练 GB 分仓比例模型：特征期（12 个月）→ 目标期 各仓销量占比（MultiOutputRegressor，逐仓一个 GBR）。
时间窗口见 offline/windows.py；整年窗口（如 2024 → 2025）与 V4 口径完全一致。

样本：成熟老款（首次入库距目标期第 5 个月月底超过 365 天）、特征期与目标期都有销量、且有库存记录的 SKU。
特征：大类/中类/小类编码、SKU 年龄、特征期总销量、特征期各仓占比、前 / 后 6 个月各仓占比。
线上推理特征构造见 fencang_core/features.py（同样取最近 12 个月、按前后两半拆，与这里口径一致）。

验证（windows.validation）：
  random  另训一个只用 (1−share) 样本的模型，在留出的 share 比例 SKU 上算误差；
  time    时间外验证：用验证期之前 12 个月做特征，让正式模型预测验证期的各仓占比（验证期不参与训练）。

输出（--out-dir，默认 <cache>）：
  model_gb.pkl  model_feat_cols.pkl  model_encoders.pkl   模型三件套
  model_feature_importance.json                          特征重要性（各仓 GBR 平均）
  train_report.json                                      样本数、MAE（等量平摊 / 统计方法 / GB）、留出验证

与 V4 validate_ml.py 的差异：
  · 训练样本按 SKU 排序。V4 遍历 Python set，顺序随进程哈希种子变化，同样数据重训结果不可复现。
  · 不再训练 RandomForest（线上未使用，V4 只用它出特征重要性）。
"""
import argparse
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from offline import settings                       # noqa: E402
from offline import windows as W                   # noqa: E402
from offline.common import WarehouseMap, log       # noqa: E402

DECAY, TREND_CAP = 0.15, 1.3
GB_PARAMS = dict(n_estimators=200, max_depth=4, learning_rate=0.05, min_samples_leaf=10, random_state=42)
VALID_SHARE = 0.2      # 留出验证缺省比例：随机 20% 的 SKU 不参与验证模型的训练，只用来算验证误差


def stat_predict(rows, codes, end):
    """对照用统计方法：近月加权 + 前后半段趋势修正（V4 validate_ml.stat_predict，无偏差修正表）。
    rows 为特征期 12 个月的行，end 为特征期最后一个月（年*12+月）；整年窗口时与 V4 相同。"""
    if rows.empty or rows["sales_qty"].sum() == 0:
        return None
    r = rows.copy()
    r["mn"] = r["ym"] - (end - W.FEATURE_MONTHS)            # 特征期内第几个月（1–12）
    r["w"] = np.exp(DECAY * (r["mn"] - W.FEATURE_MONTHS))
    wh_w = (r["sales_qty"] * r["w"]).groupby(r["wh"]).sum()
    total = wh_w.sum()
    if total == 0:
        return None
    ratios = {wh: float(wh_w.get(wh, 0)) / total for wh in codes}
    h1 = r[r["mn"] <= 6].groupby("wh")["sales_qty"].sum()
    h2 = r[r["mn"] >= 7].groupby("wh")["sales_qty"].sum()
    h1t, h2t = h1.sum(), h2.sum()
    if h1t > 0 and h2t > 0:
        h1s = {wh: float(h1.get(wh, 0)) / h1t for wh in codes}
        h2s = {wh: float(h2.get(wh, 0)) / h2t for wh in codes}
        adj = {wh: ratios[wh] * (max(1 / TREND_CAP, min(
            TREND_CAP, h2s[wh] / h1s[wh] if h1s[wh] > 0.02 and h2s[wh] > 0 else 1.0))) for wh in codes}
        t = sum(adj.values())
        if t > 0:
            ratios = {wh: adj[wh] / t for wh in codes}
    return ratios


def in_span(monthly, a, b):
    return monthly[(monthly["ym"] >= a) & (monthly["ym"] <= b)]


def build_features(hist, skus, meta_idx, feature, codes, encoders=None):
    """hist：特征期内的月度销量；feature：(起, 止)。encoders 给定时复用（时间外验证），否则新建。"""
    from sklearn.preprocessing import LabelEncoder
    mid = feature[0] + W.FEATURE_MONTHS // 2 - 1
    by_sku = {k: g for k, g in hist.groupby("sku")}
    rows = []
    for sku in skus:
        hist_rows = by_sku.get(sku)
        if hist_rows is None:
            continue
        wh_sales = hist_rows.groupby("wh")["sales_qty"].sum()
        total = wh_sales.sum()
        if total == 0:
            continue
        meta = meta_idx.loc[sku] if sku in meta_idx.index else {}
        row = {"sku": sku,
               "dalei": meta.get("dalei", "") if hasattr(meta, "get") else "",
               "zhonglei": meta.get("zhonglei", "") if hasattr(meta, "get") else "",
               "xiaolei": meta.get("xiaolei", "") if hasattr(meta, "get") else "",
               "sku_age": meta.get("days", 0) if hasattr(meta, "get") else 0,
               "total_sales": total}
        h1_s = hist_rows[hist_rows["ym"] <= mid].groupby("wh")["sales_qty"].sum()
        h2_s = hist_rows[hist_rows["ym"] > mid].groupby("wh")["sales_qty"].sum()
        h1t, h2t = h1_s.sum(), h2_s.sum()
        for wh in codes:
            row[f"ratio_{wh}"] = float(wh_sales.get(wh, 0)) / total
            row[f"h1ratio_{wh}"] = float(h1_s.get(wh, 0)) / h1t if h1t > 0 else 0
            row[f"h2ratio_{wh}"] = float(h2_s.get(wh, 0)) / h2t if h2t > 0 else 0
        rows.append(row)
    df = pd.DataFrame(rows)
    fit = encoders is None
    encoders = encoders or {}
    for col in ["dalei", "zhonglei", "xiaolei"]:
        vals = df[col].fillna("unknown") if len(df) else pd.Series([], dtype=str)
        if fit:
            le = LabelEncoder()
            df[col + "_enc"] = le.fit_transform(vals)
            encoders[col] = le
        else:                                  # 训练时没见过的品类按 unknown（没有则 0），与线上推理一致
            le = encoders[col]
            known = set(le.classes_)
            fallback = int(le.transform(["unknown"])[0]) if "unknown" in known else 0
            df[col + "_enc"] = [int(le.transform([v])[0]) if v in known else fallback for v in vals]
    return df, encoders


def sku_table(monthly):
    meta = monthly.groupby("sku").agg(
        first_entry_date=("first_entry_date", "min"),
        dalei=("dalei", lambda x: x.mode()[0] if len(x) > 0 else ""),
        zhonglei=("zhonglei", lambda x: x.mode()[0] if len(x) > 0 else ""),
        xiaolei=("xiaolei", lambda x: x.mode()[0] if len(x) > 0 else ""),
    ).reset_index()
    return meta


def samples(monthly, meta, inv_skus, feature, target, codes, encoders=None, sku_order="sorted"):
    """一对（特征期, 目标期）→ 特征表、目标占比、统计方法预测、候选数。"""
    m = meta.copy()
    # SKU 年龄的参照日：目标期第 5 个月月底（整年窗口即 5/31，与 V4 一致）
    m["days"] = (pd.Timestamp(W.month_end(target[0] + 4)) - m["first_entry_date"]).dt.days
    meta_idx = m.set_index("sku")
    hist, tgt = in_span(monthly, *feature), in_span(monthly, *target)
    valid = (set(m[m["days"] > 365]["sku"]) & set(hist["sku"]) & set(tgt["sku"]) & inv_skus)
    skus = sorted(valid) if sku_order == "sorted" else list(valid)
    candidates = {"历史销量 SKU": int(m["sku"].nunique()), "成熟老款": int((m["days"] > 365).sum()),
                  "满足全部条件": len(skus)}
    feat_df, encoders = build_features(hist, skus, meta_idx, feature, codes, encoders)
    tsum = tgt.groupby(["sku", "wh"])["sales_qty"].sum()
    y_rows, keep = [], []
    for sku in feat_df["sku"] if len(feat_df) else []:
        t = tsum.loc[sku]
        tt = t.sum()
        if tt == 0:
            continue
        y_rows.append([t.get(wh, 0) / tt for wh in codes])
        keep.append(sku)
    feat_df = feat_df[feat_df["sku"].isin(keep)].reset_index(drop=True) if len(feat_df) else feat_df
    by_sku = {k: g for k, g in hist.groupby("sku")}
    stat = []
    for sku in keep:
        p = stat_predict(by_sku[sku], codes, feature[1])
        stat.append([0.2] * len(codes) if p is None else [p[wh] for wh in codes])
    return feat_df, np.array(y_rows), np.array(stat), candidates, encoders


def train(monthly_path, inventory_path, out_dir, feature, target, validation=None, sku_order="sorted", validate=True):
    """feature / target：(起, 止)，年*12+月；validation 见文件头。"""
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.multioutput import MultiOutputRegressor

    validation_cfg = validation or {"mode": "random", "share": VALID_SHARE}
    codes = WarehouseMap().model_codes
    if feature[1] - feature[0] + 1 != W.FEATURE_MONTHS:
        raise SystemExit(f"特征期必须是 {W.FEATURE_MONTHS} 个月（线上推理取最近 {W.FEATURE_MONTHS} 个月），现在是 {W.text(*feature)}")
    log(f"训练口径：特征 {W.text(*feature)} → 目标 {W.text(*target)}，仓 {codes}")
    monthly = pd.read_pickle(monthly_path)
    monthly["month"] = monthly["month"].astype(str).str.zfill(2)
    monthly["ym"] = monthly["year"].astype(int) * 12 + monthly["month"].astype(int)
    inv_skus = set(pd.read_pickle(inventory_path)["sku"])
    meta = sku_table(monthly)

    feat_df, y, stat, candidates, encoders = samples(monthly, meta, inv_skus, feature, target, codes, sku_order=sku_order)
    log(f"  有效SKU：{candidates['满足全部条件']:,} 个")
    feat_cols = (["dalei_enc", "zhonglei_enc", "xiaolei_enc", "sku_age", "total_sales"]
                 + [f"ratio_{wh}" for wh in codes]
                 + [f"h1ratio_{wh}" for wh in codes]
                 + [f"h2ratio_{wh}" for wh in codes])
    if len(y) < 50:
        raise SystemExit(f"有效样本只有 {len(y)} 个，太少无法训练；请检查特征期 / 目标期是否都有销量数据")
    X = feat_df[feat_cols].values
    log(f"  有效样本：{len(y):,} 个，训练 GB（逐仓 {len(codes)} 个）...")

    def normalize(p):
        p = np.clip(p, 0, 1)
        s = p.sum(axis=1, keepdims=True)
        return p / np.where(s == 0, 1, s)

    def maes(pred, truth, st):
        return {"等量平摊": float(np.mean(np.abs(1.0 / len(codes) - truth))),
                "统计方法": float(np.mean(np.abs(st - truth))),
                "GB": float(np.mean(np.abs(pred - truth)))}

    # 随机留出：另训一个只用其余样本的模型，在留出的 SKU 上算误差；正式模型仍用全部样本（结果与之前一致、可复现）
    validation = None
    if validate and validation_cfg["mode"] == "random":
        share = float(validation_cfg.get("share", VALID_SHARE))
        idx = np.random.RandomState(42).permutation(len(y))
        nv = int(round(len(y) * share))
        va, tr = idx[:nv], idx[nv:]
        log(f"  留出验证：训练 {len(tr):,} / 验证 {len(va):,}")
        gv = MultiOutputRegressor(GradientBoostingRegressor(**GB_PARAMS), n_jobs=1).fit(X[tr], y[tr])
        pv = normalize(gv.predict(X[va]))
        validation = {"mode": "random", "train_samples": int(len(tr)), "samples": int(len(va)), "share": share,
                      "mae": maes(pv, y[va], stat[va]),
                      "mae_by_wh": {str(wh): float(np.mean(np.abs(pv[:, i] - y[va, i]))) for i, wh in enumerate(codes)}}

    gb = MultiOutputRegressor(GradientBoostingRegressor(**GB_PARAMS), n_jobs=1)
    gb.fit(X, y)

    # 时间外验证：验证期之前 12 个月做特征，正式模型预测验证期
    if validate and validation_cfg["mode"] == "time":
        vt = tuple(validation_cfg["span"])
        vf = (vt[0] - W.FEATURE_MONTHS, vt[0] - 1)
        vdf, vy, vstat, vcand, _ = samples(monthly, meta, inv_skus, vf, vt, codes, encoders=encoders, sku_order=sku_order)
        log(f"  时间外验证：特征 {W.text(*vf)} → 验证 {W.text(*vt)}，样本 {len(vy):,} 个")
        if len(vy):
            pv = normalize(gb.predict(vdf[feat_cols].values))
            validation = {"mode": "time", "samples": int(len(vy)), "feature_window": W.text(*vf), "window": W.text(*vt),
                          "candidates": vcand, "mae": maes(pv, vy, vstat),
                          "mae_by_wh": {str(wh): float(np.mean(np.abs(pv[:, i] - vy[:, i]))) for i, wh in enumerate(codes)}}
        else:
            validation = {"mode": "time", "samples": 0, "feature_window": W.text(*vf), "window": W.text(*vt),
                          "candidates": vcand, "mae": None, "mae_by_wh": {}}

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(gb, out_dir / "model_gb.pkl")
    joblib.dump(feat_cols, out_dir / "model_feat_cols.pkl")
    joblib.dump(encoders, out_dir / "model_encoders.pkl")
    fi = np.mean([e.feature_importances_ for e in gb.estimators_], axis=0)
    (out_dir / "model_feature_importance.json").write_text(
        json.dumps({k: float(v) for k, v in zip(feat_cols, fi)}, ensure_ascii=False, indent=2),
        encoding="utf-8")

    # ---- 评估：等量平摊 / 统计方法 / GB 的样本内 MAE（与 V4 validate_ml 的对比口径一致）----
    gb_pred = normalize(gb.predict(X))
    base = np.full_like(y, 1.0 / len(codes))
    mae = {name: float(np.mean(np.abs(p - y))) for name, p in
           [("等量平摊", base), ("统计方法", stat), ("GB", gb_pred)]}
    ref = W.month_end(target[0] + 4)
    report = {"feature_window": W.text(*feature), "target_window": W.text(*target), "warehouses": codes,
              "samples": int(len(y)), "candidates": candidates, "features": feat_cols, "validation": validation,
              "sample_rule": f"成熟老款（首次入库距 {ref} 超过 365 天）、特征期与目标期都有销量、且有库存记录的 SKU",
              "gb_params": GB_PARAMS, "mae": mae,
              "mae_by_wh": {str(wh): float(np.mean(np.abs(gb_pred[:, i] - y[:, i])))
                            for i, wh in enumerate(codes)},
              "gb_vs_stat_improve": round((mae["统计方法"] - mae["GB"]) / mae["统计方法"], 4)}
    (out_dir / "train_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
    log(f"✅ 模型已保存 → {out_dir}  MAE: " + "  ".join(f"{k} {v:.4f}" for k, v in mae.items()))
    return gb, X, y, report


def main():
    ap = argparse.ArgumentParser(description="训练 GB 分仓比例模型")
    ap.add_argument("--monthly", default=str(settings.CACHE_DIR / "warehouse_monthly.pkl"))
    ap.add_argument("--inventory", default=str(settings.CACHE_DIR / "inventory_wh_avg.pkl"))
    ap.add_argument("--out-dir", default=str(settings.CACHE_DIR))
    args = ap.parse_args()
    w = W.normalize(settings.offline_config()["windows"])
    train(args.monthly, args.inventory, args.out_dir, w["feature"], w["target"], w["validation"])


if __name__ == "__main__":
    main()
