"""
线上服务设置。全部来自环境变量，缺省值是本机开发用的路径。

  FENCANG_DATABASE_URL   数据库；缺省 SQLite 文件（开发用），生产用 PostgreSQL：
                         postgresql+psycopg://用户:密码@主机:5432/fencang
  FENCANG_MODEL_DIR      初始模型目录（models/initial，V4 训练的模型；平台训练的模型在 FENCANG_RUNS_DIR 下）
  FENCANG_DATA_DIR       业务表格目录（起分量表等，缺省 data/，与原始数据同目录）
  FENCANG_LANE_BASE      覆盖变更基期发货（config/model/lane_base.json）
  FENCANG_HISTORY_DIR    V4 工具的计算记录（data/v4_order_history），首次启动时导入为历史任务
  FENCANG_RAW_DIR        原始数据目录（模型训练读它，与离线流水线同一变量）
  FENCANG_RUNS_DIR       平台发起的模型训练目录（每次一个子目录，含产物包；发布过的不可删除）
  FENCANG_ADMIN_PASSWORD 初始管理员（账号 moguolong）密码；未设置时生成随机密码并保存到 initial_admin.txt
  FENCANG_SECRET_KEY     对外接口签名密钥的主密钥（不设则在库旁生成 secret.key；更换后所有调用方密钥失效）
"""
import os
from pathlib import Path

PROD = Path(__file__).resolve().parents[1]

DATABASE_URL = os.environ.get("FENCANG_DATABASE_URL", f"sqlite:///{PROD / 'workspace' / 'platform.db'}")
MODEL_DIR = Path(os.environ.get("FENCANG_MODEL_DIR", PROD / "models" / "initial"))
DATA_DIR = Path(os.environ.get("FENCANG_DATA_DIR", PROD / "data"))
LANE_BASE = Path(os.environ.get("FENCANG_LANE_BASE", PROD / "config" / "model" / "lane_base.json"))
WEB_DIST = PROD / "web" / "dist"
RAW_DIR = Path(os.environ.get("FENCANG_RAW_DIR", PROD / "data"))
RUNS_DIR = Path(os.environ.get("FENCANG_RUNS_DIR", PROD / "workspace" / "model_runs"))
HISTORY_DIR = Path(os.environ.get("FENCANG_HISTORY_DIR", PROD / "data" / "v4_order_history"))   # V4 工具的计算记录（一次性导入）
