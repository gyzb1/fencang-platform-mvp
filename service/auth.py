"""
登录与权限：账号密码登录（会话放在 HttpOnly Cookie），按角色控制菜单与操作。

  菜单（MENUS）决定能看哪些页面和对应的读接口；
  操作（PERMS）决定能做哪些写操作。
内置「管理员」角色拥有全部菜单和操作，不可删除、不可降权。

首次启动没有任何账号时，创建管理员账号 moguolong：
  · 使用环境变量 FENCANG_ADMIN_PASSWORD，或生成随机密码并保存到库旁的 initial_admin.txt；
  · 首次登录须修改密码。
"""
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta
from tempfile import NamedTemporaryFile

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from .db import LoginSession, Role, User

MENUS = {
    "dashboard": "大盘",
    "tasks": "计算记录",
    "model": "模型",
    "config": "配置",
    "history": "发布记录",
    "integration": "对外服务",
    "admin": "系统管理",
}
PERMS = {
    "task_upload": "上传订单计算",
    "task_compare": "查看与现有系统的差异",
    "config_edit": "修改并发布配置",
    "emergency": "应急暂停 / 恢复",
    "model_train": "训练与验证模型",
    "model_publish": "发布 / 回退模型",
    "integration_manage": "管理接口与 MCP",
}
ADMIN_ROLE = "管理员"
DEFAULT_ROLES = [
    {"name": ADMIN_ROLE, "menus": list(MENUS), "perms": list(PERMS), "builtin": True, "note": "全部菜单与操作"},
    {"name": "业务配置", "menus": ["dashboard", "tasks", "model", "config", "history"],
     "perms": ["task_upload", "task_compare", "config_edit", "emergency", "model_train"], "note": "日常配置与计算"},
    {"name": "只读", "menus": ["dashboard", "tasks", "model", "history"], "perms": [], "note": "只能查看"},
]
COOKIE = "fc_session"
SESSION_HOURS = 12
ITER = 200_000


def hash_password(pwd):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt.encode(), ITER).hex()
    return f"pbkdf2_sha256${ITER}${salt}${h}"


def verify_password(pwd, stored):
    try:
        _, it, salt, h = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt.encode(), int(it)).hex()
        return hmac.compare_digest(calc, h)
    except (ValueError, AttributeError):
        return False


def check_password_rule(pwd):
    if len(pwd) < 8 or not any(c.isdigit() for c in pwd) or not any(c.isalpha() for c in pwd):
        raise HTTPException(422, "密码至少 8 位，且同时包含字母和数字")


ADMIN_USERNAME = "moguolong"          # 首次启动自动创建的管理员账号


def bootstrap(db, workspace):
    """建内置角色和初始管理员。生成随机密码时返回密码文件路径。"""
    for r in DEFAULT_ROLES:
        if db.get(Role, r["name"]) is None:
            db.add(Role(**r))
    db.commit()
    if db.scalars(select(User).limit(1)).first() is not None:
        return None
    env_pwd = os.environ.get("FENCANG_ADMIN_PASSWORD")
    password = env_pwd or secrets.token_urlsafe(24)
    path = None
    if not env_pwd:
        workspace.mkdir(parents=True, exist_ok=True)
        path = workspace / "initial_admin.txt"
        with NamedTemporaryFile(mode="w", dir=workspace, prefix="initial_admin.txt.", delete=False) as file:
            file.write(password + "\n")
        os.replace(file.name, path)
    db.add(User(username=ADMIN_USERNAME, display_name="管理员", pwd_hash=hash_password(password),
                role=ADMIN_ROLE, must_change=True))
    db.commit()
    return path


def new_session(db, user):
    token = secrets.token_urlsafe(32)
    db.add(LoginSession(token=token, user_id=user.id, expires_at=datetime.now() + timedelta(hours=SESSION_HOURS)))
    user.last_login = datetime.now()
    db.commit()
    return token


def end_session(db, token):
    s = db.get(LoginSession, token)
    if s:
        db.delete(s)
        db.commit()


def user_info(db, user):
    role = db.get(Role, user.role)
    menus = list(MENUS) if user.role == ADMIN_ROLE else (role.menus if role else [])
    perms = list(PERMS) if user.role == ADMIN_ROLE else (role.perms if role else [])
    return {"id": user.id, "username": user.username, "name": user.display_name, "role": user.role,
            "menus": [m for m in MENUS if m in menus], "perms": [p for p in PERMS if p in perms],
            "must_change": user.must_change}


def make_current_user(get_db):
    """生成依赖：取当前登录用户（未登录 401），并续期会话。"""
    def current(request: Request, db=Depends(get_db)):
        token = request.cookies.get(COOKIE)
        s = db.get(LoginSession, token) if token else None
        if s is None or s.expires_at < datetime.now():
            raise HTTPException(401, "请先登录")
        user = db.get(User, s.user_id)
        if user is None or not user.active:
            raise HTTPException(401, "账号已停用，请联系管理员")
        s.expires_at = datetime.now() + timedelta(hours=SESSION_HOURS)
        db.commit()
        info = user_info(db, user)
        info["_user"] = user
        return info
    return current


def require(current, menu=None, perm=None, allow_must_change=False):
    """生成依赖：要求有某菜单 / 某操作权限。"""
    def dep(me=Depends(current)):
        if me["must_change"] and not allow_must_change:
            raise HTTPException(403, "请先修改初始密码")
        if menu and menu not in me["menus"]:
            raise HTTPException(403, f"没有「{MENUS[menu]}」菜单权限，请联系管理员开通")
        if perm and perm not in me["perms"]:
            raise HTTPException(403, f"没有「{PERMS[perm]}」权限，请联系管理员开通")
        return me
    return dep
