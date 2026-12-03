"""
外部接口（我们调用别人）：地址、鉴权、超时、重试在平台上配置；密钥只放服务器环境变量，库里记变量名。

内置两个：
  result_push   推送计算结果：开放接口提交的任务算完后，按设计文档 6.3 的格式推送（已接入）
  capacity      获取仓容：预留，核心算法还没有仓容约束，配置了也不会被调用
"""
import json
import os
import threading
import time
from datetime import datetime

import httpx
from sqlalchemy import select

from ..db import ApiCallLog, ApiRequest, ExternalEndpoint, Task

BUILTIN = [
    {"key": "result_push", "name": "推送计算结果", "method": "POST", "wired": True,
     "purpose": "开放接口提交的计算完成后，把订单汇总 + SCCP 明细推送给调用方（海鼎）的结果接收地址"},
    {"key": "capacity", "name": "获取仓容", "method": "GET", "wired": False,
     "purpose": "从海鼎获取各仓、各交货月的仓容上限（预留：核心算法尚未实现仓容约束，配置后不会被调用）"},
]


def ensure_builtin(db):
    for b in BUILTIN:
        if db.get(ExternalEndpoint, b["key"]) is None:
            db.add(ExternalEndpoint(builtin=True, **b))
    db.commit()


def secret_status(ep):
    if ep.auth_type == "none":
        return {"needed": False, "set": True}
    return {"needed": True, "set": bool(ep.secret_env and os.environ.get(ep.secret_env))}


def _headers(ep):
    h = {"Content-Type": "application/json", "User-Agent": "fencang-platform"}
    if ep.auth_type == "none":
        return h
    if not ep.secret_env or not os.environ.get(ep.secret_env):
        raise RuntimeError(f"服务器环境变量 {ep.secret_env or '（未填写变量名）'} 没有设置密钥")
    v = os.environ[ep.secret_env]
    if ep.auth_type == "bearer":
        h["Authorization"] = f"Bearer {v}"
    else:
        h[ep.auth_header or "X-Api-Key"] = v
    return h


def call(db, ep, payload=None, ref="", attempts=1):
    """调用一次外部接口（含重试），每次尝试都写调用日志。→ (ok, 状态码, 说明)"""
    last = (False, 0, "")
    for i in range(max(1, attempts)):
        t0 = time.time()
        status, err = 0, ""
        try:
            if not ep.url:
                raise RuntimeError("没有配置地址")
            with httpx.Client(timeout=ep.timeout_sec) as c:
                r = c.request(ep.method, ep.url, headers=_headers(ep),
                              content=json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None)
            status = r.status_code
            if status >= 300:
                err = f"对方返回 {status}：{r.text[:200]}"
        except (httpx.HTTPError, RuntimeError) as e:
            err = f"{type(e).__name__}: {e}" if isinstance(e, httpx.HTTPError) else str(e)
        ok = not err
        db.add(ApiCallLog(direction="出站", party=ep.name, action=f"{ep.method} {ep.url}"[:120], status=status, ok=ok,
                          ms=int((time.time() - t0) * 1000), ref=ref, error=err))
        db.commit()
        last = (ok, status, err or "成功")
        if ok or (err and "没有配置地址" in err) or "环境变量" in err:
            break
        if i + 1 < attempts:
            time.sleep(min(30, 2 ** i))
    return last


def result_payload(task, req):
    r = task.result or {}
    oh, sh = r.get("order_header") or [], r.get("sccp_header") or []
    return {"task_id": task.task_no, "request_id": req.request_id, "callback_tag": req.callback_tag,
            "version": 1, "is_correction": False, "status": task.status, "error": task.error or None,
            "order_summary": [dict(zip(oh, row)) for row in r.get("order_rows") or []],
            "sccp_detail": [dict(zip(sh, row)) for row in r.get("sccp_rows") or []],
            "degraded": False}


def push_result(Session, task_id, background=True):
    """开放接口来的任务结束后推送结果；不是开放接口来的任务直接返回。"""
    with Session() as db:
        req = db.scalar(select(ApiRequest).where(ApiRequest.task_id == task_id))
        if req is None:
            return
        ep = db.get(ExternalEndpoint, "result_push")
        if ep is None or not ep.enabled or not ep.url:
            req.push_status = "未配置"
            db.commit()
            return
        req.push_status = "待推送"
        db.commit()
        rid = req.id

    def run():
        with Session() as db:
            req = db.get(ApiRequest, rid)
            ep = db.get(ExternalEndpoint, "result_push")
            task = db.get(Task, req.task_id)
            ok, _, msg = call(db, ep, result_payload(task, req), ref=task.task_no, attempts=ep.retries + 1)
            req.push_attempts += 1
            req.push_status, req.push_error = ("已推送", "") if ok else ("推送失败", msg)
            req.pushed_at = datetime.now() if ok else req.pushed_at
            db.commit()
    if background:
        threading.Thread(target=run, daemon=True, name=f"push-{task_id}").start()
    else:
        run()
