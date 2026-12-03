"""仓内尺码拆分：按 SKU 级/品类级尺码分布拆到「选中尺码」（只在选中码里归一化）。"""
import numpy as np

from .rounding import largest_remainder


def split_sizes(size_dist, sku, wh_code, qty, dalei, zhonglei, xiaolei, sizes_sel):
    ratios = size_dist.get(sku, wh_code, dalei, zhonglei, xiaolei)
    if sizes_sel:
        ratios = {s: r for s, r in ratios.items() if s in sizes_sel}
        if not ratios:      # 选中的码都没分布 → 选中码等分
            ratios = {s: 1.0 for s in sizes_sel}
    if not ratios:
        return {}
    keys = list(ratios.keys())
    arr = np.array([ratios[k] for k in keys], dtype=float)
    arr = arr / arr.sum()
    ints = largest_remainder(arr, qty)
    return {keys[i]: int(ints[i]) for i in range(len(keys)) if ints[i] > 0}
