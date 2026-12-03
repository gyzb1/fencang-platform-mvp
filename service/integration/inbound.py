"""
开放接口的业务部分（与鉴权无关）：提交计算、查询任务。开放接口和 MCP 共用。

提交：order_lines 每行字段同上传表（列名即上传表表头），转成 CSV 后走与平台上传完全相同的计算流程，
任务来源记为「接口」。同一调用方的同一 request_id 重复提交，返回原任务，不重复计算。
"""
import csv
import io

from sqlalchemy import select

from ..config_center import store as config_store
from ..db import ApiRequest, Task
from ..haiding.columns import IMPORT_REQUIRED
from ..tasks import store as task_store

MAX_LINES = 50_000


class InputError(ValueError):
    def __init__(self, message, errors=None):
        super().__init__(message)
        self.errors = errors or []


def validate(body):
    rid = str(body.get("request_id") or "").strip()
    lines = body.get("order_lines")
    errs = []
    if not rid or len(rid) > 64:
        errs.append({"field": "request_id", "problem": "必填，1–64 个字符", "fix": "填调用方侧唯一的请求号"})
    if not isinstance(lines, list) or not lines:
        errs.append({"field": "order_lines", "problem": "必填，订单明细数组", "fix": "每行一个对象，字段同分仓订单信息表"})
    elif len(lines) > MAX_LINES:
        errs.append({"field": "order_lines", "problem": f"超过 {MAX_LINES} 行", "fix": "拆成多次提交"})
    else:
        for i, row in enumerate(lines[:MAX_LINES], start=1):
            if not isinstance(row, dict):
                errs.append({"line": i, "problem": "不是对象"})
                continue
            miss = [c for c in IMPORT_REQUIRED if str(row.get(c) or "").strip() == ""]
            if miss:
                errs.append({"line": i, "field": "、".join(miss), "problem": "必填字段为空", "fix": "补齐后重新提交"})
            if len(errs) >= 50:
                break
    if errs:
        raise InputError(f"提交内容有 {len(errs)} 处问题", errs)
    return rid, lines


def to_csv(lines):
    cols = []
    for r in lines:
        for k in r:
            if k not in cols:
                cols.append(k)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for r in lines:
        w.writerow({k: "" if v is None else v for k, v in r.items()})
    return buf.getvalue().encode("utf-8-sig")


def submit(db, Session, client, body):
    """→ (任务, 是否新建)。"""
    rid, lines = validate(body)
    old = db.scalar(select(ApiRequest).where(ApiRequest.client_id == client.id, ApiRequest.request_id == rid))
    if old is not None:
        return db.get(Task, old.task_id), False
    opts = body.get("options") or {}
    v = config_store.latest(db)
    tid = task_store.submit(Session, client.name, f"接口提交_{rid}.csv", to_csv(lines),
                            {"use_inventory": bool(opts.get("use_inventory")),
                             "supplier_force_keys": list(opts.get("supplier_force_keys") or []),
                             "request_id": rid}, v.id, v.snapshot, source="接口")
    db.add(ApiRequest(client_id=client.id, request_id=rid, task_id=tid,
                      callback_tag=str(body.get("callback_tag") or "")[:200]))
    db.commit()
    return db.get(Task, tid), True


STATUS_OUT = {"计算中": "计算中", "已完成": "已完成", "失败": "失败"}


def task_view(db, t, with_result=False):
    req = db.scalar(select(ApiRequest).where(ApiRequest.task_id == t.id))
    s = t.stats or {}
    out = {"task_id": t.task_no, "request_id": req.request_id if req else None, "status": STATUS_OUT.get(t.status, t.status),
           "created_at": t.created_at.isoformat(timespec="seconds"),
           "finished_at": t.finished_at.isoformat(timespec="seconds") if t.finished_at else None,
           "error": t.error or None, "config_version": t.config_version, "model_version": t.model_version,
           "push_status": req.push_status if req else None}
    if t.status == "已完成":
        out["summary"] = {"units": s.get("units"), "batches": s.get("batches"), "skus": s.get("skus"),
                          "warehouses": s.get("warehouses"), "delivery_from": s.get("delivery_from"),
                          "delivery_to": s.get("delivery_to"), "checks_ok": s.get("checks_ok")}
        if with_result:
            r = t.result or {}
            oh, sh = r.get("order_header") or [], r.get("sccp_header") or []
            out["order_summary"] = [dict(zip(oh, row)) for row in r.get("order_rows") or []]
            out["sccp_detail"] = [dict(zip(sh, row)) for row in r.get("sccp_rows") or []]
    return out
