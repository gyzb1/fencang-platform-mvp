#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
离线流水线单一入口：原始数据 → 缓存 → 训练 → 回测。取代 V4 的 run_all.sh + run_v2_pipeline.py。

  ./venv/bin/python offline/pipeline.py                   # 全部步骤
  ./venv/bin/python offline/pipeline.py --from train      # 从某步继续（前面的缓存已就绪）
  ./venv/bin/python offline/pipeline.py --only backtest   # 只跑某步
  ./venv/bin/python offline/pipeline.py --list            # 列出步骤

平台发起的训练（--run-dir，由 service/models/runner.py 调用）：
  · 模型训练到 <run>/bundle/，并把训练用到的数据缓存一起复制进去，成为不可变的产物包（发布后线上直接加载它）；
  · 回测读产物包，写到 <run>/backtest/；给了 --baseline-model-dir 时再用「生效模型 × 同一份数据」回测一次，
    写到 <run>/backtest_base/，两者可直接对比；
  · 每步开始 / 结束都刷新 <run>/progress.json，页面据此显示进度；
  · 平台用 --steps 指定要跑的步骤：只重建输入变了的数据步骤（见下），不跑「回测用实际尺码销量」（平台不读它）。
每个数据步骤（sales / size / inventory / logistics）的输入签名（仓口径、文件、时间窗口，见 common.step_signatures）
记在 <cache>/data_signature.json：该步开始前删掉它的签名、成功后写入。平台据此只重建输入变了的步骤。

每步在独立子进程里跑（大文件扫描结束即释放内存），任一步失败立即停止并返回非 0。
日志与运行摘要写到 <WORK_DIR>/logs/pipeline_<时间>/。

不在流水线里的（研究性质，留在 V4）：geo 去偏差因子重建、geo 双口径回测、各类实验与诊断。
geo 因子沿用冻结版本 config/model/geo_debias_factors.pkl（geo 默认关闭）。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PROD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROD))

from offline import settings     # noqa: E402
from offline.common import SIGNED_STEPS, step_signatures     # noqa: E402

PY = sys.executable
OFF = PROD / "offline"

# (名称, 说明, 命令) —— 顺序即依赖顺序
STEPS = [
    ("sales", "月度销量主数据（扫描全部销售明细，含月份重叠检查）",
     [OFF / "ingest" / "sales_monthly.py"]),
    ("size", "尺码分布（SKU 级 + 品类级）",
     [OFF / "build" / "size_dist.py", "all"]),
    ("inventory", "库存：现有系统代理 + 当前库存快照",
     [OFF / "build" / "inventory.py", "all"]),
    ("actual_size", "回测用实际尺码销量",
     [OFF / "build" / "actual_size_sales.py"]),
    ("logistics", "顺丰 lane → 地区需求 + 跨仓溢价",
     [OFF / "build" / "logistics.py", "all"]),
    ("geo", "geo 因子（复制冻结版本）", None),
    ("train", "训练 GB 模型",
     [OFF / "train" / "train_gb.py"]),
    ("backtest", "月度回测（正式口径）", "backtest"),
]
DATA_STEPS = ["sales", "size", "inventory", "actual_size", "logistics"]
# 平台训练：train 之后打包，回测读产物包；可选与生效模型对照
RUN_STEPS = [s for s in STEPS[:-1] if s[0] != "actual_size"] + [
    ("bundle", "打包模型产物（模型 + 训练用到的数据缓存）", "bundle"),
    ("backtest", "月度回测：新模型", "backtest"),
    ("backtest_base", "月度回测：当前生效模型（同一份数据，用于对比）", "backtest_base"),
]
NAMES = [s[0] for s in RUN_STEPS]
# 产物包里从数据缓存复制的文件（线上加载 + 回测都要）
BUNDLE_DATA = ["warehouse_monthly.pkl", "sku_size_dist.pkl", "size_wh_dist.csv", "geo_debias_factors.pkl",
               "inventory_current_snapshot.pkl", "inventory_snapshot_date.txt", "inventory_wh_avg.pkl",
               "wh_cross_premium.pkl", "sales_month_coverage.csv"]
WH_MAP = "warehouse_map.json"
DATA_MARK = "data_signature.json"


def read_marks():
    p = settings.CACHE_DIR / DATA_MARK
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d.get("steps", {}) if d.get("version") == 2 else {}


def mark_step(name, sig):
    """记录（sig=None 时删除）某个数据步骤的输入签名。"""
    marks = read_marks()
    if sig is None:
        marks.pop(name, None)
    else:
        marks[name] = sig
    settings.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (settings.CACHE_DIR / DATA_MARK).write_text(json.dumps({"version": 2, "steps": marks}, ensure_ascii=False),
                                                encoding="utf-8")


def wh_map_path():
    return Path(os.environ.get("FENCANG_WAREHOUSE_MAP") or settings.CONFIG_DIR / "seed" / "warehouses.json")


def make_bundle(run_dir):
    b = run_dir / "bundle"
    for f in BUNDLE_DATA:
        src = settings.CACHE_DIR / f
        if not src.exists():
            raise FileNotFoundError(f"数据缓存缺少 {f}，请勾选重建数据后重新训练")
        shutil.copy2(src, b / f)
    shutil.copy2(settings.ML_WEIGHT_GRID, b / "ml_weight_grid.csv")
    shutil.copy2(wh_map_path(), b / WH_MAP)
    shutil.copy2(settings.OFFLINE_CONFIG, b / "offline.json")


def run_step(name, cmd, log_dir, run_dir=None, baseline=None):
    if cmd is None:     # geo：复制冻结因子表
        settings.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(settings.CONFIG_DIR / "model" / "geo_debias_factors.pkl",
                     settings.CACHE_DIR / "geo_debias_factors.pkl")
        return 0
    if cmd == "bundle":
        try:
            make_bundle(run_dir)
        except Exception as e:           # noqa: BLE001 —— 写进日志，页面可见
            (log_dir / f"{name}.log").write_text(f"{type(e).__name__}: {e}\n", encoding="utf-8")
            return 1
        return 0
    months = settings.offline_config()["windows"]["backtest_months"]
    if cmd == "backtest" and run_dir:
        b = run_dir / "bundle"
        cmd = [OFF / "evaluate" / "backtest.py", "--months", months, "--data-dir", b, "--out", run_dir / "backtest"]
    elif cmd == "backtest_base":
        cmd = [OFF / "evaluate" / "backtest.py", "--months", months, "--data-dir", run_dir / "bundle",
               "--model-dir", baseline, "--out", run_dir / "backtest_base"]
    elif cmd == "backtest":
        cmd = [OFF / "evaluate" / "backtest.py", "--months", months,
               "--out", settings.OUTPUT_DIR / f"回测_{log_dir.name.split('_', 1)[1]}"]
    elif name == "train" and run_dir:
        cmd = [*cmd, "--out-dir", run_dir / "bundle"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0"}
    with open(log_dir / f"{name}.log", "w", encoding="utf-8") as f:
        p = subprocess.run([PY, *[str(c) for c in cmd]], stdout=f, stderr=subprocess.STDOUT,
                           env=env, cwd=PROD)
    return p.returncode


def main():
    ap = argparse.ArgumentParser(description="离线流水线")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--from", dest="start", choices=NAMES)
    g.add_argument("--only", choices=NAMES)
    g.add_argument("--steps", help="逗号分隔的步骤列表，按流水线顺序执行（平台训练用）")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--run-dir", help="平台训练目录（见文件头说明）")
    ap.add_argument("--baseline-model-dir", help="对照用的生效模型目录（需 --run-dir）")
    args = ap.parse_args()
    steps = RUN_STEPS if args.run_dir else STEPS
    if not (args.run_dir and args.baseline_model_dir):
        steps = [s for s in steps if s[0] != "backtest_base"]
    names = [s[0] for s in steps]
    if args.list:
        for n, desc, _ in steps:
            print(f"  {n:14s} {desc}")
        return 0

    todo = steps
    if args.only:
        todo = [s for s in steps if s[0] == args.only]
    elif args.start:
        todo = steps[names.index(args.start):]
    elif args.steps:
        want = [x.strip() for x in args.steps.split(",") if x.strip()]
        bad = [x for x in want if x not in names]
        if bad:
            raise SystemExit(f"未知步骤：{bad}，可选 {names}")
        todo = [s for s in steps if s[0] in want]

    run_dir = Path(args.run_dir) if args.run_dir else None
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    if run_dir:
        log_dir = run_dir / "logs"
        (run_dir / "bundle").mkdir(parents=True, exist_ok=True)
    else:
        log_dir = settings.WORK_DIR / "logs" / f"pipeline_{ts}"
    log_dir.mkdir(parents=True, exist_ok=True)
    print(f"原始数据 {settings.RAW_DIR}\n工作目录 {settings.WORK_DIR}\n日志     {log_dir}")
    summary = {"started": ts, "raw_dir": str(settings.RAW_DIR), "work_dir": str(settings.WORK_DIR),
               "plan": [{"step": n, "desc": d} for n, d, _ in todo], "steps": [], "current": None}

    def progress():
        if run_dir:
            (run_dir / "progress.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    t_all = time.time()
    rc = 0
    for name, desc, cmd in todo:
        t = time.time()
        summary["current"] = {"step": name, "started": datetime.now().isoformat(timespec="seconds")}
        progress()
        print(f"[{datetime.now():%H:%M:%S}] ▶ {name}  {desc}", flush=True)
        if name in SIGNED_STEPS:
            mark_step(name, None)              # 重建中：旧签名作废，失败了也不会被误当成可复用
        rc = run_step(name, cmd, log_dir, run_dir, args.baseline_model_dir)
        el = round(time.time() - t, 1)
        summary["steps"].append({"step": name, "returncode": rc, "elapsed_sec": el})
        summary["current"] = None
        if rc != 0:
            print(f"[{datetime.now():%H:%M:%S}] ✗ {name} 失败（退出码 {rc}），详见 {log_dir / (name + '.log')}")
            break
        print(f"[{datetime.now():%H:%M:%S}] ✓ {name}  {el}s", flush=True)
        if name in SIGNED_STEPS:
            mark_step(name, step_signatures(settings.offline_config(),
                                            json.loads(wh_map_path().read_text(encoding="utf-8"))["warehouses"],
                                            settings.RAW_DIR)[name])
        progress()
    summary["ok"] = rc == 0
    summary["elapsed_sec"] = round(time.time() - t_all, 1)
    (log_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    progress()
    print(("全部完成" if rc == 0 else "未完成") + f"，用时 {summary['elapsed_sec']}s")
    return rc


if __name__ == "__main__":
    sys.exit(main())
