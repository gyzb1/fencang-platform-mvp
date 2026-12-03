"""
离线任务的目录约定。全部可用环境变量覆盖，部署时由运维按《部署说明》配置。

  FENCANG_RAW_DIR    原始数据（数据中心导出的 dw_temp.*.data 与业务表格），只读
  FENCANG_WORK_DIR   离线工作目录：cache/（从原始数据构建，可随时删除重建）、output/（回测报告等）
  FENCANG_OFFLINE_CONFIG  离线配置文件（缺省 config/offline.json；平台发起训练时每次生成一份，含本次的时间窗口）
  FENCANG_WAREHOUSE_MAP   训练仓口径（缺省 config/seed/warehouses.json；平台按当前仓库配置生成，见 offline/common.py）

RAW 默认 data/（只读），WORK 默认 workspace/；初始模型（V4 训练）在 models/initial/，只读。
"""
import json
import os
from pathlib import Path

PROD_ROOT = Path(__file__).resolve().parents[1]
INITIAL_MODEL_DIR = PROD_ROOT / "models" / "initial"

RAW_DIR = Path(os.environ.get("FENCANG_RAW_DIR", PROD_ROOT / "data"))
WORK_DIR = Path(os.environ.get("FENCANG_WORK_DIR", PROD_ROOT / "workspace"))
CACHE_DIR = WORK_DIR / "cache"
OUTPUT_DIR = WORK_DIR / "output"

CONFIG_DIR = PROD_ROOT / "config"
OFFLINE_CONFIG = Path(os.environ.get("FENCANG_OFFLINE_CONFIG", CONFIG_DIR / "offline.json"))
ML_WEIGHT_GRID = CONFIG_DIR / "model" / "ml_weight_grid.csv"


def offline_config():
    return json.loads(OFFLINE_CONFIG.read_text(encoding="utf-8"))


def raw(name):
    return RAW_DIR / name
