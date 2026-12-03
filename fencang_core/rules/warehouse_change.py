"""
仓合并（撤仓过渡）：命中的品类不再分给撤出仓，其份额并入承接仓，其它仓不动。

与供应商直发的区别：供应商直发是整批 one-hot；这里只挪撤出仓那一份。
施用位置在净需求之前：撤出仓比例已为 0，净需求里它自然是 0；其现有库存不结转给承接仓。
起分量兜底的主仓若是撤出仓，同样改为承接仓（见 qfl_fallback）。

首条规则（2026-09 起）：成人 配件/器材 奉贤 → 嘉定。奉贤整体撤仓时把 dalei 设为 None 即可。
"""
import numpy as np


def match(rules, dalei, is_kids):
    """返回命中的第一条规则；未命中返回 None。"""
    d = str(dalei or "").strip()
    for rule in rules:
        if rule.dalei is not None and d not in rule.dalei:
            continue
        if rule.exclude_kids and is_kids:
            continue
        return rule
    return None


def apply(ratio, names, rule):
    """返回新比例（未命中原样返回）。"""
    if rule is None:
        return ratio
    i_from = names.index(rule.from_wh)
    i_to = names.index(rule.to_wh)
    r = np.array(ratio, dtype=float)
    r[i_to] += r[i_from]
    r[i_from] = 0.0
    return r
