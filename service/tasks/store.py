"""
计算任务：创建、后台执行、历史导入、导出 Excel。

一期在服务进程内用单线程执行（同一时间只算一单，避免并发占内存）；海鼎接口接入后再拆独立 worker。
"""
import io
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from sqlalchemy import func, select

from ..db import Task
from ..haiding.columns import SCCP_HEADER
from .engine import ENGINE, STATS_VERSION, summarize

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="calc")
_no_lock = threading.Lock()


def next_no(db, prefix="T"):
    with _no_lock:
        day = datetime.now().strftime("%Y%m%d")
        n = db.scalar(select(func.count()).select_from(Task).where(Task.task_no.like(f"{prefix}{day}%"))) or 0
        return f"{prefix}{day}-{n + 1:04d}"


# 任务结束（完成或失败）后依次调用 fn(Session, task_id)，如：接口来的任务推送结果
on_done = []


def submit(Session, user, filename, content, options, config_version, snapshot, source="上传"):
    with Session() as db:
        t = Task(task_no=next_no(db), source=source, status="计算中", created_by=user, filename=filename,
                 config_version=str(config_version), options=options, upload=content)
        db.add(t)
        db.commit()
        tid = t.id
    _pool.submit(_run, Session, tid, snapshot)
    return tid


def _run(Session, tid, snapshot):
    with Session() as db:
        t = db.get(Task, tid)
        try:
            result, model_version = ENGINE.compute(snapshot, t.upload, t.filename, t.options)
            t.result, t.model_version = result, model_version
            t.stats = summarize(result)
            t.order_nos = sorted({r.get("订单编号") for r in result["sku_summary"] if r.get("订单编号")})
            t.status = "已完成" if result["sku_summary"] else "失败"
            if not result["sku_summary"]:
                t.error = "没有可计算的批次：" + "；".join(result["warnings"][:5])
        except Exception as e:                       # noqa: BLE001 —— 任何异常都要落到任务上，页面可见
            t.status, t.error = "失败", f"{type(e).__name__}: {e}"
        t.finished_at = datetime.now()
        db.commit()
    for fn in on_done:
        try:
            fn(Session, tid)
        except Exception:                            # noqa: BLE001 —— 回调失败不影响任务本身
            logging.getLogger("fencang").exception("任务 %s 完成回调失败", tid)


def import_history(Session, history_dir):
    """把 V4 工具的计算记录（order_history）导入为只读的历史任务；已导入的跳过。返回导入条数。"""
    root = Path(history_dir)
    if not root.exists():
        return 0
    n = 0
    with Session() as db:
        for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / "result.json").exists()):
            no = f"H{d.name}"
            if db.scalar(select(Task.id).where(Task.task_no == no)):
                continue
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8")) if (d / "meta.json").exists() else {}
            res = json.loads((d / "result.json").read_text(encoding="utf-8"))
            up = next((p for p in d.iterdir() if p.name.startswith("upload.")), None)
            result = {k: res.get(k) for k in ("summary", "sku_summary", "order_header", "order_rows",
                                              "sccp_rows", "warnings", "stats", "checks", "forced_detail")}
            if result["order_rows"] and isinstance(result["order_rows"][0], dict):
                result["order_rows"] = [[r.get(c) for c in result["order_header"]] for r in result["order_rows"]]
            if result["sccp_rows"] and result["sccp_rows"][0] == SCCP_HEADER:     # V4 把表头存在第一行
                result["sccp_rows"] = result["sccp_rows"][1:]
            result["sccp_header"] = SCCP_HEADER
            created = datetime.strptime(meta.get("created_at", d.name[:15]), "%Y-%m-%d %H:%M:%S") \
                if meta.get("created_at") else datetime.strptime(d.name[:15], "%Y%m%d-%H%M%S")
            db.add(Task(task_no=no, source="历史导入", status="已完成", created_at=created, finished_at=created,
                        created_by="V4 工具", filename=meta.get("filename", up.name if up else ""),
                        order_nos=meta.get("order_nos", []), config_version="V4 工具",
                        model_version="V4 模型（2026-07-23 训练）",
                        options={"use_inventory": res.get("used_inventory"),
                                 "supplier_force_keys": res.get("supplier_force_keys")},
                        stats=summarize(result), result=result, upload=up.read_bytes() if up else None))
            n += 1
        db.commit()
    return n


def refresh_stats(Session):
    """汇总口径升级后，按结果重算旧记录的 stats。返回重算条数。"""
    n = 0
    with Session() as db:
        for t in db.scalars(select(Task).where(Task.status == "已完成")).all():
            if (t.stats or {}).get("v") != STATS_VERSION and t.result:
                t.stats = summarize(t.result)
                n += 1
        db.commit()
    return n


def to_xlsx(task):
    """订单汇总 + SCCP 明细两个工作表（即推送给海鼎的内容）。"""
    r = task.result
    wb = Workbook()
    ws = wb.active
    ws.title = "订单汇总"
    ws.append(r["order_header"])
    for row in r["order_rows"]:
        ws.append(row)
    ws2 = wb.create_sheet("SCCP明细")
    ws2.append(r.get("sccp_header") or SCCP_HEADER)
    for row in r.get("sccp_rows") or []:
        ws2.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
