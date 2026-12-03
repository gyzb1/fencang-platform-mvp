"""
地理去偏差：在基础比例上乘每仓「有效去偏差因子」再归一化（逐 SKU 保总量）。

默认关闭（2026-08-03 业务决策）：业务目标是贴合实际销量，geo 是刻意偏离仓销量、转向覆盖表
地区需求，方向相反。另注意：V4 因子表的「有效因子f」是 s=1 全强度，而 V4 回测结论按 s=0.5，
重新开启前须先统一强度口径（见 docs/算法口径.md）。
"""
import numpy as np


def apply(ratio, names, factors, cfg, dalei):
    """返回 (新比例, 是否施用)。factors 为 None（产物里没有因子）时不施用。"""
    if not cfg.enabled or not factors or str(dalei).strip() in cfg.skip_dalei:
        return ratio, False
    fac = np.array([factors.get(n, 1.0) for n in names], dtype=float)
    adj = np.clip(ratio * fac, 0, None)
    if adj.sum() > 0:
        return adj / adj.sum(), True
    return ratio, False
