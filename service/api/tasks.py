"""计算记录与大盘接口：/api/v1/tasks/*、/api/v1/dashboard。"""
import json
from datetime import date, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import defer

from .. import auth
from ..config_center import store as config_store
from ..db import AuditLog, Task
from ..tasks import store
from ..tasks.engine import ENGINE, compare

MAX_UPLOAD = 20 * 1024 * 1024


def row(t, with_result=False):
    d = {"id": t.id, "task_no": t.task_no, "source": t.source, "status": t.status, "created_at": t.created_at,
         "finished_at": t.finished_at, "created_by": t.created_by, "filename": t.filename,
         "order_nos": t.order_nos, "config_version": t.config_version, "model_version": t.model_version,
         "options": t.options, "error": t.error,
         "stats": {k: v for k, v in (t.stats or {}).items() if not k.endswith("_list") and k != "board"}}
    if with_result:
        d["result"] = {k: v for k, v in (t.result or {}).items() if k not in ("order_rows", "sccp_rows")}
        d["result"]["order_row_count"] = len((t.result or {}).get("order_rows") or [])
        d["result"]["sccp_row_count"] = len((t.result or {}).get("sccp_rows") or [])
    return d


def _add(dst, src):
    for k, v in (src or {}).items():
        dst[k] = dst.get(k, 0) + v


def board_totals(done):
    """各任务的看板聚合求和 → 大盘用的结构。"""
    deliver, newold, cat_wh, dims, sups = {}, {}, {}, {}, {}
    money = {"units": 0, "cost": 0.0, "tag": 0.0, "w_price": 0.0, "w_tag": 0.0, "w_disc": 0.0, "disc_units": 0, "bands": {}}
    for t in done:
        b = (t.stats or {}).get("board") or {}
        for d, m in (b.get("deliver") or {}).items():
            _add(deliver.setdefault(d, {}), m)
        for d, m in (b.get("newold") or {}).items():
            _add(newold.setdefault(d, {}), m)
        for c, m in (b.get("cat_wh") or {}).items():
            _add(cat_wh.setdefault(c, {}), m)
        for d, m in (b.get("dims") or {}).items():
            _add(dims.setdefault(d, {}), m)
        for k, v in (b.get("suppliers") or {}).items():
            c = sups.setdefault(k, {"units": 0, "cost": 0.0, "tag": 0.0, "batches": 0, "skus": set(), "wh": {}})
            for f in ("units", "cost", "tag", "batches"):
                c[f] += v[f]
            c["skus"].update(v["skus"])
            _add(c["wh"], v["wh"])
        m = b.get("money") or {}
        for f in ("units", "cost", "tag", "w_price", "w_tag", "w_disc", "disc_units"):
            money[f] += m.get(f, 0)
        _add(money["bands"], m.get("bands"))
    u = money["units"]
    total_cat = sum(sum(m.values()) for m in cat_wh.values()) or 1
    return {
        "deliver": dict(sorted(deliver.items())), "newold": dict(sorted(newold.items())),
        "by_cat": [{"name": c, "units": sum(m.values()), "share": sum(m.values()) / total_cat, "wh": m}
                   for c, m in sorted(cat_wh.items(), key=lambda x: -sum(x[1].values()))],
        "dims": {d: [{"name": k, "units": v} for k, v in sorted(m.items(), key=lambda x: -x[1])[:12]]
                 for d, m in dims.items()},
        "dim_counts": {d: len(m) for d, m in dims.items()},
        "suppliers": [{"name": k, "units": v["units"], "cost": round(v["cost"], 2), "tag": round(v["tag"], 2),
                       "batches": v["batches"], "skus": len(v["skus"]), "wh": v["wh"]}
                      for k, v in sorted(sups.items(), key=lambda x: -x[1]["units"])],
        "money": {"units": u, "cost": round(money["cost"], 2), "tag": round(money["tag"], 2),
                  "avg_price": money["w_price"] / u if u else None, "avg_tag": money["w_tag"] / u if u else None,
                  "avg_discount": money["w_disc"] / money["disc_units"] if money["disc_units"] else None,
                  "discount_coverage": money["disc_units"] / u if u else None,
                  "cost_rate": money["cost"] / money["tag"] if money["tag"] else None,
                  "bands": [{"name": n, "units": money["bands"].get(n, 0)} for n in ("≤100", "100-200", "200-400", "400-800", ">800")
                            if money["bands"].get(n)]},
    }


def build(get_db, current, Session):
    r = APIRouter(tags=["计算记录"])
    can_view = auth.require(current, menu="tasks")
    can_dash = auth.require(current, menu="dashboard")
    can_upload = auth.require(current, menu="tasks", perm="task_upload")
    can_compare = auth.require(current, menu="tasks", perm="task_compare")

    @r.get("/api/v1/tasks")
    def list_tasks(q: str = "", source: str = "", status: str = "", date_from: date = None, date_to: date = None,
                   page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
                   db=Depends(get_db), _=Depends(can_view)):
        stmt = select(Task).options(defer(Task.result), defer(Task.upload)).order_by(Task.created_at.desc())
        if source:
            stmt = stmt.where(Task.source == source)
        if status:
            stmt = stmt.where(Task.status == status)
        if date_from:
            stmt = stmt.where(Task.created_at >= datetime.combine(date_from, datetime.min.time()))
        if date_to:
            stmt = stmt.where(Task.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
        items = db.scalars(stmt).all()
        if q.strip():
            k = q.strip().lower()
            items = [t for t in items if k in t.task_no.lower() or k in (t.filename or "").lower()
                     or any(k in str(o).lower() for o in t.order_nos or [])]
        total = len(items)
        return {"total": total, "items": [row(t) for t in items[(page - 1) * size: page * size]]}

    @r.get("/api/v1/tasks/options")
    def upload_options(db=Depends(get_db), _=Depends(can_view)):
        """上传计算可选项：当前生效配置里的供应商直发规则。"""
        v = config_store.latest(db)
        return {"config_version": v.id, "engine_ready": ENGINE.ready,
                "supplier_rules": [{"key": x["key"], "label": x["label"], "wh": x["wh"], "suppliers": x["suppliers"]}
                                   for x in v.snapshot["supplier_rules"]]}

    @r.get("/api/v1/tasks/{tid}")
    def get_task(tid: int, db=Depends(get_db), _=Depends(can_view)):
        t = db.get(Task, tid)
        if t is None:
            raise HTTPException(404, "计算记录不存在")
        return row(t, with_result=True)

    @r.get("/api/v1/tasks/{tid}/compare")
    def get_compare(tid: int, db=Depends(get_db), _=Depends(can_compare)):
        t = db.get(Task, tid)
        if t is None or t.status != "已完成":
            raise HTTPException(404, "计算未完成，暂无对比")
        return compare(t.result)

    @r.get("/api/v1/tasks/{tid}/download")
    def download(tid: int, db=Depends(get_db), _=Depends(can_view)):
        t = db.get(Task, tid)
        if t is None or t.status != "已完成":
            raise HTTPException(404, "计算未完成，暂无结果")
        name = f"分仓结果_{t.task_no}.xlsx"
        return Response(store.to_xlsx(t), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})

    @r.post("/api/v1/tasks")
    async def upload(file: UploadFile = File(...), options: str = Form("{}"), db=Depends(get_db),
                     me=Depends(can_upload)):
        name = file.filename or "upload"
        if not name.lower().endswith((".csv", ".xls", ".xlsx")):
            raise HTTPException(422, "请上传 CSV / XLS / XLSX 格式的分仓订单信息表")
        content = await file.read()
        if len(content) > MAX_UPLOAD:
            raise HTTPException(422, "文件超过 20MB，请拆分后上传")
        opts = json.loads(options or "{}")
        v = config_store.latest(db)
        tid = store.submit(Session, me["name"], name, content,
                           {"use_inventory": bool(opts.get("use_inventory")),
                            "supplier_force_keys": list(opts.get("supplier_force_keys") or [])},
                           v.id, v.snapshot)
        db.add(AuditLog(user=me["name"], action="上传计算", target=name, detail={"task_id": tid, "config_version": v.id}))
        db.commit()
        return {"id": tid}

    @r.get("/api/v1/dashboard")
    def dashboard(db=Depends(get_db), _=Depends(can_dash)):
        tasks = db.scalars(select(Task).options(defer(Task.result), defer(Task.upload)).order_by(Task.created_at)).all()
        done = [t for t in tasks if t.status == "已完成"]
        skus, orders, cats, new_skus = set(), set(), set(), set()
        wh, dalei, monthly, daily = {}, {}, {}, {}
        for t in done:
            new_skus.update(t.stats.get("new_sku_list") or [])
            day = t.created_at.strftime("%Y-%m-%d")
            dd = daily.setdefault(day, {"date": day, "tasks": 0, "units": 0})
            dd["tasks"] += 1
            dd["units"] += t.stats.get("units", 0)
            skus.update(t.stats.get("sku_list") or [])
            orders.update(t.stats.get("order_list") or [])
            cats.update(t.stats.get("cat_list") or [])
            for k, v in (t.stats.get("warehouses") or {}).items():
                wh[k] = wh.get(k, 0) + v
            for k, v in (t.stats.get("dalei") or {}).items():
                dalei[k] = dalei.get(k, 0) + v
            m = t.created_at.strftime("%Y-%m")
            mm = monthly.setdefault(m, {"month": m, "tasks": 0, "units": 0})
            mm["tasks"] += 1
            mm["units"] += t.stats.get("units", 0)
        v = config_store.latest(db)
        snap = v.snapshot
        today = date.today().isoformat()
        st = {s["wh"]: s["status"] for s in sorted(snap["status_changes"], key=lambda s: s["effective"])
              if s["effective"] <= today}
        whs = [{"name": w["name"], "status": st.get(w["name"], w.get("initial_status") or "正常"),
                "paused": any(p["wh"] == w["name"] for p in snap["paused"])} for w in snap["warehouses"]]
        upcoming = sorted([{"date": s["effective"], "text": f'{s["wh"]} 进入「{s["status"]}」'}
                           for s in snap["status_changes"] if s["effective"] > today]
                          + [{"date": c["effective"], "text": f'覆盖变更「{c["label"]}」生效'}
                             for c in snap["coverage_changes"] if c["effective"] > today and not c.get("absorbed")],
                          key=lambda x: x["date"])[:6]
        b = board_totals(done)
        units = sum(t.stats.get("units", 0) for t in done)
        return {
            "board": b, "daily": sorted(daily.values(), key=lambda x: x["date"]),
            "totals": {"sccp_rows": sum(t.stats.get("sccp_rows", 0) for t in done),
                       "deliver_days": len(b["deliver"]), "deliver_months": len({d[:7] for d in b["deliver"]}),
                       "avg_units": units / len(done) if done else None,
                       "checks_ok": sum(bool(t.stats.get("checks_ok")) for t in done),
                       "new_skus": len(new_skus), "old_skus": len(skus - new_skus),
                       "tasks": len(tasks), "done": len(done), "failed": sum(t.status == "失败" for t in tasks),
                       "running": sum(t.status == "计算中" for t in tasks),
                       "units": sum(t.stats.get("units", 0) for t in done), "batches": sum(t.stats.get("batches", 0) for t in done),
                       "skus": len(skus), "styles": len({s.rsplit("-", 1)[0] for s in skus}),
                       "orders": len(orders), "categories": len(cats)},
            "by_warehouse": [{"name": k, "units": v} for k, v in sorted(wh.items(), key=lambda x: -x[1])],
            "by_dalei": [{"name": x["name"], "units": x["units"]} for x in b["by_cat"]],
            "monthly": sorted(monthly.values(), key=lambda x: x["month"]),
            "recent": [row(t) for t in sorted(tasks, key=lambda t: t.created_at, reverse=True)[:6]],
            "system": {"config_version": v.id, "config_published_at": v.created_at, "config_kind": v.kind,
                       "engine_ready": ENGINE.ready, "warehouses": whs, "upcoming": upcoming,
                       "paused": snap["paused"]},
        }

    return r
