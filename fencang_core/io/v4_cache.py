"""
模型产物加载：从缓存目录读（V4 cache 或离线工作目录 workspace/cache，结构一致）。
第 5 步落地版本化产物包后，由 artifact 包加载取代本模块。
"""
import re
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from ..artifact import HyperParams, ModelArtifact, SizeDistribution


def _mode(x):
    return x.mode().iloc[0] if len(x.mode()) else ""


def load_monthly(path):
    m = pd.read_pickle(path)
    m["mi"] = m["month"].astype(int)
    m["ym"] = m.year * 12 + m.mi
    return m


def load_sku_meta(m):
    return m.groupby("sku").agg(
        first_entry_date=("first_entry_date", "min"),
        dalei=("dalei", _mode),
        zhonglei=("zhonglei", _mode),
        xiaolei=("xiaolei", _mode)).reset_index().set_index("sku")


def load_ml_grid(path):
    grid, default = {}, 0.5
    path = Path(path)
    if path.exists():
        gdf = pd.read_csv(path, dtype=str)
        for _, r in gdf.iterrows():
            wh_, dl_ = str(r["仓"]).strip(), str(r["大类"]).strip()
            try:
                w = min(1.0, max(0.0, float(r["ml_weight"])))
            except Exception:
                continue
            if wh_ == "其他" and dl_ == "其他":
                default = w
            else:
                grid[(wh_, dl_)] = w
    return grid, default


def load_size_distribution(sku_size_pkl, category_csv, code_to_name):
    """category_csv：品类级尺码分布宽表（None 或不存在 = 只用 SKU 级）。"""
    sku_dist = {}
    p = Path(sku_size_pkl)
    if p.exists():
        df = pd.read_pickle(p)
        for (sku, wh), grp in df.groupby(["sku", "wh"]):
            t = grp["qty"].sum()
            if t > 0:
                sku_dist[(sku, int(wh))] = dict(zip(grp["size"], grp["qty"] / t))
    cat_dist = None
    if category_csv is not None and Path(category_csv).exists():
        cdf = pd.read_csv(category_csv, encoding="utf-8-sig")
        cat_dist = cdf.rename(columns={"大类": "dalei", "中类": "zhonglei", "小类": "xiaolei"})
    cat_columns = {c: f"{n}({c})" for c, n in code_to_name.items()}
    return SizeDistribution(sku_dist, cat_dist, cat_columns)


def load_geo_factors(path, names):
    """因子表月×仓 → 各仓月均有效因子。文件不存在返回 None。"""
    path = Path(path)
    if not path.exists():
        return None
    gf = pd.read_pickle(path)
    avg = gf.groupby("仓")["有效因子f"].mean()
    return {n: float(avg.get(n, 1.0)) for n in names}


def model_codes_from_features(feat_cols):
    """GB 训练时的仓码，按特征列 ratio_<仓码> 的顺序（== 模型输出顺序）。"""
    return [int(m.group(1)) for c in feat_cols if (m := re.fullmatch(r"ratio_(\d+)", c))]


def load_artifact_from_cache(cache_dir, ml_grid_path, size_category_csv, code_to_name,
                             version="workspace-cache", model_dir=None):
    """从一个缓存目录加载模型产物（离线工作目录、V4 cache、平台训练产物包结构相同）。

    code_to_name：训练时 仓码 → 仓短名（权重网格与 geo 因子按短名索引）。
    model_dir：GB 模型三件套另取的目录（缺省同 cache_dir）；回测「旧模型 × 新数据」对照时用。
    """
    cache = Path(cache_dir)
    mdir = Path(model_dir) if model_dir else cache
    m = load_monthly(cache / "warehouse_monthly.pkl")
    feat_cols = joblib.load(mdir / "model_feat_cols.pkl")
    codes = model_codes_from_features(feat_cols)
    missing = [c for c in codes if c not in code_to_name]
    if missing:
        raise ValueError(f"模型仓码 {missing} 没有对应的仓短名")
    names = [code_to_name[c] for c in codes]
    grid, default = load_ml_grid(ml_grid_path)
    return ModelArtifact(
        version=version,
        model_codes=codes,
        code_to_name={c: code_to_name[c] for c in codes},
        monthly=m,
        latest_ym=int(m["ym"].max()),
        sku_meta=load_sku_meta(m),
        sku_hist={sku: g.copy() for sku, g in m.groupby("sku", sort=False)},
        gb_model=joblib.load(mdir / "model_gb.pkl"),
        feat_cols=feat_cols,
        encoders=joblib.load(mdir / "model_encoders.pkl"),
        ml_grid=grid,
        ml_default=default,
        sizes=load_size_distribution(cache / "sku_size_dist.pkl", size_category_csv,
                                     {c: code_to_name[c] for c in codes}),
        geo_factors=load_geo_factors(cache / "geo_debias_factors.pkl", names),
        hp=HyperParams(),
    )


def load_artifact(model_dir, code_to_name, version="v4-cache"):
    """初始模型目录（models/initial）：缓存文件、ml_weight_grid.csv、size_wh_dist.csv 都在同一层，与产物包结构相同。"""
    d = Path(model_dir)
    return load_artifact_from_cache(d, d / "ml_weight_grid.csv", d / "size_wh_dist.csv", code_to_name, version)
