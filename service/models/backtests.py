"""
单独回测：对已有模型（初始模型或某次训练）在指定数据、指定月份上跑月度回测，与现有系统对比。不影响线上。

  模型   initial | run:<训练 id>
  数据   与模型口径仓一致的一份数据缓存：初始模型自带数据、某次训练的产物包、共享数据缓存（workspace/cache）
  月份   数据覆盖范围内的连续月份；与模型目标期重叠时提示「结果偏乐观」

  <RUNS_DIR>/_backtests/<回测号>/  backtest.log、out/（overall.csv、by_*.csv、明细/）

在子进程里跑 offline/evaluate/backtest.py（与训练里的回测同一份程序），逐月输出进度。
回测的不是当前生效模型、且口径仓相同时，可以同时用「生效模型 × 同一份数据」再回测一遍（out_base/），
三方对比：本模型 / 生效模型 / 现有系统。
与模型训练互斥：训练可能正在重建共享数据缓存，同时只跑一个离线任务。
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import func, select

from offline import windows as W

from .. import settings
from ..db import ModelBacktest, ModelRun
from . import metrics, runner

BACKTEST_PY = settings.PROD / "offline" / "evaluate" / "backtest.py"
MAX_MONTHS = 24
LOAD_SEC, MONTH_SEC = 20, 16          # 预计用时：加载模型与数据 + 每月
MONTH_LINE = re.compile(r"^\s*(\d{4}-\d{2}): [\d,]+ 个 SKU")

_proc = {}
_cancel = set()


def bt_dir():
    return settings.RUNS_DIR / "_backtests"


# ---------------------------------------------------------------- 模型与数据
def model_of(db, key):
    """key → {key, version, dir, codes, target_window}；找不到返回 None。"""
    if key == "initial":
        src = runner.INITIAL
        return {"key": key, "version": src["version"], "dir": Path(src["dir"]),
                "codes": runner.slot_codes(src["dir"]),
                "target_window": runner.initial_info({})["train"]["target_window"]}
    m = re.fullmatch(r"run:(\d+)", key or "")
    r = db.get(ModelRun, int(m.group(1))) if m else None
    if r is None or r.status != "已完成":
        return None
    d = settings.RUNS_DIR / r.run_no / "bundle"
    if not (d / "model_gb.pkl").exists():
        return None
    return {"key": key, "version": r.run_no, "dir": d, "codes": runner.slot_codes(d),
            "target_window": ((r.report or {}).get("train") or {}).get("target_window")}


def data_codes(d):
    """一份数据缓存按哪些口径仓构建。"""
    p = d / "warehouse_map.json"
    if p.exists():
        return [int(w["model_code"]) for w in json.loads(p.read_text(encoding="utf-8"))["warehouses"]]
    p = d / "data_signature.json"
    if p.exists():
        try:
            return [int(w[0]) for w in json.loads(p.read_text(encoding="utf-8"))["steps"]["sales"]["warehouses"]]
        except (KeyError, ValueError, TypeError):
            pass
    return runner.slot_codes(d)


def data_range(d):
    p = d / "sales_month_coverage.csv"
    if p.exists():
        m = pd.read_csv(p, encoding="utf-8-sig")["月份"].astype(str)
        return m.min(), m.max()
    if d.resolve() == Path(runner.INITIAL["dir"]).resolve():
        i = runner.initial_info({})
        return i["data_from"], i["data_to"]
    return None, None


def _source(key, label, d, codes, note=""):
    if not (d / "warehouse_monthly.pkl").exists() or not (d / "inventory_wh_avg.pkl").exists():
        return None
    f, t = data_range(d)
    ok = sorted(data_codes(d)) == sorted(codes)
    return {"key": key, "label": label, "note": note, "dir": d, "from": f, "to": t, "ok": ok and bool(t),
            "reason": "" if ok else "这份数据的口径仓与模型不同，不能用来回测这个模型"}


def sources(db, model):
    """可选的数据：模型自己的数据在前，其次共享数据缓存，再其次其他训练的产物包。"""
    out = []
    if model["key"] == "initial":
        out.append(_source("initial", "初始模型自带数据", model["dir"], model["codes"], "V4 训练时的数据"))
    else:
        out.append(_source(model["key"], f"训练 {model['version']} 的数据", model["dir"], model["codes"], "这次训练用的数据缓存"))
    out.append(_source("cache", "共享数据缓存", runner.CACHE_DIR, model["codes"], "最近一次训练重建后的数据"))
    for r in db.scalars(select(ModelRun).where(ModelRun.status == "已完成").order_by(ModelRun.id.desc())).all():
        key = f"run:{r.id}"
        if key != model["key"]:
            out.append(_source(key, f"训练 {r.run_no} 的数据", settings.RUNS_DIR / r.run_no / "bundle", model["codes"]))
    return [s for s in out if s]


def default_months(model, src):
    """缺省：目标期之后到数据末尾（最多 12 个月）；目标期之后没有数据时取最近 3 个月。"""
    lo, hi = W.ym(src["from"]), W.ym(src["to"])
    tw = model.get("target_window")
    start = W.ym(tw.split("~")[1].strip()) + 1 if tw else lo
    if start > hi:
        start = hi - 2
    start = max(start, lo, hi - 11)
    return W.label(start), W.label(hi)


def baseline_of(db, model):
    """当前生效模型作对照：{key, version, dir, ok, reason}；回测的就是生效模型时返回 None。"""
    a = runner.active_source(db)
    key = "initial" if a["kind"] != "bundle" else f"run:{a['run_id']}"
    if key == model["key"]:
        return None
    ok = sorted(runner.slot_codes(a["dir"])) == sorted(model["codes"])
    return {"key": key, "version": a["version"], "dir": Path(a["dir"]), "ok": ok,
            "reason": "" if ok else "生效模型的口径仓与这个模型不同，不能在同一份数据上对比"}


def check(db, body):
    """返回 (model, source, errors, warnings)。"""
    errors, warnings = [], []
    model = model_of(db, body["model"])
    if model is None:
        return None, None, ["模型不存在或还没训练完成"], []
    src = next((s for s in sources(db, model) if s["key"] == body["source"]), None)
    if src is None:
        return model, None, ["数据不存在，请刷新页面"], []
    if not src["ok"]:
        errors.append(src["reason"] or "这份数据没有可用的月份")
    f, t = W.ym(body["from"]), W.ym(body["to"])
    if f > t:
        errors.append("开始月不能晚于结束月")
    elif t - f + 1 > MAX_MONTHS:
        errors.append(f"一次最多回测 {MAX_MONTHS} 个月")
    if src["to"] and (f < W.ym(src["from"]) or t > W.ym(src["to"])):
        errors.append(f"这份数据只有 {src['from']} ~ {src['to']} 的销量，回测月份要在这个范围内")
    tw = model.get("target_window")
    if tw and not errors:
        a, b = (W.ym(x.strip()) for x in tw.split("~"))
        if f <= b and t >= a:
            warnings.append(f"回测月份与模型的目标期 {tw} 重叠：这些月份的销量模型训练时见过，结果会偏乐观")
    return model, src, errors, warnings


def estimate_sec(body, rounds=1):
    return (LOAD_SEC + MONTH_SEC * (W.ym(body["to"]) - W.ym(body["from"]) + 1)) * rounds


# ---------------------------------------------------------------- 执行
def running(db):
    return db.scalar(select(ModelBacktest).where(ModelBacktest.status == "运行中"))


def next_no(db):
    day = datetime.now().strftime("%Y%m%d")
    n = db.scalar(select(func.count()).select_from(ModelBacktest).where(ModelBacktest.bt_no.like(f"B{day}%"))) or 0
    return f"B{day}-{n + 1:02d}"


def start(Session, user, model, src, body, base=None):
    with runner._lock, Session() as db:
        if runner.busy(db):
            raise RuntimeError("正在训练模型，训练结束后再回测")
        if running(db):
            raise RuntimeError("已有回测在进行，请等它结束")
        months = W.ym(body["to"]) - W.ym(body["from"]) + 1
        rounds = 2 if base else 1
        b = ModelBacktest(bt_no=next_no(db), status="运行中", created_by=user, note=body.get("note", ""),
                          model={"key": model["key"], "version": model["version"]},
                          options={"source": src["key"], "source_label": src["label"], "from": body["from"], "to": body["to"],
                                   "baseline": {"key": base["key"], "version": base["version"]} if base else None},
                          progress={"done": 0, "total": months * rounds, "months": months, "rounds": rounds,
                                    "round": 1, "loaded": False, "current": None})
        db.add(b)
        db.commit()
        bid, no = b.id, b.bt_no
    d = bt_dir() / no
    d.mkdir(parents=True, exist_ok=True)
    whmap = next((p for p in (src["dir"] / "warehouse_map.json", model["dir"] / "warehouse_map.json") if p.exists()), None)
    def cmd_for(model_dir, out):
        return [sys.executable, "-u", str(BACKTEST_PY), "--months", f'{body["from"]}:{body["to"]}',
                "--data-dir", str(src["dir"]), "--model-dir", str(model_dir), "--out", str(d / out)]
    cmds = [cmd_for(model["dir"], "out")] + ([cmd_for(base["dir"], "out_base")] if base else [])
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
           "FENCANG_RAW_DIR": str(settings.RAW_DIR), "FENCANG_WORK_DIR": str(runner.CACHE_DIR.parent)}
    if whmap:
        env["FENCANG_WAREHOUSE_MAP"] = str(whmap)
    threading.Thread(target=_execute, args=(Session, bid, d, cmds, env, body), daemon=True, name=f"backtest-{no}").start()
    return bid


def progress_of(log_text, body, rounds=1):
    """两轮时日志里先是本模型、再是生效模型，各有一行「加载 …」和逐月一行。"""
    labels = [W.label(m) for m in range(W.ym(body["from"]), W.ym(body["to"]) + 1)]
    n = len(labels)
    lines = log_text.splitlines()
    done = sum(1 for x in lines if MONTH_LINE.match(x))
    loads = sum(1 for x in lines if x.startswith("加载 "))
    rnd = min(rounds, done // n + 1) if n else 1
    loaded = loads >= rnd
    finished = done >= n * rounds
    cur = labels[done % n] if loaded and not finished else None
    return {"done": done, "total": n * rounds, "months": n, "rounds": rounds, "round": rnd,
            "loaded": loaded, "current": cur, "summarizing": loaded and finished}


def _sync(Session, bid, d, body):
    try:
        text = (d / "backtest.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    with Session() as db:
        b = db.get(ModelBacktest, bid)
        rounds = 2 if (b.options or {}).get("baseline") else 1
        b.progress = {**progress_of(text, body, rounds), "started": b.created_at.isoformat()}
        db.commit()


def _execute(Session, bid, d, cmds, env, body):
    rcs = []
    with open(d / "backtest.log", "w", encoding="utf-8") as out:
        for i, cmd in enumerate(cmds):
            if i:
                out.write("\n== 对照：当前生效模型，同一份数据、同样月份 ==\n")
                out.flush()
            p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env, cwd=settings.PROD,
                                 start_new_session=True)
            _proc[bid] = p
            while p.poll() is None:
                time.sleep(1)
                _sync(Session, bid, d, body)
            rcs.append(p.returncode)
            if p.returncode != 0 or bid in _cancel:
                break
    _proc.pop(bid, None)
    _sync(Session, bid, d, body)
    with Session() as db:
        b = db.get(ModelBacktest, bid)
        b.finished_at = datetime.now()
        if bid in _cancel:
            _cancel.discard(bid)
            b.status, b.error = "已取消", "已手动取消"
        elif rcs[0] == 0:
            # 对照（生效模型）那一轮失败时，本模型的结果照常给出，只是少了对照
            base_ok = len(rcs) > 1 and rcs[1] == 0
            try:
                b.report = {**metrics.report(d / "out", d / "out_base" if base_ok else None), "test": runner.test_set(d / "out"),
                            "months": f'{body["from"]}:{body["to"]}'}
                if len(cmds) > 1 and not base_ok:
                    b.report["baseline_error"] = "生效模型的对照回测没有跑完，只与现有系统对比；详见日志"
                b.status = "已完成"
            except Exception as e:        # noqa: BLE001
                b.status, b.error = "失败", f"读取回测结果失败：{type(e).__name__}: {e}"
        else:
            lines = [x for x in log_tail(b.bt_no, 40).splitlines() if x.strip()]
            b.status, b.error = "失败", (lines[-1][:300] if lines else "回测异常退出，详见日志")
        db.commit()


def cancel(bid):
    p = _proc.get(bid)
    if p is None:
        return False
    _cancel.add(bid)
    try:
        os.killpg(os.getpgid(p.pid), signal.SIGTERM)
    except ProcessLookupError:
        pass
    return True


def recover(Session):
    with Session() as db:
        for b in db.scalars(select(ModelBacktest).where(ModelBacktest.status == "运行中")).all():
            b.status, b.error, b.finished_at = "失败", "服务重启，回测中断，请重新发起", datetime.now()
        db.commit()


def ensure_metrics(db, b):
    """早期的回测记录只有满足率：按输出目录补算评测指标并存回。"""
    rep = b.report or {}
    if b.status != "已完成" or rep.get("metrics") or not (bt_dir() / b.bt_no / "out" / "overall.csv").exists():
        return b
    try:
        b.report = {**rep, **metrics.report(bt_dir() / b.bt_no / "out", bt_dir() / b.bt_no / "out_base")}
        db.commit()
    except Exception:                 # noqa: BLE001  补算失败就按旧报表显示
        db.rollback()
    return b


def log_tail(bt_no, lines=200):
    p = bt_dir() / bt_no / "backtest.log"
    if not p.exists():
        return ""
    return "\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])


def remove(bt_no):
    shutil.rmtree(bt_dir() / bt_no, ignore_errors=True)
