"""
黄金基线的公共定义：固定日期、请求变体、文件指纹、结果规范化。
冻结时由 V4 的 freeze_baseline.py 使用（V4 已移出，冻结脚本不再保留）；run_core.py 重跑时沿用同一套定义。
"""
import hashlib
import math
from datetime import date, datetime

FIXED_TODAY = datetime(2026, 10, 12)

VARIANTS = {
    "plain": {"force": False, "inventory": False},
    "force": {"force": True, "inventory": False},
    "inv": {"force": False, "inventory": True},
    "force_inv": {"force": True, "inventory": True},
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def canon(v):
    """转成可稳定序列化的纯 Python 结构：numpy → 原生，日期 → ISO，NaN → None。"""
    if isinstance(v, dict):
        return {str(k): canon(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        seq = sorted(v, key=str) if isinstance(v, set) else v
        return [canon(x) for x in seq]
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if hasattr(v, "isoformat") and hasattr(v, "to_pydatetime"):      # pandas Timestamp
        return v.isoformat()
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):      # numpy 标量
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)
