"""
对外提供的 MCP 服务（Streamable HTTP，JSON-RPC 2.0，单次请求直接返回 JSON，不开 SSE）。

  地址   POST /mcp        Authorization: Bearer <令牌>
  方法   initialize / notifications/initialized / ping / tools/list / tools/call

可用工具 = 平台上开启的工具 ∩ 该令牌允许的工具（令牌不限定时 = 全部开启的工具）。
写操作工具（submit_allocation）默认关闭，需管理员在页面上开启。
"""
import json
from datetime import date

from sqlalchemy import func, select

from ..config_center import store as config_store
from ..db import ModelRun, Setting, Task
from ..models import plan as model_plan
from ..models import runner
from . import inbound

PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"]
SERVER = {"name": "fencang-platform", "title": "智能分仓平台", "version": "0.3"}


def _task_brief(t):
    s = t.stats or {}
    return {"task_id": t.task_no, "status": t.status, "source": t.source, "created_at": t.created_at.isoformat(timespec="seconds"),
            "orders": t.order_nos, "units": s.get("units"), "skus": s.get("skus"),
            "delivery": [s.get("delivery_from"), s.get("delivery_to")]}


def t_list_tasks(ctx, a):
    n = max(1, min(int(a.get("limit") or 10), 50))
    q = select(Task).order_by(Task.created_at.desc())
    if a.get("status"):
        q = q.where(Task.status == a["status"])
    if a.get("order_no"):
        rows = [t for t in ctx["db"].scalars(q).all() if a["order_no"] in (t.order_nos or [])][:n]
    else:
        rows = ctx["db"].scalars(q.limit(n)).all()
    return {"tasks": [_task_brief(t) for t in rows]}


def t_get_task(ctx, a):
    t = ctx["db"].scalar(select(Task).where(Task.task_no == str(a.get("task_id") or "")))
    if t is None:
        raise ValueError(f"没有任务 {a.get('task_id')}")
    s = t.stats or {}
    out = {**_task_brief(t), "error": t.error or None, "config_version": t.config_version, "model_version": t.model_version,
           "by_warehouse": s.get("warehouses"), "by_category": s.get("dalei"), "warnings": s.get("warnings"),
           "checks_ok": s.get("checks_ok")}
    if a.get("include_batches") and t.result:
        out["batches"] = (t.result.get("sku_summary") or [])[:500]
    return out


def t_platform_summary(ctx, a):
    db = ctx["db"]
    done = db.scalars(select(Task).where(Task.status == "已完成")).all()
    wh = {}
    for t in done:
        for k, v in ((t.stats or {}).get("warehouses") or {}).items():
            wh[k] = wh.get(k, 0) + v
    v = config_store.latest(db)
    return {"tasks": db.scalar(select(func.count()).select_from(Task)), "done": len(done),
            "failed": db.scalar(select(func.count()).select_from(Task).where(Task.status == "失败")),
            "units": sum((t.stats or {}).get("units", 0) for t in done), "by_warehouse": wh,
            "config_version": v.id, "active_model": runner.active_source(db)["version"],
            "paused_warehouses": [p["wh"] for p in v.snapshot["paused"]]}


def t_warehouse_status(ctx, a):
    snap = config_store.latest(ctx["db"]).snapshot
    on = date.fromisoformat(a["date"]) if a.get("date") else date.today()
    paused = {p["wh"] for p in snap["paused"]}
    return {"date": on.isoformat(),
            "warehouses": [{"name": w["name"], "status": model_plan.status_today(snap, w["name"], on),
                            "paused": w["name"] in paused, "successor": w.get("successor")} for w in snap["warehouses"]],
            "upcoming": sorted([{"date": s["effective"], "change": f'{s["wh"]} 进入「{s["status"]}」'}
                                for s in snap["status_changes"] if s["effective"] > on.isoformat()]
                               + [{"date": c["effective"], "change": f'覆盖变更「{c["label"]}」生效'}
                                  for c in snap["coverage_changes"] if c["effective"] > on.isoformat() and not c.get("absorbed")],
                               key=lambda x: x["date"])}


def t_model_info(ctx, a):
    db = ctx["db"]
    runs = db.scalars(select(ModelRun).where(ModelRun.status == "已完成").order_by(ModelRun.id.desc()).limit(5)).all()
    return {"active_model": runner.active_source(db)["version"],
            "recent_runs": [{"run": r.run_no, "active": r.active, "backtest_fill_rate": (r.report or {}).get("backtest", {}).get("overall")}
                            for r in runs]}


def t_submit_allocation(ctx, a):
    t, created = inbound.submit(ctx["db"], ctx["Session"], ctx["client"], a)
    return {"task_id": t.task_no, "created": created, "status": t.status,
            "hint": "计算是异步的，稍后用 get_task 查询结果"}


TOOLS = [
    {"name": "list_tasks", "title": "查询计算记录", "write": False, "fn": t_list_tasks,
     "description": "按时间倒序列出分仓计算记录，可按状态或订单号筛选。",
     "inputSchema": {"type": "object", "properties": {
         "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "条数，默认 10"},
         "status": {"type": "string", "enum": ["已完成", "计算中", "失败"]},
         "order_no": {"type": "string", "description": "订单编号，如 F260086"}}}},
    {"name": "get_task", "title": "查看计算结果", "write": False, "fn": t_get_task,
     "description": "查看一次计算的状态、各仓件数、大类件数、守恒自检；可选带逐批明细（最多 500 批）。",
     "inputSchema": {"type": "object", "required": ["task_id"], "properties": {
         "task_id": {"type": "string", "description": "任务号，如 T20261104-0001"},
         "include_batches": {"type": "boolean", "description": "是否返回逐批分仓明细"}}}},
    {"name": "platform_summary", "title": "平台运行概况", "write": False, "fn": t_platform_summary,
     "description": "计算次数、累计分仓件数、各仓件数、生效配置版本、生效模型、应急暂停的仓。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "warehouse_status", "title": "仓库状态", "write": False, "fn": t_warehouse_status,
     "description": "指定日期（默认今天）各仓的状态、是否应急暂停、继任仓，以及之后待生效的仓状态 / 覆盖变更。",
     "inputSchema": {"type": "object", "properties": {"date": {"type": "string", "format": "date", "description": "YYYY-MM-DD"}}}},
    {"name": "model_info", "title": "模型信息", "write": False, "fn": t_model_info,
     "description": "当前生效模型，以及最近几次训练的回测满足率（新模型 / 生效模型 / 现有系统）。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "submit_allocation", "title": "提交分仓计算", "write": True, "fn": t_submit_allocation,
     "description": "提交订单明细发起一次分仓计算（异步）。字段同分仓订单信息表；同一 request_id 重复提交返回原任务。",
     "inputSchema": {"type": "object", "required": ["request_id", "order_lines"], "properties": {
         "request_id": {"type": "string", "description": "调用方唯一请求号（幂等键）"},
         "order_lines": {"type": "array", "items": {"type": "object"},
                         "description": "订单明细，每行必含 订单编号、款号、尺码、合计需求数量、确认交期"},
         "options": {"type": "object", "properties": {"use_inventory": {"type": "boolean"}}}}}},
]
BY_NAME = {t["name"]: t for t in TOOLS}
DEFAULT = {"enabled": False, "tools": [t["name"] for t in TOOLS if not t["write"]]}


def settings_of(db):
    s = db.get(Setting, "mcp")
    return {**DEFAULT, **(s.value if s else {})}


def allowed_tools(db, client):
    st = settings_of(db)
    on = [n for n in st["tools"] if n in BY_NAME]
    return [n for n in on if not client.scopes or n in client.scopes]


def _ok(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _err(rid, code, msg):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}


def handle(ctx, msg):
    """一条 JSON-RPC 消息 → 响应（通知返回 None）。返回 (响应, 记日志用的动作名, 是否成功, 错误)。"""
    rid, method = msg.get("id"), msg.get("method")
    if method is None:
        return None, "（响应消息）", True, ""
    if rid is None:                    # 通知，无需响应
        return None, method, True, ""
    db, client = ctx["db"], ctx["client"]
    if method == "initialize":
        want = (msg.get("params") or {}).get("protocolVersion")
        return _ok(rid, {"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                         "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER,
                         "instructions": "智能分仓平台：查询分仓计算记录与结果、仓库状态、模型信息。"}), method, True, ""
    if method == "ping":
        return _ok(rid, {}), method, True, ""
    if method == "tools/list":
        names = allowed_tools(db, client)
        return _ok(rid, {"tools": [{k: BY_NAME[n][k] for k in ("name", "title", "description", "inputSchema")}
                                   | {"annotations": {"readOnlyHint": not BY_NAME[n]["write"]}} for n in names]}), method, True, ""
    if method == "tools/call":
        p = msg.get("params") or {}
        name = p.get("name")
        if name not in allowed_tools(db, client):
            return _err(rid, -32602, f"工具 {name} 不存在或未对该令牌开放"), f"tools/call {name}", False, "工具未开放"
        try:
            data = BY_NAME[name]["fn"](ctx, p.get("arguments") or {})
            text = json.dumps(data, ensure_ascii=False, default=str)
            return _ok(rid, {"content": [{"type": "text", "text": text}], "structuredContent": json.loads(text),
                             "isError": False}), f"tools/call {name}", True, ""
        except (ValueError, KeyError, TypeError) as e:
            detail = getattr(e, "errors", None)
            text = str(e) + (("：" + json.dumps(detail, ensure_ascii=False)) if detail else "")
            return _ok(rid, {"content": [{"type": "text", "text": text}], "isError": True}), f"tools/call {name}", False, text[:300]
    return _err(rid, -32601, f"不支持的方法 {method}"), method, False, "不支持的方法"
