"""
分仓平台服务入口。

  ./venv/bin/python -m uvicorn service.app:create_app --factory --app-dir 生产 --port 8100

页面（web/dist）与接口同一端口提供；开发时前端用 vite 代理到这里。
"""
import json
import logging
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth, settings
from .api import accounts as accounts_api
from .api import config as config_api
from .api import integration as integration_api
from .api import models as models_api
from .api import tasks as tasks_api
from .config_center import store
from .config_center.seed_import import build_initial
from .db import make_engine, make_session_factory
from .integration import outbound
from .integration.security import Keys
from .models import backtests as model_backtests
from .models import runner as model_runner
from .tasks import store as task_store
from .tasks.engine import ENGINE

log = logging.getLogger("fencang")


def create_app(database_url=None, preload_engine=True, import_history=True):
    app = FastAPI(title="智能分仓平台", version="0.2")
    Session = make_session_factory(make_engine(database_url))
    lane = json.loads(settings.LANE_BASE.read_text(encoding="utf-8")) if settings.LANE_BASE.exists() else None

    with Session() as db:
        store.ensure_initialized(db, lambda: build_initial(settings.DATA_DIR))
        # 初始密码文件放在库旁边：临时库（测试）不会覆盖正式库的文件
        url = database_url or settings.DATABASE_URL
        where = Path(url.split("sqlite:///", 1)[1]).parent if url.startswith("sqlite:///") else settings.PROD / "workspace"
        path = auth.bootstrap(db, where)
        outbound.ensure_builtin(db)
        if path:
            log.warning("初始管理员密码文件：%s", path)
    keys = Keys(where)
    if outbound.push_result not in task_store.on_done:
        task_store.on_done.append(outbound.push_result)
    if import_history:
        n = task_store.import_history(Session, settings.HISTORY_DIR)
        if n:
            log.warning("已导入 %d 条历史计算记录", n)
    n = task_store.refresh_stats(Session)
    if n:
        log.warning("已按新口径重算 %d 条计算记录的汇总", n)
    model_runner.recover(Session)
    model_backtests.recover(Session)

    def active_model():
        with Session() as db:
            return model_runner.active_source(db)
    ENGINE.source_fn = active_model
    ENGINE.reset()
    if preload_engine:
        # 后台预加载模型产物，第一单计算不用等
        threading.Thread(target=ENGINE.load, daemon=True, name="engine-preload").start()

    def get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    current = auth.make_current_user(get_db)

    def model_whs():
        """当前生效模型的口径仓（按仓码对到配置里的仓名）。"""
        with Session() as db:
            whs = store.latest(db).snapshot["warehouses"]
            src = model_runner.active_source(db)
        by_code = {w["model_code"]: w["name"] for w in whs}
        return [by_code.get(c, str(c)) for c in model_runner.slot_codes(src["dir"])]

    def ctx(db=Depends(get_db)):
        return {"db": db, "lane": lane, "model_whs": model_whs}

    def name_of(dep):
        def f(me=Depends(dep)):
            return me["name"]
        return f

    app.dependency_overrides[config_api.get_ctx] = ctx
    app.dependency_overrides[config_api.viewer] = name_of(auth.require(current, menu="config"))
    app.dependency_overrides[config_api.current_user] = name_of(auth.require(current, menu="config", perm="config_edit"))
    app.dependency_overrides[config_api.emergency_user] = name_of(auth.require(current, menu="config", perm="emergency"))
    app.dependency_overrides[config_api.history_viewer] = name_of(auth.require(current, menu="history"))
    app.include_router(config_api.router)
    app.include_router(accounts_api.build(get_db, current))
    app.include_router(tasks_api.build(get_db, current, Session))
    app.include_router(models_api.build(get_db, current, Session))
    app.include_router(integration_api.build(get_db, current, Session, keys))

    @app.exception_handler(ValueError)
    def value_error(_: Request, e: ValueError):
        return JSONResponse(status_code=422, content={"detail": str(e)})

    if settings.WEB_DIST.exists():
        app.mount("/assets", StaticFiles(directory=settings.WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            return FileResponse(settings.WEB_DIST / "index.html")
    return app
