"""
基础比例：PIT 统计（自身历史 + 品类回退）与 GB 模型按「仓×大类」权重混合。

  老款：self_weight × 近 pit_window 月自身历史(近月衰减 pit_decay) + cat_weight × 品类回退
  新品：纯品类回退（小类 → 中类 → 大类 → 全站兜底）
  逐仓混合：(1−w[仓,大类])×统计 + w×GB，clip≥0，归一化

返回的向量顺序 == artifact.model_codes。
"""
import numpy as np
import pandas as pd

from .features import build_single_feature


def site_vec(art, asof):
    if asof not in art._site_cache:
        m = art.monthly
        h = m[(m.ym <= asof) & (m.ym >= asof - (art.hp.cat_window - 1))]
        v = h.groupby("wh")["sales_qty"].sum().reindex(art.model_codes).fillna(0).values.astype(float)
        s = v.sum()
        n = len(art.model_codes)
        art._site_cache[asof] = (v / s) if s > 0 else np.full(n, 1.0 / n)
    return art._site_cache[asof]


def cat_levels(art, asof):
    if asof in art._cat_cache:
        return art._cat_cache[asof]
    m = art.monthly
    h = m[(m.ym <= asof) & (m.ym >= asof - (art.hp.cat_window - 1))]
    levels = {}
    for col in ["xiaolei", "zhonglei", "dalei"]:
        sub = (h.groupby([col, "wh"])["sales_qty"].sum()
               .unstack("wh", fill_value=0).reindex(columns=art.model_codes, fill_value=0))
        d = {}
        for key, row in sub.iterrows():
            v = row.values.astype(float)
            if v.sum() > 0:
                d[str(key)] = v / v.sum()
        levels[col] = d
    art._cat_cache[asof] = levels
    return levels


def cat_ratio(art, dalei, zhonglei, xiaolei, asof):
    levels = cat_levels(art, asof)
    for col, val in [("xiaolei", xiaolei), ("zhonglei", zhonglei), ("dalei", dalei)]:
        found = levels.get(col, {}).get(str(val))
        if found is not None:
            return found
    return site_vec(art, asof)


def self_hist(art, sku, asof):
    h = art.sku_hist.get(sku)
    if h is None:
        return None
    h = h[(h.ym >= asof - (art.hp.pit_window - 1)) & (h.ym <= asof)]
    if h.empty:
        return None
    wt = np.exp(art.hp.pit_decay * (h["ym"].values - asof))
    acc = np.zeros(len(art.model_codes))
    whidx = {w: i for i, w in enumerate(art.model_codes)}
    for q, w, ww in zip(h["sales_qty"].values, wt, h["wh"].values):
        if ww in whidx:
            acc[whidx[ww]] += q * w
    s = acc.sum()
    return acc / s if s > 0 else None


def gb_ratio(art, sku, asof):
    h = art.sku_hist.get(sku)
    if h is None:
        return None
    h = h[(h.ym >= asof - 11) & (h.ym <= asof)]
    if h.empty or h["sales_qty"].sum() <= 0:
        return None
    y = (int(asof) - 1) // 12
    mo = (int(asof) - 1) % 12 + 1
    ref = pd.Timestamp(year=y, month=mo, day=28)
    feat = build_single_feature(sku, h, art.sku_meta, art.feat_cols, art.encoders,
                                art.model_codes, ref_date=ref)
    if feat is None:
        return None
    pred = np.clip(art.gb_model.predict(feat)[0], 0, 1).astype(float)
    s = pred.sum()
    return pred / s if s > 0 else None


def ml_weight(art, dalei):
    return np.array([art.ml_grid.get((art.code_to_name[w], str(dalei)), art.ml_default)
                     for w in art.model_codes], dtype=float)


def base_ratio(art, sku, dalei, zhonglei, xiaolei, asof):
    """返回 (比例向量, 是否有自身历史)。"""
    hr = self_hist(art, sku, asof)
    cv = cat_ratio(art, dalei, zhonglei, xiaolei, asof)
    has_history = hr is not None
    if hr is None:
        r = np.array(cv, dtype=float)
    else:
        r = art.hp.self_weight * hr + art.hp.cat_weight * np.array(cv, dtype=float)
        r = r / r.sum()
    gr = gb_ratio(art, sku, asof)
    if gr is not None:
        w = ml_weight(art, dalei)
        raw = (1.0 - w) * r + w * gr
        '''r = 统计比例：老办法，纯看历史销量，算出各仓该占多少（5 个数，加起来 100%）
            r = 0.7 × 自身历史比例 + 0.3 × 品类回退比例
            (没老款就按100%的品类回退比例算；
            取这款货最近 12 个月的销量，越近的月份越值钱)
            自身历史：按月度加权统计年度总销量
            品类回退：没找到小类(细分品类，如足球鞋)就依次回退到大类（如运动鞋）的销量
            
           gr = 模型预测：新办法，用训练好的 GB 模型算出来的各仓占比（也是 5 个数）
           w = 权重：一个 0~1 的数，决定信统计还是信模型，人工统计的
           raw反映归一化后各仓占比
        '''
        raw = np.clip(raw, 0, None)
        if raw.sum() > 0:
            r = raw / raw.sum()
    return r, has_history


def runrate(art, sku):
    """近 3 个可得月的各仓月均销量（预计出库速率），用于推算到货时剩余库存。"""
    h = art.sku_hist.get(sku)
    if h is None:
        return {w: 0.0 for w in art.model_codes}
    recent = h[h.ym >= art.latest_ym - 2]
    if recent.empty:
        return {w: 0.0 for w in art.model_codes}
    months = max(1, recent["ym"].nunique())
    s = recent.groupby("wh")["sales_qty"].sum()
    return {w: float(s.get(w, 0)) / months for w in art.model_codes}
