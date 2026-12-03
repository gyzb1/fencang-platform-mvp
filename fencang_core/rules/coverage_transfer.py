"""
覆盖变更（区域承接）：业务指定「区域 R 从某日起由仓 W 承接」，W 接手原发货仓在 R 上的那部分份额。

迁仓（奉贤 → 吴江）、新开仓（华容）、区域改判（临沂 天津 → 上海组）都用这一种规则：
  moved = 原发货仓比例 × share         share = 原发货仓发往 R 的件数 ÷ 原发货仓总发货（基期）
  承接仓 += moved（多个承接仓按它们当前比例分摊，当前比例都为 0 则均分）
  原发货仓 −= moved

share 在配置发布时用基期发货数据算好（share_of），计算时只做比例搬移，保证可复算。
同一原发货仓的多条变更都按施用前的比例计算，不会连乘；生效日按批次交货日判断。
仓已停止分货时，原发货仓 / 承接仓按继任仓解析（与 lifecycle.succession 一致）。

现行的 region_weight（组级权重再归一化）保留作兼容，新的区域变更一律用本规则。
"""
import numpy as np


def active(cfg, on):
    """在日期 on 已生效的变更；on=None 表示全部（回测按当前配置评估时用）。"""
    return [t for t in cfg.transfers if on is None or t.effective <= on]


def apply(ratio, names, cfg, on):
    """返回 (新比例, [(变更 key, 原发货仓, [承接仓], 搬移份额)])。"""
    todo = active(cfg, on)
    if not todo:
        return ratio, []
    r0 = np.array(ratio, dtype=float)
    r = r0.copy()
    moves = []
    for t in todo:
        src = cfg.resolve(t.from_wh, on)
        dst = []
        for w in t.to_whs:
            x = cfg.resolve(w, on)
            if x is not None and x != src and x not in dst:
                dst.append(x)
        if src is None or not dst:
            moves.append((t.key, src, dst, 0.0))
            continue
        i = names.index(src)
        amount = r0[i] * float(t.share)
        idx = [names.index(d) for d in dst]
        w = r0[idx]
        w = w / w.sum() if w.sum() > 0 else np.full(len(idx), 1.0 / len(idx))
        for j, x in zip(idx, w):
            r[j] += amount * x
        r[i] -= amount
        moves.append((t.key, src, dst, float(amount)))
    if (r < -1e-12).any():
        raise ValueError("覆盖变更转出的份额超过原发货仓的份额：同一仓各条变更的 share 之和不能超过 1")
    r = np.clip(r, 0, None)
    return r / r.sum(), moves


def matches(region, province, city):
    """region = (省, 市)；市为 None 表示整省。"""
    p, c = region
    return p == province and (c is None or c == city)


def share_of(shipments, wh, regions):
    """基期发货 → share。shipments: {(仓, 省, 市): 件数}，市可为 None（只有省级数据时）。

    regions 里写到市的区域，要求 shipments 有市级数据；只有省级数据时整省计入并在返回值里标出。
    返回 (share, 说明)。
    """
    total = sum(q for (w, _, _), q in shipments.items() if w == wh)
    if total <= 0:
        return 0.0, f"{wh} 基期没有发货记录"
    moved = 0.0
    approx = False
    for (w, p, c), q in shipments.items():
        if w != wh:
            continue
        for reg in regions:
            if c is None and reg[1] is not None and reg[0] == p:
                approx = True          # 只有省级数据却要求到市：无法精确拆分
            if matches(reg, p, c):
                moved += q
                break
    note = "缺市级数据，按省级不计入" if approx else ""
    return moved / total, note
