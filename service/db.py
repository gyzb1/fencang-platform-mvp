"""数据库：表结构与会话。开发用 SQLite，生产用 PostgreSQL（同一套 SQLAlchemy 模型）。"""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, LargeBinary, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from . import settings


class Base(DeclarativeBase):
    pass


class ConfigVersion(Base):
    """已发布的配置快照，不可修改。计算任务记录用的是哪个版本。"""
    __tablename__ = "config_version"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    author: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16), default="发布")      # 发布 | 应急 | 初始化
    snapshot: Mapped[dict] = mapped_column(JSON)
    changes: Mapped[list] = mapped_column(JSON, default=list)


class ConfigDraft(Base):
    """唯一一份草稿：所有编辑先落在这里，发布时生成新版本。"""
    __tablename__ = "config_draft"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    base_version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_by: Mapped[str] = mapped_column(String(64), default="")


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    user: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class Role(Base):
    """角色：能看哪些菜单、能做哪些操作。由管理员在平台上配置。"""
    __tablename__ = "role"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    menus: Mapped[list] = mapped_column(JSON, default=list)          # 见 auth.MENUS
    perms: Mapped[list] = mapped_column(JSON, default=list)          # 见 auth.PERMS
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)    # 内置「管理员」不可删、不可降权
    note: Mapped[str] = mapped_column(Text, default="")


class User(Base):
    __tablename__ = "user_account"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True)
    display_name: Mapped[str] = mapped_column(String(32))
    pwd_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change: Mapped[bool] = mapped_column(Boolean, default=True)  # 首次登录 / 管理员重置后须改密码
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_login: Mapped[datetime] = mapped_column(DateTime, nullable=True)


class LoginSession(Base):
    __tablename__ = "login_session"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Task(Base):
    """一次分仓计算（上传 / 海鼎接口 / 历史导入）。结果与计算时的配置版本、模型版本一起保存，供复盘。"""
    __tablename__ = "calc_task"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_no: Mapped[str] = mapped_column(String(32), unique=True)
    source: Mapped[str] = mapped_column(String(16))                    # 上传 | 海鼎 | 历史导入
    status: Mapped[str] = mapped_column(String(16))                    # 计算中 | 已完成 | 失败
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(32), default="")
    filename: Mapped[str] = mapped_column(String(200), default="")
    order_nos: Mapped[list] = mapped_column(JSON, default=list)
    config_version: Mapped[str] = mapped_column(String(32), default="")
    model_version: Mapped[str] = mapped_column(String(64), default="")
    options: Mapped[dict] = mapped_column(JSON, default=dict)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)            # 列表 / 大盘用的汇总
    result: Mapped[dict] = mapped_column(JSON, nullable=True)          # 订单汇总、SCCP、逐批结果
    upload: Mapped[bytes] = mapped_column(LargeBinary, nullable=True)  # 原始上传文件，可原样复算
    error: Mapped[str] = mapped_column(Text, default="")


class ModelRun(Base):
    """一次模型训练 + 回测验证。完成后产物包不可变；发布 = 把它设为线上生效模型（同一时刻只有一个）。"""
    __tablename__ = "model_run"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_no: Mapped[str] = mapped_column(String(32), unique=True)
    status: Mapped[str] = mapped_column(String(16))                    # 运行中 | 已完成 | 失败 | 已取消
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(32), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    options: Mapped[dict] = mapped_column(JSON, default=dict)          # 时间窗口、是否重建数据、销售文件
    plan: Mapped[list] = mapped_column(JSON, default=list)             # 各仓训练口径
    baseline: Mapped[dict] = mapped_column(JSON, default=dict)         # 对照的生效模型
    progress: Mapped[dict] = mapped_column(JSON, default=dict)         # 流水线各步状态
    report: Mapped[dict] = mapped_column(JSON, nullable=True)          # 训练报告 + 回测指标
    error: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=False)       # 线上生效
    published_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    published_by: Mapped[str] = mapped_column(String(32), default="")


class ModelBacktest(Base):
    """单独发起的一次回测：某个模型 × 某份数据 × 若干月份，与现有系统对比。不影响线上。"""
    __tablename__ = "model_backtest"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bt_no: Mapped[str] = mapped_column(String(32), unique=True)
    status: Mapped[str] = mapped_column(String(16))                    # 运行中 | 已完成 | 失败 | 已取消
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(32), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[dict] = mapped_column(JSON, default=dict)            # {key: initial | run:<id>, version}
    options: Mapped[dict] = mapped_column(JSON, default=dict)          # {source, source_label, from, to}
    progress: Mapped[dict] = mapped_column(JSON, default=dict)         # {done, total, current, loaded}
    report: Mapped[dict] = mapped_column(JSON, nullable=True)          # 回测指标（同训练报告里的 backtest）
    error: Mapped[str] = mapped_column(Text, default="")


class ApiClient(Base):
    """调用我们的外部系统。kind=api：AppKey + 签名调用开放接口；kind=mcp：Bearer 令牌调用 MCP 服务。

    api 的签名密钥不入库：由服务端主密钥与 AppKey、密钥版本派生（见 integration/security.py），重置即版本 +1。
    mcp 的令牌只存哈希。
    """
    __tablename__ = "api_client"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))                        # api | mcp
    name: Mapped[str] = mapped_column(String(64))
    app_key: Mapped[str] = mapped_column(String(64), unique=True)
    secret_version: Mapped[int] = mapped_column(Integer, default=1)
    token_hash: Mapped[str] = mapped_column(String(64), default="")
    scopes: Mapped[list] = mapped_column(JSON, default=list)            # api：submit / query；mcp：可用的工具
    ip_allowlist: Mapped[list] = mapped_column(JSON, default=list)      # 空 = 不限
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_used_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)


class ApiRequest(Base):
    """开放接口的幂等记录：调用方 + request_id → 计算任务。"""
    __tablename__ = "api_request"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[int] = mapped_column(Integer)
    callback_tag: Mapped[str] = mapped_column(String(200), default="")
    push_status: Mapped[str] = mapped_column(String(16), default="")     # 空 | 待推送 | 已推送 | 推送失败 | 未配置
    push_attempts: Mapped[int] = mapped_column(Integer, default=0)
    push_error: Mapped[str] = mapped_column(Text, default="")
    pushed_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class ExternalEndpoint(Base):
    """我们调用的外部接口（如推送结果给海鼎）。密钥不入库，只记环境变量名。"""
    __tablename__ = "external_endpoint"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(200), default="")
    url: Mapped[str] = mapped_column(String(500), default="")
    method: Mapped[str] = mapped_column(String(8), default="POST")
    auth_type: Mapped[str] = mapped_column(String(16), default="none")  # none | bearer | header
    auth_header: Mapped[str] = mapped_column(String(64), default="")
    secret_env: Mapped[str] = mapped_column(String(64), default="")
    timeout_sec: Mapped[int] = mapped_column(Integer, default=15)
    retries: Mapped[int] = mapped_column(Integer, default=3)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    wired: Mapped[bool] = mapped_column(Boolean, default=False)         # 平台流程里已经在用
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[str] = mapped_column(String(32), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class ApiCallLog(Base):
    """接口调用日志：入站（开放接口）、出站（外部接口）、MCP。"""
    __tablename__ = "api_call_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    direction: Mapped[str] = mapped_column(String(8))                   # 入站 | 出站 | MCP
    party: Mapped[str] = mapped_column(String(64), default="")          # 调用方 / 外部接口名
    action: Mapped[str] = mapped_column(String(120), default="")        # 方法 + 路径，或 MCP 工具名
    status: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    ip: Mapped[str] = mapped_column(String(64), default="")
    ref: Mapped[str] = mapped_column(String(64), default="")            # request_id / 任务号
    error: Mapped[str] = mapped_column(Text, default="")


class Setting(Base):
    """杂项设置（键值），如 MCP 服务开关、MCP 工具开关。"""
    __tablename__ = "setting"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)


def make_engine(url=None):
    url = url or settings.DATABASE_URL
    kw = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {"pool_pre_ping": True}
    return create_engine(url, **kw)


def make_session_factory(engine):
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)
