"""
库存净需求（可选能力）：需求(比例×总量) − 到货时预计剩余库存(当前库存 − 出库速率×间隔月)，只补缺口。

库存快照是运行时数据（上线后由海鼎/数据中心定期同步），不属于模型产物。
"""
from dataclasses import dataclass, field

import numpy as np

from .ratio import runrate


@dataclass
class InventorySnapshot:
    stock: dict = field(default_factory=dict)       # (sku, model_code) -> 件数
    by_dalei: dict = field(default_factory=dict)    # 大类 -> {仓短名: 件数}（页面展示/编辑用）
    snapshot_date: "str | None" = None


def net_need(art, inv, sku, ratio, quantity, delivery_ym, dalei, inv_override=None, names=None, codes=None):
    """返回 (用于取整的比例, {仓: 到货时剩余}, {仓: 净需求件数})。

    inv_override: {"仓短名|大类": 倍数}，页面改了某仓某大类库存时按倍数缩放快照。
    净需求全为 0 时沿用原比例。
    names / codes：与 ratio 对齐的仓（含模型没有的新仓）；缺省为模型仓。新仓没有出库速率，按 0 计。
    """
    names = names or art.model_names
    codes = codes or art.model_codes
    months = max(0, int(delivery_ym) - art.latest_ym)
    rr = runrate(art, sku)
    net = np.zeros(len(codes))
    leftover = {}
    for i, wcode in enumerate(codes):
        cur = inv.stock.get((sku, wcode), 0.0)
        if inv_override:
            f = inv_override.get(f"{names[i]}|{dalei}")
            if f is not None:
                cur *= float(f)
        left = max(cur - rr.get(wcode, 0.0) * months, 0.0)
        leftover[names[i]] = round(left, 1)
        net[i] = max(ratio[i] * quantity - left, 0.0)
    ratio_used = net / net.sum() if net.sum() > 0 else ratio
    net_info = {names[i]: int(round(net[i])) for i in range(len(names))}
    return ratio_used, leftover, net_info
