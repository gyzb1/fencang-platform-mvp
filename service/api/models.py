"""模型接口：/api/v1/models/*。训练 + 回测验证在后台子进程里跑，完成后可发布为线上生效模型，也可回退。"""
import threading
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import auth, settings
from ..config_center import store as config_store
from ..db import AuditLog, ModelBacktest, ModelRun
from ..models import backtests as BT
from ..models import datasets as D
from ..models import metrics as MT
from ..models import plan as P
from ..models import runner
from ..tasks.engine import ENGINE


class PlanRow(BaseModel):
    name: str
    mode: str
    into: Optional[str] = None


MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


class FilesIn(BaseModel):
    sales: list[str]
    inventory: list[str]
    snapshot: str = ""
    freight: list[str]


class ValidationIn(BaseModel):
    mode: Literal["random", "time"] = "random"
    share: float = 0.2
    from_: Optional[str] = Field(None, alias="from", pattern=MONTH)
    to: Optional[str] = Field(None, pattern=MONTH)


class WindowsIn(BaseModel):
    feature_to: str = Field(pattern=MONTH)
    target_from: str = Field(pattern=MONTH)
    target_to: str = Field(pattern=MONTH)
    test_from: str = Field(pattern=MONTH)
    test_to: str = Field(pattern=MONTH)
    validation: ValidationIn = ValidationIn()


class RunIn(BaseModel):
    plan: list[PlanRow]
    files: FilesIn
    windows: WindowsIn
    rebuild_data: bool = False
    note: str = Field("", max_length=200)


class ScanIn(BaseModel):
    force: bool = False


class BacktestIn(BaseModel):
    model: str = Field(pattern=r"^(initial|run:\d+)$")
    source: str = Field(min_length=1, max_length=40)
    from_: str = Field(alias="from", pattern=MONTH)
    to: str = Field(pattern=MONTH)
    note: str = Field("", max_length=200)
    baseline: bool = True                 # 同时回测当前生效模型作对照（口径相同时）

    def as_dict(self):
        return {"model": self.model, "source": self.source, "from": self.from_, "to": self.to, "note": self.note.strip(),
                "baseline": self.baseline}


def bt_row(b, full=False):
    d = {"id": b.id, "bt_no": b.bt_no, "status": b.status, "created_at": b.created_at, "finished_at": b.finished_at,
         "created_by": b.created_by, "note": b.note, "model": b.model, "options": b.options, "progress": b.progress,
         "error": b.error, "overall": (b.report or {}).get("overall")}
    if full:
        d["report"] = b.report
    return d


class PublishIn(BaseModel):
    basis: str = Field(min_length=1, max_length=200)


def run_row(r, full=False):
    d = {"id": r.id, "run_no": r.run_no, "status": r.status, "created_at": r.created_at, "finished_at": r.finished_at,
         "created_by": r.created_by, "note": r.note, "options": r.options, "window_text": runner.window_text(r.options),
         "active": r.active,
         "published_at": r.published_at, "published_by": r.published_by, "error": r.error,
         "baseline": r.baseline.get("version") if r.baseline else None,
         "slots": P.describe(r.plan) if r.plan else [], "progress": _progress(r.progress)}
    rep = r.report or {}
    d["summary"] = {"data_to": rep.get("data_to"), "samples": rep.get("train", {}).get("samples"),
                    **(rep.get("backtest", {}).get("overall") or {})} if rep else None
    if full:
        d["plan"], d["report"] = r.plan, r.report
    return d


def _progress(prog):
    if not prog:
        return {"steps": [], "current": None}
    done = {s["step"]: s for s in prog.get("steps", [])}
    cur = (prog.get("current") or {}).get("step")
    steps = []
    for x in prog.get("plan", []):
        s = done.get(x["step"])
        st = "完成" if s and s["returncode"] == 0 else "失败" if s else "进行中" if x["step"] == cur else "等待"
        steps.append({"step": x["step"], "label": runner.STEP_LABELS.get(x["step"], x["step"]), "status": st,
                      "elapsed_sec": s["elapsed_sec"] if s else None,
                      "started": (prog.get("current") or {}).get("started") if x["step"] == cur else None})
    return {"steps": steps, "current": cur}


def build(get_db, current, Session):
    r = APIRouter(tags=["模型"])
    can_view = auth.require(current, menu="model")
    can_train = auth.require(current, menu="model", perm="model_train")
    can_publish = auth.require(current, menu="model", perm="model_publish")

    def snapshot(db):
        return config_store.latest(db).snapshot

    def active_info(db):
        src = runner.active_source(db)
        info = {"version": src["version"], "kind": src["kind"], "since": None, "by": None, "report": None,
                "loaded": ENGINE.ready}
        if src["kind"] == "bundle":
            m = db.get(ModelRun, src["run_id"])
            info.update(since=m.published_at, by=m.published_by, report=m.report, run_id=m.id,
                        slots=P.describe(m.plan))
        else:
            info["slots"] = [str(x) for x in slot_names(db, src["dir"])]
        return info

    def slot_names(db, model_dir):
        by = {w["model_code"]: w["name"] for w in snapshot(db)["warehouses"]}
        return [by.get(c, str(c)) for c in runner.slot_codes(model_dir)]

    def options_of(body):
        v = body.windows.validation
        val = {"mode": "random", "share": v.share} if v.mode == "random" else {"mode": "time", "from": v.from_, "to": v.to}
        if v.mode == "time" and not (v.from_ and v.to):
            raise HTTPException(422, "时间外验证要填验证期的开始月和结束月")
        return {"files": body.files.model_dump(), "windows": {**body.windows.model_dump(exclude={"validation"}), "validation": val}}

    def prepare_request(db, body):
        """请求 → (options, plan, wh_map, baseline, issues, info, off)。issues 按页面步骤分：files / windows / plan。"""
        snap = snapshot(db)
        src = runner.active_source(db)
        slots = runner.slot_codes(src["dir"])
        default = {x["name"]: x for x in P.default_plan(snap, slots)}
        plan = []
        for row in body.plan:
            if row.name not in default:
                raise HTTPException(409, f"仓库「{row.name}」不在当前配置里，请刷新页面")
            plan.append({**default[row.name], "mode": row.mode, "into": row.into if row.mode == "并入" else None})
        pe, pw = P.check(plan, snap, slots)
        opts = options_of(body)
        issues, info = D.check(opts)
        issues["plan"] = {"errors": pe, "warnings": pw}
        # 仓口径只看自己的错误；数据 / 时间范围有错时也照样给出口径、对照模型与要重建的数据，页面各步骤互不影响
        wh_map = P.warehouse_map(plan, snap) if not pe else None
        off, steps = None, []
        if wh_map and info is not None:
            off = D.offline_config(runner.offline_defaults(), opts)
            steps = D.rebuild_steps(off, wh_map["warehouses"], body.rebuild_data)
        # 口径仓与生效模型一致时才能用同一份数据回测生效模型做对照
        baseline = None
        if wh_map and [w["model_code"] for w in wh_map["warehouses"]] == slots:
            baseline = src
        elif wh_map:
            pw.append("训练仓口径与生效模型不同，无法用同一份数据回测生效模型，只和现有系统对比")
        opts.update(rebuild_data=body.rebuild_data, rebuild_steps=[s for s, _ in steps])
        return opts, plan, wh_map, baseline, issues, {**(info or {}), "rebuild": steps}, off

    @r.get("/api/v1/models/overview")
    def overview(db=Depends(get_db), _=Depends(can_view)):
        runs = db.scalars(select(ModelRun).order_by(ModelRun.id.desc())).all()
        return {"active": active_info(db), "running": any(x.status == "运行中" for x in runs),
                "backtest_running": BT.running(db) is not None,
                "runs": [run_row(x) for x in runs]}

    @r.get("/api/v1/models/initial")
    def initial(db=Depends(get_db), _=Depends(can_view)):
        """V4 初始模型的信息；回测效果取最近一次带对照的训练（用同一份数据回测过初始模型）。"""
        names = {w["model_code"]: w["name"] for w in snapshot(db)["warehouses"]}
        info = runner.initial_info(names)
        src = runner.active_source(db)
        info.update(version=runner.INITIAL["version"], active=src["kind"] == "v4", slots=slot_names(db, runner.INITIAL["dir"]),
                    backtest=None)
        # 优先用单独回测的最近一次；没有时取最近一次以初始模型为对照的训练
        b = db.scalar(select(ModelBacktest).where(ModelBacktest.status == "已完成", ModelBacktest.model["key"].as_string() == "initial")
                      .order_by(ModelBacktest.id.desc()).limit(1))
        if b is not None:
            BT.ensure_metrics(db, b)
            info["backtest"] = {**b.report, "from_backtest": b.bt_no, "from_backtest_id": b.id,
                                "source_label": b.options.get("source_label")}
            return info
        for m in db.scalars(select(ModelRun).where(ModelRun.status == "已完成").order_by(ModelRun.id.desc())).all():
            rep = m.report or {}
            if m.baseline.get("version") == runner.INITIAL["version"] and rep.get("backtest", {}).get("overall", {}).get("baseline") is not None:
                rep = ensure_run_metrics(db, m).report
                info["backtest"] = {**MT.as_baseline(rep["backtest"]), "from_run": m.run_no, "from_run_id": m.id,
                                    "months": rep.get("backtest_months"), "test": rep.get("test")}
                break
        return info

    def last_options(db):
        """上次训练的选择（新格式的才沿用）；没有就用命令行流水线的缺省配置。"""
        for m in db.scalars(select(ModelRun).order_by(ModelRun.id.desc())).all():
            if (m.options or {}).get("files"):
                return {k: m.options[k] for k in ("files", "windows")}, m.run_no
        return D.options_from_offline(runner.offline_defaults()), None

    @r.get("/api/v1/models/prepare")
    def prepare(db=Depends(get_db), _=Depends(can_train)):
        snap = snapshot(db)
        src = runner.active_source(db)
        defaults, from_run = last_options(db)
        return {"plan": P.default_plan(snap, runner.slot_codes(src["dir"])), "modes": P.MODES,
                "active": src["version"], "defaults": defaults, "defaults_from": from_run,
                "durations": runner.last_durations(), "running": runner.busy(db) is not None,
                "backtest_running": BT.running(db) is not None}

    @r.get("/api/v1/models/datasets")
    def datasets(_=Depends(can_train)):
        """原始数据目录的文件与扫描结果；suggest 为「按最新数据排布」的选择。"""
        fl = D.files()
        return {"raw_dir": str(runner.settings.RAW_DIR), "files": fl, "scan": D.scan_state(),
                "unscanned": [f["name"] for f in fl if not f["scanned"]], "suggest": D.suggest()}

    @r.post("/api/v1/models/datasets/scan")
    def scan(body: ScanIn, me=Depends(can_train)):
        started = D.start_scan(body.force)
        return {"started": started, "scan": D.scan_state()}

    @r.post("/api/v1/models/check")
    def check(body: RunIn, db=Depends(get_db), _=Depends(can_train)):
        opts, plan, wh_map, baseline, issues, info, off = prepare_request(db, body)
        return {"issues": issues, "errors": [e for x in issues.values() for e in x["errors"]],
                "warnings": [w for x in issues.values() for w in x["warnings"]], "info": info,
                "rebuild": [{"step": s, "label": runner.STEP_LABELS[s], "reason": why} for s, why in info["rebuild"]],
                "slots": P.describe(plan), "baseline": baseline["version"] if baseline else None,
                "est_minutes": runner.estimate(opts["rebuild_steps"], baseline is not None)}

    @r.post("/api/v1/models/runs")
    def create(body: RunIn, db=Depends(get_db), me=Depends(can_train)):
        opts, plan, wh_map, baseline, issues, info, off = prepare_request(db, body)
        errors = [e for x in issues.values() for e in x["errors"]]
        if errors:
            raise HTTPException(422, "；".join(errors))
        if D.scan_state()["running"]:
            raise HTTPException(409, "正在扫描数据文件，请等扫描结束后再发起")
        try:
            rid = runner.start(Session, me["name"], opts, plan, wh_map, baseline, body.note.strip(), off)
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
        db.add(AuditLog(user=me["name"], action="发起模型训练", target=db.get(ModelRun, rid).run_no,
                        detail={"口径": P.describe(plan), "重建数据": [runner.STEP_LABELS[s] for s in opts["rebuild_steps"]],
                                "时间范围": runner.window_text(opts), "销售文件": opts["files"]["sales"]}))
        db.commit()
        return {"id": rid}

    def ensure_run_metrics(db, m):
        """早期训练的报表只有满足率：按回测输出目录补算评测指标并存回。"""
        rep = m.report or {}
        d = settings.RUNS_DIR / m.run_no
        if m.status != "已完成" or not rep.get("backtest") or rep["backtest"].get("metrics") or not (d / "backtest" / "overall.csv").exists():
            return m
        try:
            m.report = {**rep, "backtest": MT.report(d / "backtest", d / "backtest_base")}
            db.commit()
        except Exception:                 # noqa: BLE001  补算失败就按旧报表显示
            db.rollback()
        return m

    def get_run(db, rid):
        m = db.get(ModelRun, rid)
        if m is None:
            raise HTTPException(404, "训练记录不存在")
        return m

    @r.get("/api/v1/models/runs/{rid}")
    def detail(rid: int, db=Depends(get_db), _=Depends(can_view)):
        return run_row(ensure_run_metrics(db, get_run(db, rid)), full=True)

    @r.get("/api/v1/models/runs/{rid}/log")
    def log(rid: int, step: str = "", db=Depends(get_db), _=Depends(can_view)):
        m = get_run(db, rid)
        if step and step not in runner.STEP_LABELS:
            raise HTTPException(404, "没有这个步骤")
        return {"text": runner.log_tail(m.run_no, step or None, lines=200)}

    @r.post("/api/v1/models/runs/{rid}/cancel")
    def cancel(rid: int, db=Depends(get_db), me=Depends(can_train)):
        m = get_run(db, rid)
        if m.status != "运行中" or not runner.cancel(rid):
            raise HTTPException(409, "这次训练已经结束")
        db.add(AuditLog(user=me["name"], action="取消模型训练", target=m.run_no))
        db.commit()
        return {"ok": True}

    @r.delete("/api/v1/models/runs/{rid}")
    def delete(rid: int, db=Depends(get_db), me=Depends(can_train)):
        m = get_run(db, rid)
        if m.status == "运行中":
            raise HTTPException(409, "训练进行中，请先取消")
        if m.published_at:
            raise HTTPException(409, "发布过的模型要保留，用于复盘和回退")
        runner.remove(m.run_no)
        db.add(AuditLog(user=me["name"], action="删除训练记录", target=m.run_no))
        db.delete(m)
        db.commit()
        return {"ok": True}

    def switch(db, m, me, basis):
        prev = runner.active_source(db)["version"]
        for x in db.scalars(select(ModelRun).where(ModelRun.active.is_(True))).all():
            x.active = False
        if m is not None:
            m.active, m.published_at, m.published_by = True, datetime.now(), me["name"]
        db.add(AuditLog(user=me["name"], action="发布模型" if m else "回退到初始模型",
                        target=m.run_no if m else runner.INITIAL["version"], detail={"原模型": prev, "依据": basis}))
        db.commit()
        ENGINE.reset()
        threading.Thread(target=ENGINE.load, daemon=True, name="engine-reload").start()

    @r.post("/api/v1/models/runs/{rid}/publish")
    def publish(rid: int, body: PublishIn, db=Depends(get_db), me=Depends(can_publish)):
        m = get_run(db, rid)
        if m.status != "已完成":
            raise HTTPException(409, "只有已完成的训练可以发布")
        if m.active:
            raise HTTPException(409, "这个模型已经是生效模型")
        names = {w["name"] for w in snapshot(db)["warehouses"]}
        lost = [s["name"] for s in (m.report or {}).get("slots", []) if s["name"] not in names]
        if lost:
            raise HTTPException(409, f"模型里的仓 {'、'.join(lost)} 已不在当前配置里，不能发布")
        switch(db, m, me, body.basis.strip())
        return {"ok": True}

    # ---------------------------------------------------------------- 单独回测
    def public_source(s):
        return {k: v for k, v in s.items() if k != "dir"}

    @r.get("/api/v1/models/backtest/prepare")
    def bt_prepare(model: str, db=Depends(get_db), _=Depends(can_train)):
        m = BT.model_of(db, model)
        if m is None:
            raise HTTPException(404, "模型不存在或还没训练完成")
        srcs = BT.sources(db, m)
        first = next((s for s in srcs if s["ok"]), None)
        f, t = BT.default_months(m, first) if first else (None, None)
        base = BT.baseline_of(db, m)
        return {"model": {"key": m["key"], "version": m["version"], "target_window": m["target_window"]},
                "baseline": {k: v for k, v in base.items() if k != "dir"} if base else None,
                "sources": [public_source(s) for s in srcs],
                "default": {"source": first["key"] if first else None, "from": f, "to": t},
                "busy": "训练" if runner.busy(db) else "回测" if BT.running(db) else None,
                "max_months": BT.MAX_MONTHS}

    @r.post("/api/v1/models/backtest/check")
    def bt_check(body: BacktestIn, db=Depends(get_db), _=Depends(can_train)):
        b = body.as_dict()
        model, _, errors, warnings = BT.check(db, b)
        base = BT.baseline_of(db, model) if model and b["baseline"] else None
        rounds = 2 if base and base["ok"] else 1
        return {"errors": errors, "warnings": warnings, "est_seconds": BT.estimate_sec(b, rounds) if not errors else None}

    @r.post("/api/v1/models/backtests")
    def bt_create(body: BacktestIn, db=Depends(get_db), me=Depends(can_train)):
        b = body.as_dict()
        model, src, errors, _ = BT.check(db, b)
        if errors:
            raise HTTPException(422, "；".join(errors))
        base = BT.baseline_of(db, model) if b["baseline"] else None
        try:
            bid = BT.start(Session, me["name"], model, src, b, base if base and base["ok"] else None)
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
        x = db.get(ModelBacktest, bid)
        db.add(AuditLog(user=me["name"], action="发起回测", target=x.bt_no,
                        detail={"模型": model["version"], "数据": src["label"], "月份": f'{b["from"]} ~ {b["to"]}',
                                "对照": (x.options.get("baseline") or {}).get("version") or "仅现有系统"}))
        db.commit()
        return {"id": bid}

    @r.get("/api/v1/models/backtests")
    def bt_list(model: str = "", db=Depends(get_db), _=Depends(can_view)):
        q = select(ModelBacktest).order_by(ModelBacktest.id.desc())
        rows = [x for x in db.scalars(q).all() if not model or x.model.get("key") == model]
        return [bt_row(x) for x in rows]

    def get_bt(db, bid):
        b = db.get(ModelBacktest, bid)
        if b is None:
            raise HTTPException(404, "回测记录不存在")
        return b

    @r.get("/api/v1/models/backtests/{bid}")
    def bt_detail(bid: int, db=Depends(get_db), _=Depends(can_view)):
        return bt_row(BT.ensure_metrics(db, get_bt(db, bid)), full=True)

    @r.get("/api/v1/models/backtests/{bid}/log")
    def bt_log(bid: int, db=Depends(get_db), _=Depends(can_view)):
        return {"text": BT.log_tail(get_bt(db, bid).bt_no)}

    @r.post("/api/v1/models/backtests/{bid}/cancel")
    def bt_cancel(bid: int, db=Depends(get_db), me=Depends(can_train)):
        b = get_bt(db, bid)
        if b.status != "运行中" or not BT.cancel(bid):
            raise HTTPException(409, "这次回测已经结束")
        db.add(AuditLog(user=me["name"], action="取消回测", target=b.bt_no))
        db.commit()
        return {"ok": True}

    @r.delete("/api/v1/models/backtests/{bid}")
    def bt_delete(bid: int, db=Depends(get_db), me=Depends(can_train)):
        b = get_bt(db, bid)
        if b.status == "运行中":
            raise HTTPException(409, "回测进行中，请先取消")
        BT.remove(b.bt_no)
        db.add(AuditLog(user=me["name"], action="删除回测记录", target=b.bt_no))
        db.delete(b)
        db.commit()
        return {"ok": True}

    @r.post("/api/v1/models/restore-initial")
    def restore(body: PublishIn, db=Depends(get_db), me=Depends(can_publish)):
        if runner.active_source(db)["kind"] == "v4":
            raise HTTPException(409, "当前已经是初始模型")
        switch(db, None, me, body.basis.strip())
        return {"ok": True}

    return r
