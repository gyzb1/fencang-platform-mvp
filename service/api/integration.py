"""
对外服务。

  管理（登录态，菜单 integration，写操作要 integration_manage）  /api/v1/integration/*
  开放接口（AppKey + 签名）                                      /open/v1/allocation-tasks
  MCP 服务（Bearer 令牌）                                        /mcp
"""
import json
import time
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import auth
from ..db import ApiCallLog, ApiClient, ApiRequest, AuditLog, ExternalEndpoint, Setting, Task
from ..integration import inbound, mcp, outbound
from ..integration import security as sec

API_SCOPES = {"submit": "提交计算", "query": "查询任务与结果"}
MAX_BODY = 20 * 1024 * 1024


class ClientIn(BaseModel):
    kind: str = Field(pattern="^(api|mcp)$")
    name: str = Field(min_length=1, max_length=64)
    scopes: list[str] = []
    ip_allowlist: list[str] = []
    note: str = Field("", max_length=200)


class ClientUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    scopes: list[str] = []
    ip_allowlist: list[str] = []
    enabled: bool = True
    note: str = Field("", max_length=200)


class EndpointIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    purpose: str = Field("", max_length=200)
    url: str = Field("", max_length=500)
    method: str = Field("POST", pattern="^(GET|POST|PUT)$")
    auth_type: str = Field("none", pattern="^(none|bearer|header)$")
    auth_header: str = Field("", max_length=64)
    secret_env: str = Field("", max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$|^$")
    timeout_sec: int = Field(15, ge=1, le=120)
    retries: int = Field(3, ge=0, le=10)
    enabled: bool = False
    note: str = Field("", max_length=200)


class McpIn(BaseModel):
    enabled: bool
    tools: list[str]


def client_row(c):
    return {"id": c.id, "kind": c.kind, "name": c.name, "app_key": c.app_key, "scopes": c.scopes,
            "ip_allowlist": c.ip_allowlist, "enabled": c.enabled, "note": c.note, "created_by": c.created_by,
            "created_at": c.created_at, "last_used_at": c.last_used_at, "secret_version": c.secret_version}


def endpoint_row(e):
    return {"key": e.key, "name": e.name, "purpose": e.purpose, "url": e.url, "method": e.method, "auth_type": e.auth_type,
            "auth_header": e.auth_header, "secret_env": e.secret_env, "timeout_sec": e.timeout_sec, "retries": e.retries,
            "enabled": e.enabled, "builtin": e.builtin, "wired": e.wired, "note": e.note,
            "updated_by": e.updated_by, "updated_at": e.updated_at, "secret": outbound.secret_status(e)}


def build(get_db, current, Session, keys):
    r = APIRouter(tags=["对外服务"])
    can_view = auth.require(current, menu="integration")
    can_manage = auth.require(current, menu="integration", perm="integration_manage")

    def audit(db, me, action, target, detail=None):
        db.add(AuditLog(user=me["name"], action=action, target=target, detail=detail or {}))

    def credential(c):
        """新建 / 重置后只显示这一次。"""
        if c.kind == "api":
            return {"app_key": c.app_key, "secret": keys.secret_of(c.app_key, c.secret_version)}
        token = sec.new_token()
        c.token_hash = sec.hash_token(token)
        return {"token": token}

    # ------------------------------------------------------------ 概览
    @r.get("/api/v1/integration/overview")
    def overview(db=Depends(get_db), _=Depends(can_view)):
        since = datetime.now() - timedelta(days=1)
        stats = {}
        for d in ("入站", "出站", "MCP"):
            q = select(func.count()).select_from(ApiCallLog).where(ApiCallLog.direction == d, ApiCallLog.at >= since)
            stats[d] = {"calls": db.scalar(q), "failed": db.scalar(q.where(ApiCallLog.ok.is_(False)))}
        clients = db.scalars(select(ApiClient)).all()
        eps = db.scalars(select(ExternalEndpoint)).all()
        st = mcp.settings_of(db)
        return {"last24h": stats,
                "api_clients": sum(c.kind == "api" and c.enabled for c in clients),
                "mcp_clients": sum(c.kind == "mcp" and c.enabled for c in clients),
                "endpoints": {"total": len(eps), "enabled": sum(e.enabled for e in eps)},
                "mcp": {"enabled": st["enabled"], "tools": len(st["tools"])},
                "pending_push": db.scalar(select(func.count()).select_from(ApiRequest).where(ApiRequest.push_status.in_(["待推送", "推送失败"])))}

    # ------------------------------------------------------------ 调用方（开放接口 / MCP 令牌）
    @r.get("/api/v1/integration/clients")
    def list_clients(kind: str = "", db=Depends(get_db), _=Depends(can_view)):
        q = select(ApiClient).order_by(ApiClient.id)
        if kind:
            q = q.where(ApiClient.kind == kind)
        return {"items": [client_row(c) for c in db.scalars(q).all()], "api_scopes": API_SCOPES,
                "mcp_tools": [{"name": t["name"], "title": t["title"], "write": t["write"]} for t in mcp.TOOLS]}

    def check_scopes(kind, scopes):
        valid = API_SCOPES if kind == "api" else mcp.BY_NAME
        bad = [s for s in scopes if s not in valid]
        if bad:
            raise HTTPException(422, f"未知的权限：{'、'.join(bad)}")
        if kind == "api" and not scopes:
            raise HTTPException(422, "至少勾选一项接口权限")

    @r.post("/api/v1/integration/clients")
    def create_client(body: ClientIn, db=Depends(get_db), me=Depends(can_manage)):
        check_scopes(body.kind, body.scopes)
        c = ApiClient(kind=body.kind, name=body.name.strip(), app_key=sec.new_app_key(), scopes=body.scopes,
                      ip_allowlist=[x.strip() for x in body.ip_allowlist if x.strip()], note=body.note, created_by=me["name"])
        db.add(c)
        db.flush()
        cred = credential(c)
        audit(db, me, "新建接口调用方" if c.kind == "api" else "新建 MCP 令牌", c.name, {"app_key": c.app_key})
        db.commit()
        return {"client": client_row(c), "credential": cred}

    def get_client(db, cid):
        c = db.get(ApiClient, cid)
        if c is None:
            raise HTTPException(404, "调用方不存在")
        return c

    @r.put("/api/v1/integration/clients/{cid}")
    def update_client(cid: int, body: ClientUpdate, db=Depends(get_db), me=Depends(can_manage)):
        c = get_client(db, cid)
        check_scopes(c.kind, body.scopes)
        c.name, c.scopes, c.enabled, c.note = body.name.strip(), body.scopes, body.enabled, body.note
        c.ip_allowlist = [x.strip() for x in body.ip_allowlist if x.strip()]
        audit(db, me, "修改调用方", c.name, {"启用": c.enabled, "权限": c.scopes, "IP 白名单": c.ip_allowlist})
        db.commit()
        return client_row(c)

    @r.post("/api/v1/integration/clients/{cid}/reset")
    def reset_client(cid: int, db=Depends(get_db), me=Depends(can_manage)):
        c = get_client(db, cid)
        if c.kind == "api":
            c.secret_version += 1
        cred = credential(c)
        audit(db, me, "重置调用方密钥", c.name)
        db.commit()
        return {"client": client_row(c), "credential": cred}

    @r.delete("/api/v1/integration/clients/{cid}")
    def delete_client(cid: int, db=Depends(get_db), me=Depends(can_manage)):
        c = get_client(db, cid)
        audit(db, me, "删除调用方", c.name, {"app_key": c.app_key})
        db.delete(c)
        db.commit()
        return {"ok": True}

    # ------------------------------------------------------------ 外部接口
    @r.get("/api/v1/integration/endpoints")
    def list_endpoints(db=Depends(get_db), _=Depends(can_view)):
        return {"items": [endpoint_row(e) for e in db.scalars(select(ExternalEndpoint).order_by(ExternalEndpoint.builtin.desc(), ExternalEndpoint.wired.desc(), ExternalEndpoint.key)).all()]}

    def apply_ep(e, body, me):
        if body.enabled and not body.url:
            raise HTTPException(422, "启用前请先填写地址")
        if body.url and not body.url.startswith(("http://", "https://")):
            raise HTTPException(422, "地址需以 http:// 或 https:// 开头")
        if body.auth_type != "none" and not body.secret_env:
            raise HTTPException(422, "请填写存放密钥的服务器环境变量名")
        if body.auth_type == "header" and not body.auth_header:
            raise HTTPException(422, "请填写携带密钥的请求头名，如 X-Api-Key")
        for k, v in body.model_dump().items():
            if e.builtin and k in ("name", "purpose"):
                continue
            setattr(e, k, v)
        e.updated_by, e.updated_at = me["name"], datetime.now()

    @r.put("/api/v1/integration/endpoints/{key}")
    def put_endpoint(key: str, body: EndpointIn, db=Depends(get_db), me=Depends(can_manage)):
        e = db.get(ExternalEndpoint, key)
        if e is None:
            raise HTTPException(404, "外部接口不存在")
        apply_ep(e, body, me)
        audit(db, me, "修改外部接口", e.name, {"地址": e.url, "启用": e.enabled, "鉴权": e.auth_type})
        db.commit()
        return endpoint_row(e)

    @r.post("/api/v1/integration/endpoints")
    def add_endpoint(body: EndpointIn, db=Depends(get_db), me=Depends(can_manage)):
        n = db.scalar(select(func.count()).select_from(ExternalEndpoint).where(ExternalEndpoint.builtin.is_(False))) or 0
        e = ExternalEndpoint(key=f"custom_{n + 1}_{int(time.time()) % 100000}", name=body.name)
        apply_ep(e, body, me)
        db.add(e)
        audit(db, me, "新增外部接口", e.name, {"地址": e.url})
        db.commit()
        return endpoint_row(e)

    @r.delete("/api/v1/integration/endpoints/{key}")
    def delete_endpoint(key: str, db=Depends(get_db), me=Depends(can_manage)):
        e = db.get(ExternalEndpoint, key)
        if e is None:
            raise HTTPException(404, "外部接口不存在")
        if e.builtin:
            raise HTTPException(409, "内置接口不能删除，可以停用")
        audit(db, me, "删除外部接口", e.name)
        db.delete(e)
        db.commit()
        return {"ok": True}

    @r.post("/api/v1/integration/endpoints/{key}/test")
    def test_endpoint(key: str, db=Depends(get_db), me=Depends(can_manage)):
        e = db.get(ExternalEndpoint, key)
        if e is None:
            raise HTTPException(404, "外部接口不存在")
        payload = {"test": True, "from": "智能分仓平台", "at": datetime.now().isoformat(timespec="seconds")} if e.method != "GET" else None
        ok, status, msg = outbound.call(db, e, payload, ref="连通测试")
        return {"ok": ok, "status": status, "message": msg}

    # ------------------------------------------------------------ MCP 设置
    @r.get("/api/v1/integration/mcp")
    def get_mcp(db=Depends(get_db), _=Depends(can_view)):
        st = mcp.settings_of(db)
        return {"enabled": st["enabled"], "tools": st["tools"], "protocols": mcp.PROTOCOLS,
                "catalog": [{k: t[k] for k in ("name", "title", "description", "write")} for t in mcp.TOOLS]}

    @r.put("/api/v1/integration/mcp")
    def put_mcp(body: McpIn, db=Depends(get_db), me=Depends(can_manage)):
        bad = [x for x in body.tools if x not in mcp.BY_NAME]
        if bad:
            raise HTTPException(422, f"未知的工具：{'、'.join(bad)}")
        s = db.get(Setting, "mcp") or Setting(key="mcp")
        s.value = {"enabled": body.enabled, "tools": body.tools}
        db.merge(s)
        audit(db, me, "修改 MCP 服务", "MCP", {"启用": body.enabled, "工具": body.tools})
        db.commit()
        return get_mcp(db)

    # ------------------------------------------------------------ 接口提交记录与推送
    @r.get("/api/v1/integration/requests")
    def list_requests(db=Depends(get_db), _=Depends(can_view)):
        reqs = db.scalars(select(ApiRequest).order_by(ApiRequest.id.desc()).limit(100)).all()
        clients = {c.id: c.name for c in db.scalars(select(ApiClient)).all()}
        tasks = {t.id: t for t in db.scalars(select(Task).where(Task.id.in_([x.task_id for x in reqs]))).all()} if reqs else {}
        return {"items": [{"id": x.id, "client": clients.get(x.client_id, "（已删除）"), "request_id": x.request_id,
                           "task_id": x.task_id, "task_no": tasks[x.task_id].task_no if x.task_id in tasks else None,
                           "task_status": tasks[x.task_id].status if x.task_id in tasks else None,
                           "push_status": x.push_status or "—", "push_attempts": x.push_attempts, "push_error": x.push_error,
                           "pushed_at": x.pushed_at, "created_at": x.created_at} for x in reqs]}

    @r.post("/api/v1/integration/requests/{qid}/repush")
    def repush(qid: int, db=Depends(get_db), me=Depends(can_manage)):
        x = db.get(ApiRequest, qid)
        if x is None:
            raise HTTPException(404, "记录不存在")
        t = db.get(Task, x.task_id)
        if t is None or t.status == "计算中":
            raise HTTPException(409, "任务还没算完")
        audit(db, me, "重新推送结果", t.task_no)
        db.commit()
        outbound.push_result(Session, x.task_id)
        return {"ok": True}

    # ------------------------------------------------------------ 调用日志
    @r.get("/api/v1/integration/logs")
    def logs(direction: str = "", ok: str = "", q: str = "", page: int = 1, size: int = 50,
             db=Depends(get_db), _=Depends(can_view)):
        stmt = select(ApiCallLog).order_by(ApiCallLog.id.desc())
        if direction:
            stmt = stmt.where(ApiCallLog.direction == direction)
        if ok in ("0", "1"):
            stmt = stmt.where(ApiCallLog.ok.is_(ok == "1"))
        if q.strip():
            k = f"%{q.strip()}%"
            stmt = stmt.where(ApiCallLog.party.like(k) | ApiCallLog.action.like(k) | ApiCallLog.ref.like(k))
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(stmt.offset((max(page, 1) - 1) * size).limit(min(size, 200))).all()
        return {"total": total, "items": [{"id": x.id, "at": x.at, "direction": x.direction, "party": x.party, "action": x.action,
                                           "status": x.status, "ok": x.ok, "ms": x.ms, "ip": x.ip, "ref": x.ref, "error": x.error}
                                          for x in rows]}

    # ============================================================ 开放接口
    def log_call(db, direction, party, action, status, ok, t0, ip, ref="", error=""):
        db.add(ApiCallLog(direction=direction, party=party, action=action[:120], status=status, ok=ok,
                          ms=int((time.time() - t0) * 1000), ip=ip, ref=ref[:64], error=error[:500]))
        db.commit()

    def fail(db, status, msg, t0, request, party="", errors=None):
        log_call(db, "入站", party or "（未识别）", f"{request.method} {request.url.path}", status, False, t0,
                 request.client.host if request.client else "", error=msg)
        return JSONResponse(status_code=status, content={"error": msg, **({"errors": errors} if errors else {})})

    async def open_auth(request, db, scope):
        """→ (调用方, 请求体, 错误响应)。"""
        t0 = time.time()
        body = await request.body()
        if len(body) > MAX_BODY:
            return None, body, fail(db, 413, "请求体超过 20MB，请拆分提交", t0, request)
        ak = request.headers.get("X-App-Key", "")
        c = db.scalar(select(ApiClient).where(ApiClient.app_key == ak, ApiClient.kind == "api")) if ak else None
        if c is None:
            return None, body, fail(db, 401, "X-App-Key 无效", t0, request)
        if not c.enabled:
            return None, body, fail(db, 403, "该调用方已停用，请联系平台管理员", t0, request, c.name)
        ip = request.client.host if request.client else ""
        if not sec.ip_allowed(ip, c.ip_allowlist):
            return None, body, fail(db, 403, f"来源 IP {ip} 不在白名单内", t0, request, c.name)
        err = sec.check_signature(keys.secret_of(c.app_key, c.secret_version), request.method, request.url.path,
                                  request.headers.get("X-Timestamp"), body, request.headers.get("X-Signature"))
        if err:
            return None, body, fail(db, 401, err, t0, request, c.name)
        if scope not in c.scopes:
            return None, body, fail(db, 403, f"该调用方没有「{API_SCOPES[scope]}」权限", t0, request, c.name)
        c.last_used_at = datetime.now()
        db.commit()            # 先提交：后面建任务用的是另一个会话，SQLite 不允许两个会话同时写
        return c, body, None

    @r.post("/open/v1/allocation-tasks", tags=["开放接口"], status_code=202)
    async def open_submit(request: Request, db=Depends(get_db)):
        t0 = time.time()
        c, raw, bad = await open_auth(request, db, "submit")
        if bad:
            return bad
        try:
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return fail(db, 400, "请求体不是 JSON 对象", t0, request, c.name)
        try:
            t, created = inbound.submit(db, Session, c, body)
        except inbound.InputError as e:
            return fail(db, 400, str(e), t0, request, c.name, e.errors)
        log_call(db, "入站", c.name, f"{request.method} {request.url.path}", 202 if created else 200, True, t0,
                 request.client.host if request.client else "", ref=t.task_no)
        return JSONResponse(status_code=202 if created else 200,
                            content={"task_id": t.task_no, "status": "已接收" if created else t.status,
                                     "request_id": body.get("request_id"), "duplicate": not created})

    @r.get("/open/v1/allocation-tasks/{task_no}", tags=["开放接口"])
    async def open_get(task_no: str, request: Request, with_result: bool = False, db=Depends(get_db)):
        t0 = time.time()
        c, _, bad = await open_auth(request, db, "query")
        if bad:
            return bad
        t = db.scalar(select(Task).where(Task.task_no == task_no))
        own = t is not None and db.scalar(select(ApiRequest).where(ApiRequest.task_id == t.id, ApiRequest.client_id == c.id))
        if not own:
            return fail(db, 404, "任务不存在，或不是该调用方提交的", t0, request, c.name)
        out = inbound.task_view(db, t, with_result=with_result)
        log_call(db, "入站", c.name, f"{request.method} {request.url.path}", 200, True, t0,
                 request.client.host if request.client else "", ref=task_no)
        return out

    # ============================================================ MCP
    @r.post("/mcp", tags=["MCP"])
    async def mcp_post(request: Request, db=Depends(get_db)):
        t0 = time.time()
        ip = request.client.host if request.client else ""
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        c = db.scalar(select(ApiClient).where(ApiClient.kind == "mcp", ApiClient.token_hash == sec.hash_token(token))) if token else None

        def deny(status, msg, party="（未识别）"):
            log_call(db, "MCP", party, "（鉴权）", status, False, t0, ip, error=msg)
            return JSONResponse(status_code=status, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": msg}},
                                headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)
        if c is None:
            return deny(401, "令牌无效")
        if not mcp.settings_of(db)["enabled"]:
            return deny(503, "MCP 服务未开启", c.name)
        if not c.enabled:
            return deny(403, "该令牌已停用", c.name)
        if not sec.ip_allowed(ip, c.ip_allowlist):
            return deny(403, f"来源 IP {ip} 不在白名单内", c.name)
        try:
            msg = json.loads(await request.body())
        except ValueError:
            return JSONResponse(status_code=400, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "不是合法的 JSON"}})
        c.last_used_at = datetime.now()
        db.commit()
        ctx = {"db": db, "client": c, "Session": Session}
        batch = msg if isinstance(msg, list) else [msg]
        out = []
        for m in batch:
            if not isinstance(m, dict):
                out.append(mcp._err(None, -32600, "无效请求"))
                continue
            resp, action, ok, err = mcp.handle(ctx, m)
            if action not in ("notifications/initialized", "（响应消息）"):
                log_call(db, "MCP", c.name, action, 200, ok, t0, ip, error=err)
            if resp is not None:
                out.append(resp)
        db.commit()
        if not out:
            return Response(status_code=202)
        return JSONResponse(out if isinstance(msg, list) else out[0])

    @r.get("/mcp", tags=["MCP"])
    def mcp_get():
        return Response(status_code=405, headers={"Allow": "POST"})

    return r
