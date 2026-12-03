"""登录与系统管理接口：/api/v1/auth/*、/api/v1/admin/*。"""
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import auth
from ..db import AuditLog, LoginSession, Role, User


class LoginIn(BaseModel):
    username: str
    password: str


class PasswordIn(BaseModel):
    old_password: str
    new_password: str


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=32)
    role: str
    active: bool = True
    password: str = ""          # 新建必填；编辑时留空表示不改


class RoleIn(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    menus: list[str]
    perms: list[str]
    note: str = ""


def build(get_db, current):
    r = APIRouter(tags=["账号与权限"])
    admin = auth.require(current, menu="admin")

    @r.post("/api/v1/auth/login")
    def login(body: LoginIn, response: Response, db=Depends(get_db)):
        u = db.scalars(select(User).where(User.username == body.username.strip())).first()
        if u is None or not auth.verify_password(body.password, u.pwd_hash):
            raise HTTPException(401, "账号或密码不正确")
        if not u.active:
            raise HTTPException(403, "账号已停用，请联系管理员")
        token = auth.new_session(db, u)
        response.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", max_age=auth.SESSION_HOURS * 3600)
        db.add(AuditLog(user=u.display_name, action="登录", target=u.username))
        db.commit()
        return auth.user_info(db, u)

    @r.post("/api/v1/auth/logout")
    def logout(response: Response, db=Depends(get_db), me=Depends(current)):
        for s in db.scalars(select(LoginSession).where(LoginSession.user_id == me["id"])):
            db.delete(s)
        db.commit()
        response.delete_cookie(auth.COOKIE)
        return {"ok": True}

    @r.get("/api/v1/auth/me")
    def whoami(me=Depends(current)):
        return {k: v for k, v in me.items() if not k.startswith("_")}

    @r.post("/api/v1/auth/password")
    def change_password(body: PasswordIn, db=Depends(get_db), me=Depends(current)):
        u = db.get(User, me["id"])
        if not auth.verify_password(body.old_password, u.pwd_hash):
            raise HTTPException(422, "原密码不正确")
        auth.check_password_rule(body.new_password)
        if body.new_password == body.old_password:
            raise HTTPException(422, "新密码不能与原密码相同")
        u.pwd_hash, u.must_change = auth.hash_password(body.new_password), False
        db.add(AuditLog(user=u.display_name, action="修改密码", target=u.username))
        db.commit()
        return {"ok": True}

    # ------------------------------------------------------------ 管理员
    @r.get("/api/v1/admin/meta")
    def admin_meta(_=Depends(admin)):
        return {"menus": auth.MENUS, "perms": auth.PERMS, "admin_role": auth.ADMIN_ROLE}

    @r.get("/api/v1/admin/users")
    def list_users(db=Depends(get_db), _=Depends(admin)):
        return [{"id": u.id, "username": u.username, "display_name": u.display_name, "role": u.role,
                 "active": u.active, "must_change": u.must_change, "created_at": u.created_at,
                 "last_login": u.last_login} for u in db.scalars(select(User).order_by(User.id))]

    def _check_role(db, role):
        if db.get(Role, role) is None:
            raise HTTPException(422, f"角色「{role}」不存在")

    @r.post("/api/v1/admin/users")
    def create_user(body: UserIn, db=Depends(get_db), me=Depends(admin)):
        _check_role(db, body.role)
        if db.scalars(select(User).where(User.username == body.username)).first():
            raise HTTPException(409, f"账号「{body.username}」已存在")
        auth.check_password_rule(body.password)
        u = User(username=body.username, display_name=body.display_name, role=body.role, active=body.active,
                 pwd_hash=auth.hash_password(body.password), must_change=True)
        db.add(u)
        db.add(AuditLog(user=me["name"], action="新建账号", target=body.username, detail={"role": body.role}))
        db.commit()
        return {"id": u.id}

    @r.put("/api/v1/admin/users/{uid}")
    def update_user(uid: int, body: UserIn, db=Depends(get_db), me=Depends(admin)):
        u = db.get(User, uid)
        if u is None:
            raise HTTPException(404, "账号不存在")
        _check_role(db, body.role)
        if uid == me["id"] and (body.role != auth.ADMIN_ROLE or not body.active):
            raise HTTPException(422, "不能停用自己或取消自己的管理员角色")
        if u.role == auth.ADMIN_ROLE and (body.role != auth.ADMIN_ROLE or not body.active):
            others = db.scalars(select(User).where(User.role == auth.ADMIN_ROLE, User.active, User.id != uid)).all()
            if not others:
                raise HTTPException(422, "至少保留一个启用的管理员账号")
        u.display_name, u.role, u.active = body.display_name, body.role, body.active
        detail = {"role": body.role, "active": body.active}
        if body.password:
            auth.check_password_rule(body.password)
            u.pwd_hash, u.must_change = auth.hash_password(body.password), True
            detail["reset_password"] = True
        if not body.active:
            for s in db.scalars(select(LoginSession).where(LoginSession.user_id == uid)):
                db.delete(s)
        db.add(AuditLog(user=me["name"], action="修改账号", target=u.username, detail=detail))
        db.commit()
        return {"ok": True}

    @r.get("/api/v1/admin/roles")
    def list_roles(db=Depends(get_db), _=Depends(admin)):
        users = db.scalars(select(User)).all()
        return [{"name": x.name, "menus": x.menus, "perms": x.perms, "builtin": x.builtin, "note": x.note,
                 "users": sum(1 for u in users if u.role == x.name)} for x in db.scalars(select(Role))]

    @r.put("/api/v1/admin/roles/{name}")
    def put_role(name: str, body: RoleIn, db=Depends(get_db), me=Depends(admin)):
        bad = [m for m in body.menus if m not in auth.MENUS] + [p for p in body.perms if p not in auth.PERMS]
        if bad:
            raise HTTPException(422, f"未知的菜单或权限：{bad}")
        x = db.get(Role, name)
        if x is not None and x.builtin:
            raise HTTPException(422, f"「{name}」是内置角色，拥有全部权限，不能修改")
        if x is None:
            if body.name != name:
                raise HTTPException(422, "角色名称与地址不一致")
            x = Role(name=name)
            db.add(x)
        x.menus, x.perms, x.note = body.menus, body.perms, body.note
        db.add(AuditLog(user=me["name"], action="修改角色权限", target=name,
                        detail={"menus": body.menus, "perms": body.perms}))
        db.commit()
        return {"ok": True}

    @r.delete("/api/v1/admin/roles/{name}")
    def delete_role(name: str, db=Depends(get_db), me=Depends(admin)):
        x = db.get(Role, name)
        if x is None:
            raise HTTPException(404, "角色不存在")
        if x.builtin:
            raise HTTPException(422, "内置角色不能删除")
        n = len(db.scalars(select(User).where(User.role == name)).all())
        if n:
            raise HTTPException(422, f"还有 {n} 个账号使用该角色，请先改为其他角色")
        db.delete(x)
        db.add(AuditLog(user=me["name"], action="删除角色", target=name))
        db.commit()
        return {"ok": True}

    return r
