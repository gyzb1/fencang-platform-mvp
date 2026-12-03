"""
地区归属调整：业务把「地区 → 应发仓」改了（如 2026-08 山东 临沂/日照/潍坊/枣庄 天津组 → 上海组），
在分仓比例上乘仓级权重再归一化。与 geo 完全独立：geo 是模型干预，这里只是规则对齐。

权重推导：
  moved   = Σ donors 各仓「发往迁出地区」件数
  接收组  = 1 + moved / Σ接收组总发货
  donor   = 1 − 该仓发往迁出地区 / 该仓总发货
  其它仓  = 1
构造保证 Σ(仓总发货 × 权重) == Σ仓总发货。

⚠️ base 必须取迁仓完成后的稳定期（V4 取 2026 全年），不能取多年平均，原因见 docs/算法口径.md。
"""
import numpy as np


def compute_weights(cfg, mode=None):
    """返回 {仓短名: 因子}，覆盖 cfg.base 里的全部仓。"""
    mode = mode or cfg.mode
    if mode not in cfg.donors:
        raise ValueError(f"未知口径 mode={mode}，只支持 {sorted(cfg.donors)}")
    donors = cfg.donors[mode]
    moved = sum(cfg.base[w][1] for w in donors)
    rec_base = sum(cfg.base[w][0] for w in cfg.receiver)
    weights = {}
    for w, (total, to_moved) in cfg.base.items():
        if w in cfg.receiver:
            weights[w] = 1.0 + moved / rec_base
        elif w in donors:
            weights[w] = 1.0 - to_moved / total
        else:
            weights[w] = 1.0
    return weights


def weight_vector(cfg, names):
    """与 names 对齐的权重向量；开关关闭返回 None。base 里没有的仓按 1.0。"""
    if not cfg.enabled:
        return None
    w = compute_weights(cfg)
    return np.array([w.get(n, 1.0) for n in names], dtype=float)


def apply(ratio, vec):
    """返回 (新比例, 是否施用)。"""
    if vec is None:
        return ratio, False
    adj = np.clip(ratio * vec, 0, None)
    if adj.sum() > 0:
        return adj / adj.sum(), True
    return ratio, False
