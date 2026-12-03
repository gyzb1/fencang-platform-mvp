"""
兜底比例：模型不可用时的替代比例（平台设计 8.2）。

  1. 该 SKU 近 window 个月各仓销售占比（截至 asof，不衰减、不混 GB）
  2. 品类（小类 → 中类 → 大类）近 window 个月各仓销售占比
  3. 业务配置的固定比例（按仓名）；没配时各模型仓均分

两种用法：应急切换（配置 FallbackConfig.active，全部批次改用兜底）、自动降级（单批模型比例出错或
结果无效时该批改用兜底）。兜底比例之后照常经过规则层（继任、覆盖变更、应急暂停、起分量……）。
返回的向量长度 == 全部仓（模型仓在前、新仓在后），与 Allocator.ratio 的模型比例同维。
"""
import numpy as np

LEVELS = ("SKU 近期销售", "品类近期销售", "固定比例")


def _shares(v):
    v = np.asarray(v, dtype=float)
    s = v.sum()
    return v / s if np.isfinite(s) and s > 0 else None


def sku_vec(art, sku, asof, window):
    h = art.sku_hist.get(sku)
    if h is None:
        return None
    h = h[(h.ym >= asof - (window - 1)) & (h.ym <= asof)]
    if h.empty:
        return None
    s = h.groupby("wh")["sales_qty"].sum().reindex(art.model_codes).fillna(0).values
    return _shares(s)


def cat_vec(art, dalei, zhonglei, xiaolei, asof, window):
    """返回 (比例, 命中的层级描述)；都没有返回 (None, None)。"""
    key = ("fallback", asof, window)
    if key not in art._cat_cache:
        m = art.monthly
        h = m[(m.ym <= asof) & (m.ym >= asof - (window - 1))]
        levels = {}
        for col in ("xiaolei", "zhonglei", "dalei"):
            sub = (h.groupby([col, "wh"])["sales_qty"].sum()
                   .unstack("wh", fill_value=0).reindex(columns=art.model_codes, fill_value=0))
            levels[col] = {str(k): r for k, r in ((k, _shares(row.values)) for k, row in sub.iterrows())
                           if r is not None}
        art._cat_cache[key] = levels
    levels = art._cat_cache[key]
    for col, label, val in (("xiaolei", "小类", xiaolei), ("zhonglei", "中类", zhonglei), ("dalei", "大类", dalei)):
        if val:
            found = levels[col].get(str(val))
            if found is not None:
                return found, f"{label}「{val}」"
    return None, None


def fixed_vec(names, fixed, model_names):
    v = _shares([float(fixed.get(n, 0.0)) for n in names]) if fixed else None
    if v is not None:
        return v, "业务配置"
    eq = np.array([1.0 if n in model_names else 0.0 for n in names])
    return eq / eq.sum(), "未配置，模型仓均分"


def ratio(art, names, sku, dalei, zhonglei, xiaolei, asof, window=12, fixed=None):
    """返回 (比例向量, 有无自身近期销售, {level, basis})。"""
    pad = len(names) - len(art.model_codes)
    try:
        v = sku_vec(art, sku, asof, window)
        if v is not None:
            return np.concatenate([v, np.zeros(pad)]), True, {"level": LEVELS[0], "basis": f"近 {window} 个月"}
        v, basis = cat_vec(art, dalei, zhonglei, xiaolei, asof, window)
        if v is not None:
            return np.concatenate([v, np.zeros(pad)]), False, {"level": LEVELS[1], "basis": basis}
    except Exception as e:          # 历史销量本身也坏了：只剩固定比例
        basis_err = f"历史销量不可用（{type(e).__name__}）"
    else:
        basis_err = None
    v, basis = fixed_vec(names, fixed or {}, set(art.model_names))
    return v, False, {"level": LEVELS[2], "basis": basis_err or basis}


def model_ratio_invalid(r):
    """模型比例是否不能用：有 NaN / 负数 / 合计不为正。"""
    r = np.asarray(r, dtype=float)
    return (not np.all(np.isfinite(r))) or (r < 0).any() or r.sum() <= 0
