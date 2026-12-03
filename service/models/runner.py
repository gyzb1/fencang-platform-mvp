"""
模型训练任务：在独立子进程里跑离线流水线（offline/pipeline.py --run-dir），同一时刻只跑一个。

  <RUNS_DIR>/<训练号>/
      input/warehouse_map.json   本次训练仓口径（plan.warehouse_map）
      input/offline.json         本次离线配置（按页面选的数据文件与时间窗口生成，见 datasets.py）
      bundle/                    产物包：模型三件套 + 训练用到的数据缓存，发布后线上直接加载
      backtest/ backtest_base/   回测输出：新模型 / 生效模型（同一份数据）
      logs/  progress.json  pipeline.log

服务重启时，未结束的训练标记为失败（子进程随服务一起结束）。
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import joblib
import pandas as pd
from sqlalchemy import func, select

from fencang_core.io.v4_cache import model_codes_from_features
from offline import windows as W
from offline.common import SIGNED_STEPS

from .. import settings
from ..db import ModelBacktest, ModelRun
from . import datasets, metrics

PIPELINE = settings.PROD / "offline" / "pipeline.py"
OFFLINE_JSON = settings.PROD / "config" / "offline.json"
SEED_WH = settings.PROD / "config" / "seed" / "warehouses.json"
CACHE_DIR = Path(os.environ.get("FENCANG_WORK_DIR", settings.PROD / "workspace")) / "cache"
DATA_STEPS = SIGNED_STEPS
STEP_LABELS = {"sales": "读取销售明细", "size": "尺码分布", "inventory": "库存", "actual_size": "实际尺码销量",
               "logistics": "物流与地区需求", "geo": "geo 因子", "train": "训练模型", "bundle": "打包产物",
               "backtest": "回测：新模型", "backtest_base": "回测：生效模型"}
# 各步参考用时（分钟），没有历史记录时用
EST_MIN = {"sales": 9, "size": 10, "inventory": 4, "actual_size": 5, "logistics": 4, "geo": 0, "train": 3,
           "bundle": 1, "backtest": 3, "backtest_base": 3}
INITIAL = {"kind": "v4", "version": "V4 初始模型", "dir": settings.MODEL_DIR}
datasets.CACHE_DIR, datasets.WORK_DIR = CACHE_DIR, CACHE_DIR.parent

_lock = threading.Lock()
_proc = {}            # run_id → Popen
_cancel = set()


# ---------------------------------------------------------------- 生效模型
def active_source(db):
    r = db.scalar(select(ModelRun).where(ModelRun.active.is_(True)))
    if r is None:
        return dict(INITIAL)
    return {"kind": "bundle", "version": r.run_no, "dir": settings.RUNS_DIR / r.run_no / "bundle", "run_id": r.id}


def slot_codes(model_dir):
    return model_codes_from_features(joblib.load(Path(model_dir) / "model_feat_cols.pkl"))


_initial_cache = {}


def initial_info(names):
    """V4 初始模型的信息：特征与训练口径、样本（V4 训练记录 training_record/ml_vs_stat_*.csv）。"""
    if "v" not in _initial_cache:
        d = Path(INITIAL["dir"])
        imp_p = d / "model_feature_importance.json"
        imp = json.loads(imp_p.read_text(encoding="utf-8")) if imp_p.exists() else None
        if imp and "gb" in imp and isinstance(imp["gb"], dict):
            imp = imp["gb"]
        m = pd.read_pickle(d / "warehouse_monthly.pkl")
        ym = (m["year"].astype(int) * 100 + m["month"].astype(int))
        train = {"feature_window": "2024-01 ~ 2024-12", "target_window": "2025-01 ~ 2025-12",
                 "trained_at": None, "samples": None, "mae": None,
                 "sample_rule": "成熟老款（首次入库距 2025-05-31 超过 365 天）、2024 与 2025 都有销量、且有库存记录的 SKU",
                 "validation": None, "gb_params": None, "importance_source": "随机森林（V4 训练时附带计算，非线上 GB 模型）"}
        val = sorted((d / "training_record").glob("ml_vs_stat_*.csv"))
        if val:
            v = pd.read_csv(val[-1], encoding="utf-8-sig")
            stamp = val[-1].stem.split("_")[-2]
            train.update(samples=int(len(v)), trained_at=f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}",
                         mae={"统计方法": float(v["stat_mae"].mean()), "GB": float(v["gb_mae"].mean())})
        _initial_cache["v"] = {"train": train, "imp": imp, "feat_cols": joblib.load(d / "model_feat_cols.pkl"),
                               "data_from": f"{ym.min() // 100}-{ym.min() % 100:02d}", "data_to": f"{ym.max() // 100}-{ym.max() % 100:02d}"}
    c = _initial_cache["v"]
    return {"train": c["train"], "features": feature_table(c["feat_cols"], c["imp"], names),
            "data_from": c["data_from"], "data_to": c["data_to"]}


# ---------------------------------------------------------------- 数据与窗口
def offline_defaults():
    return json.loads(OFFLINE_JSON.read_text(encoding="utf-8"))


def cache_cutoff():
    p = CACHE_DIR / "sales_month_coverage.csv"
    if not p.exists():
        return None
    return str(pd.read_csv(p, encoding="utf-8-sig")["月份"].max())


def last_durations():
    """最近一次成功训练里各步的用时（分钟），作预计用时。"""
    out = dict(EST_MIN)
    for d in sorted(settings.RUNS_DIR.glob("*/progress.json"))[-5:] if settings.RUNS_DIR.exists() else []:
        try:
            for s in json.loads(d.read_text(encoding="utf-8"))["steps"]:
                if s["returncode"] == 0:
                    out[s["step"]] = max(round(s["elapsed_sec"] / 60, 1), 0.1)
        except (OSError, ValueError, KeyError):
            continue
    return out


def estimate(steps, with_baseline):
    """要跑的数据步骤 + 训练、打包、回测 → 预计分钟数。"""
    d = last_durations()
    todo = list(steps) + ["geo", "train", "bundle", "backtest"] + (["backtest_base"] if with_baseline else [])
    return max(1, round(sum(d.get(s, 1) for s in todo)))


def window_text(options):
    """训练记录列表上显示的时间范围。"""
    w = (options or {}).get("windows")
    if w:
        ft = W.ym(w["feature_to"])
        return f'{W.text(ft - 11, ft)} → {W.text(W.ym(w["target_from"]), W.ym(w["target_to"]))}，测试 {W.text(W.ym(w["test_from"]), W.ym(w["test_to"]))}'
    if options and options.get("feature_year"):          # 旧记录
        return f'{options["feature_year"]} → {options["target_year"]}，测试 {options["backtest_from"]} ~ {options["backtest_to"]}'
    return ""


# ---------------------------------------------------------------- 发起 / 执行
def next_no(db):
    day = datetime.now().strftime("%Y%m%d")
    n = db.scalar(select(func.count()).select_from(ModelRun).where(ModelRun.run_no.like(f"M{day}%"))) or 0
    return f"M{day}-{n + 1:02d}"


def busy(db):
    return db.scalar(select(ModelRun).where(ModelRun.status == "运行中"))


def start(Session, user, options, plan, wh_map, baseline, note, off):
    """建训练记录并在后台执行。调用方已做完校验；off 为本次的离线配置（datasets.offline_config）。"""
    with _lock, Session() as db:
        if busy(db):
            raise RuntimeError("已有训练在进行，请等它结束后再发起")
        if db.scalar(select(ModelBacktest).where(ModelBacktest.status == "运行中")):
            raise RuntimeError("正在回测，回测结束后再训练（约几分钟）")
        r = ModelRun(run_no=next_no(db), status="运行中", created_by=user, note=note, options=options, plan=plan,
                     baseline={k: str(v) for k, v in baseline.items()} if baseline else {}, progress={})
        db.add(r)
        db.commit()
        rid, no = r.id, r.run_no
    run_dir = settings.RUNS_DIR / no
    (run_dir / "input").mkdir(parents=True, exist_ok=True)
    (run_dir / "input" / "warehouse_map.json").write_text(json.dumps(wh_map, ensure_ascii=False, indent=1), encoding="utf-8")
    (run_dir / "input" / "offline.json").write_text(json.dumps(off, ensure_ascii=False, indent=1), encoding="utf-8")
    threading.Thread(target=_execute, args=(Session, rid, run_dir, options, baseline), daemon=True,
                     name=f"train-{no}").start()
    return rid


def _execute(Session, rid, run_dir, options, baseline):
    steps = list(options["rebuild_steps"]) + ["geo", "train", "bundle", "backtest"] + (["backtest_base"] if baseline else [])
    cmd = [sys.executable, str(PIPELINE), "--run-dir", str(run_dir), "--steps", ",".join(steps)]
    if baseline:
        cmd += ["--baseline-model-dir", str(baseline["dir"])]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0",
           "FENCANG_RAW_DIR": str(settings.RAW_DIR), "FENCANG_WORK_DIR": str(CACHE_DIR.parent),
           "FENCANG_WAREHOUSE_MAP": str(run_dir / "input" / "warehouse_map.json"),
           "FENCANG_OFFLINE_CONFIG": str(run_dir / "input" / "offline.json")}
    with open(run_dir / "pipeline.log", "w", encoding="utf-8") as out:
        p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env, cwd=settings.PROD,
                             start_new_session=True)
        _proc[rid] = p
        while p.poll() is None:
            time.sleep(2)
            _sync_progress(Session, rid, run_dir)
    _proc.pop(rid, None)
    _sync_progress(Session, rid, run_dir)
    with Session() as db:
        r = db.get(ModelRun, rid)
        r.finished_at = datetime.now()
        if rid in _cancel:
            _cancel.discard(rid)
            r.status, r.error = "已取消", "已手动取消"
        elif p.returncode == 0:
            try:
                r.report = collect_report(run_dir, bool(baseline))
                r.status = "已完成"
            except Exception as e:        # noqa: BLE001
                r.status, r.error = "失败", f"读取回测结果失败：{type(e).__name__}: {e}"
        else:
            r.status, r.error = "失败", failure_text(run_dir)
        db.commit()


def _sync_progress(Session, rid, run_dir):
    p = run_dir / "progress.json"
    if not p.exists():
        return
    try:
        prog = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:            # 正在写入
        return
    with Session() as db:
        r = db.get(ModelRun, rid)
        r.progress = prog
        db.commit()


def failure_text(run_dir):
    try:
        prog = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
        bad = next(s for s in prog["steps"] if s["returncode"] != 0)
        lines = (run_dir / "logs" / f'{bad["step"]}.log').read_text(encoding="utf-8").strip().splitlines()
        tail = next((x for x in reversed(lines) if x.strip()), "")
        return f'「{STEP_LABELS.get(bad["step"], bad["step"])}」失败：{tail[:300]}'
    except (OSError, ValueError, StopIteration, KeyError):
        return "流水线异常退出，详见运行日志"


def cancel(rid):
    p = _proc.get(rid)
    if p is None:
        return False
    _cancel.add(rid)
    try:
        os.killpg(os.getpgid(p.pid), signal.SIGTERM)
    except ProcessLookupError:
        pass
    return True


def recover(Session):
    """服务启动时：上次没跑完的训练标记为失败。"""
    with Session() as db:
        for r in db.scalars(select(ModelRun).where(ModelRun.status == "运行中")).all():
            r.status, r.error, r.finished_at = "失败", "服务重启，训练中断，请重新发起", datetime.now()
        db.commit()


def log_tail(run_no, step=None, lines=80):
    run_dir = settings.RUNS_DIR / run_no
    p = run_dir / "logs" / f"{step}.log" if step else run_dir / "pipeline.log"
    if not p.exists():
        return ""
    return "\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])


def remove(run_no):
    shutil.rmtree(settings.RUNS_DIR / run_no, ignore_errors=True)


# ---------------------------------------------------------------- 结果
def _backtest(d, base=None):
    return metrics.report(d, base)


BASE_FEATURES = {"dalei_enc": ("大类", "品类编码"), "zhonglei_enc": ("中类", "品类编码"), "xiaolei_enc": ("小类", "品类编码"),
                 "sku_age": ("SKU 上市天数", "首次入库到目标期第 5 个月月底的天数"), "total_sales": ("特征期总销量", "最近 12 个月，件")}


def feature_table(feat_cols, importance, names):
    """特征列 → [{code, name, desc, importance}]，按模型输入顺序。"""
    out = []
    for c in feat_cols:
        if c in BASE_FEATURES:
            n, d = BASE_FEATURES[c]
        else:
            kind, code = c.split("_", 1)
            wh = names.get(int(code), code) if code.isdigit() else code
            n, d = {"ratio": (f"{wh}12 个月销量占比", "特征期该仓销量 ÷ 全部仓"),
                    "h1ratio": (f"{wh}前 6 个月销量占比", "特征期前半段"),
                    "h2ratio": (f"{wh}后 6 个月销量占比", "特征期后半段")}.get(kind, (c, ""))
        out.append({"code": c, "name": n, "desc": d, "importance": (importance or {}).get(c)})
    return out


def test_set(d):
    """回测（测试集）规模：SKU × 月、SKU 数、实际销量；只在现有系统可比的行上计指标。"""
    files = sorted((d / "明细").glob("*.csv"))
    if not files:
        return None
    df = pd.concat([pd.read_csv(f, encoding="utf-8-sig", usecols=["SKU", "仓", "实际销量", "现有系统分配"]).assign(月=f.stem)
                    for f in files], ignore_index=True)
    comp = df[df["现有系统分配"].notna()]
    return {"months": [f.stem for f in files], "sku_months": int(df.groupby(["SKU", "月"]).ngroups),
            "skus": int(df["SKU"].nunique()), "units": int(df["实际销量"].sum()),
            "comparable_sku_months": int(comp.groupby(["SKU", "月"]).ngroups), "comparable_units": int(comp["实际销量"].sum())}


def collect_report(run_dir, with_baseline):
    b = run_dir / "bundle"
    train = json.loads((b / "train_report.json").read_text(encoding="utf-8"))
    train["importance_source"] = "GB 模型（各仓子模型平均）"
    whmap = json.loads((b / "warehouse_map.json").read_text(encoding="utf-8"))
    names = {w["model_code"]: w["name"] for w in whmap["warehouses"]}
    train["warehouses"] = [names.get(int(c), str(c)) for c in train["warehouses"]]
    train["mae_by_wh"] = {names.get(int(c), c): v for c, v in train["mae_by_wh"].items()}
    cov = pd.read_csv(b / "sales_month_coverage.csv", encoding="utf-8-sig")
    if train.get("validation"):
        train["validation"]["mae_by_wh"] = {names.get(int(c), c): v for c, v in train["validation"]["mae_by_wh"].items()}
    imp_p = b / "model_feature_importance.json"
    feats = feature_table(joblib.load(b / "model_feat_cols.pkl"),
                          json.loads(imp_p.read_text(encoding="utf-8")) if imp_p.exists() else None, names)
    off = json.loads((b / "offline.json").read_text(encoding="utf-8"))
    win = W.normalize(off["windows"])
    rep = {"train": train, "slots": [{"name": w["name"], "merged": w.get("merged", [])} for w in whmap["warehouses"]],
           "features": feats, "test": test_set(run_dir / "backtest"), "backtest_months": off["windows"]["backtest_months"],
           "data_files": {"sales": off["sales_files"], "inventory": off["current_system_inventory_files"],
                          "snapshot": off["snapshot_inventory_file"], "freight": off["sf_fee_files"]},
           "derived": {"size_sku": W.text(*win["size_sku"]), "size_until": W.label(win["size_until"]),
                       "current_system_cutoff": win["current_system_cutoff"]},
           "data_from": str(cov["月份"].min()), "data_to": str(cov["月份"].max()),
           "snapshot_date": (b / "inventory_snapshot_date.txt").read_text(encoding="utf-8").strip(),
           "backtest": _backtest(run_dir / "backtest", run_dir / "backtest_base" if with_baseline else None)}
    return rep
