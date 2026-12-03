"""
训练 / 验证 / 测试的时间窗口（按月）。离线各步与平台都从这里读，保证口径一致。

offline.json 的 windows（月份写成 "YYYY-MM"，区间写成 "YYYY-MM:YYYY-MM"）：
  train_feature_months   特征期：固定 12 个月（线上推理取最近 12 个月做特征，两边必须一致）
  train_target_months    目标期：学习这段时间的各仓销量占比
  validation             {"mode": "random", "share": 0.2}  按 SKU 随机留出；
                         {"mode": "time", "months": "..."}  时间外验证：用验证期之前 12 个月做特征，预测验证期
  backtest_months        测试期（月度回测）
  sku_size_months        SKU 级尺码分布取这段时间的销量（缺省 = 目标期）
  category_size_until    品类级尺码分布取到这个月为止（缺省 = 目标期最后一个月）
  current_system_cutoff  「现有系统」代理只用这天及以前的库存（缺省 = 测试期开始前一天，防泄漏）

旧格式（V4 沿用的整年口径：train_feature_year / train_target_year / sku_size_year / category_size_max_year）
仍可读，按整年换算，结果与之前一致。
"""
import calendar

FEATURE_MONTHS = 12


def ym(s):
    """'2026-03' → 年*12+月。"""
    y, m = str(s).strip().split("-")[:2]
    return int(y) * 12 + int(m)


def label(v):
    """年*12+月 → '2026-03'。"""
    y, m = divmod(int(v) - 1, 12)
    return f"{y}-{m + 1:02d}"


def span(spec):
    """'2026-01:2026-08' 或 '2026-03' → (起, 止)，均为 年*12+月。"""
    a, _, b = str(spec).partition(":")
    return ym(a), ym(b or a)


def spec(a, b):
    return f"{label(a)}:{label(b)}"


def months(a, b):
    return list(range(a, b + 1))


def month_end(v):
    y, m = divmod(int(v) - 1, 12)
    return f"{y}-{m + 1:02d}-{calendar.monthrange(y, m + 1)[1]:02d}"


def normalize(w):
    """windows（新旧两种格式）→ 统一结构，全部为 年*12+月 的区间。"""
    if "train_feature_months" in w:
        feature, target = span(w["train_feature_months"]), span(w["train_target_months"])
    else:
        fy, ty = int(w["train_feature_year"]), int(w["train_target_year"])
        feature, target = (fy * 12 + 1, fy * 12 + 12), (ty * 12 + 1, ty * 12 + 12)
    test = span(w["backtest_months"])
    if "sku_size_months" in w:
        size_sku = span(w["sku_size_months"])
    elif "sku_size_year" in w:
        y = int(w["sku_size_year"])
        size_sku = (y * 12 + 1, y * 12 + 12)
    else:
        size_sku = target
    if "category_size_until" in w:
        size_until = ym(w["category_size_until"])
    elif "category_size_max_year" in w:
        size_until = int(w["category_size_max_year"]) * 12 + 12
    else:
        size_until = target[1]
    val = dict(w.get("validation") or {"mode": "random", "share": 0.2})
    if val.get("mode") == "time":
        val["span"] = span(val["months"])
    return {"feature": feature, "target": target, "validation": val, "test": test,
            "size_sku": size_sku, "size_until": size_until,
            "current_system_cutoff": w.get("current_system_cutoff") or month_end(test[0] - 1)}


def text(a, b):
    return f"{label(a)} ~ {label(b)}" if a != b else label(a)
