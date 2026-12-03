"""
供应商直发（"不分仓"）：命中的批次整批入目标仓，跳过模型比例/geo/地区权重/起分量兜底。
仓内尺码拆分照常，「款×交期×尺码」逐格总量守恒不受影响。

匹配口径：规范化后做包含匹配。上传表的供应商字段存在「X」与「X鞋厂」两种写法，
配「广西李宁」即可同时命中「广西李宁鞋厂」。

是否启用由每次计算的请求决定（enabled_keys），不勾选的规则等价于不存在。
"""
import re

import numpy as np

# 去掉空白(含全角空格)、括号与常见分隔符，避免写法差异导致漏匹配
_STRIP = re.compile(r"[\s　()（）\[\]【】,，、/／\-—_]+")


def normalize(name):
    if name is None:
        return ""
    return _STRIP.sub("", str(name)).strip()


def match(rules, factory, enabled_keys=None):
    """供应商名 → 命中的规则；enabled_keys=None 表示全部规则生效。"""
    n = normalize(factory)
    if not n:
        return None
    for rule in rules:
        if enabled_keys is not None and rule.key not in enabled_keys:
            continue
        for sup in rule.suppliers:
            s = normalize(sup)
            if s and s in n:
                return rule
    return None


def resolve_target(force_wh, names, merge_rule):
    """校验目标仓；目标仓若是被合并撤出的仓，改为承接仓。"""
    fw = str(force_wh).strip()
    if fw not in names:
        raise ValueError(f"force_wh={fw!r} 不是模型仓之一：{list(names)}")
    if merge_rule and fw == merge_rule.from_wh:
        fw = merge_rule.to_wh
    return fw


def one_hot(names, target):
    return np.array([1.0 if n == target else 0.0 for n in names], dtype=float)
