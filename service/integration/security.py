"""
对外服务的鉴权。

开放接口（kind=api）：AppKey + HMAC-SHA256 签名 + 时间戳防重放 + 可选 IP 白名单。
  请求头  X-App-Key: <AppKey>
          X-Timestamp: <Unix 秒>                与服务器时间相差不超过 5 分钟
          X-Signature: hex(HMAC_SHA256(密钥, "<方法>\\n<路径>\\n<时间戳>\\n<sha256(请求体) 的 hex>"))
  密钥不入库：密钥 = HMAC(主密钥, "<AppKey>:<版本>")，新建 / 重置时只显示一次；重置 = 版本 +1，旧密钥立即失效。

MCP（kind=mcp）：Authorization: Bearer <令牌>，库里只存令牌的 sha256。

主密钥：环境变量 FENCANG_SECRET_KEY；没设时在库旁生成 secret.key（仅本机可读）。主密钥一换，所有开放接口密钥都失效。
"""
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

MAX_SKEW = 300


class Keys:
    def __init__(self, key_dir):
        env = os.environ.get("FENCANG_SECRET_KEY")
        if env:
            self.master = env.encode()
            return
        p = Path(key_dir) / "secret.key"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(secrets.token_hex(32), encoding="utf-8")
            os.chmod(p, 0o600)
        self.master = p.read_text(encoding="utf-8").strip().encode()

    def secret_of(self, app_key, version):
        return hmac.new(self.master, f"{app_key}:{version}".encode(), hashlib.sha256).hexdigest()


def new_app_key():
    return "fc_" + secrets.token_hex(8)


def new_token():
    return "fcm_" + secrets.token_urlsafe(32)


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def string_to_sign(method, path, ts, body):
    return f"{method.upper()}\n{path}\n{ts}\n{hashlib.sha256(body or b'').hexdigest()}"


def sign(secret, method, path, ts, body):
    return hmac.new(secret.encode(), string_to_sign(method, path, ts, body).encode(), hashlib.sha256).hexdigest()


def check_signature(secret, method, path, ts, body, signature, now=None):
    """→ 错误说明；通过返回 None。"""
    try:
        ts_i = int(ts)
    except (TypeError, ValueError):
        return "X-Timestamp 缺失或不是 Unix 秒"
    if abs((now or time.time()) - ts_i) > MAX_SKEW:
        return "X-Timestamp 与服务器时间相差超过 5 分钟，请校准时钟"
    if not signature or not hmac.compare_digest(sign(secret, method, path, ts, body), signature.lower()):
        return "签名不正确：请按接口文档拼接待签名串并用当前密钥计算"
    return None


def ip_allowed(ip, allowlist):
    """白名单支持单个地址和「前缀*」，如 10.1.2.*；空白名单不限制。"""
    if not allowlist:
        return True
    for a in allowlist:
        a = a.strip()
        if a == ip or (a.endswith("*") and ip.startswith(a[:-1])):
            return True
    return False
