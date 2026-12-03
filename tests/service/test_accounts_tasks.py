#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
登录 / 权限 / 计算记录测试（临时库）。

  ./venv/bin/python tests/service/test_accounts_tasks.py

最后一个用例会加载真实模型产物并计算一单（约 30 秒）。
"""
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))
sys.path.insert(0, str(Path(__file__).parent))

from fastapi.testclient import TestClient            # noqa: E402

from service.app import create_app                    # noqa: E402
from test_config_api import NEW_PWD, TEST_PWD, client, ok  # noqa: E402

GOLDEN = PROD / "tests" / "golden" / "inputs" / "20260917-135753-e90a4b"


def test_login_and_permissions():
    tmp = tempfile.mkdtemp()
    os.environ["FENCANG_ADMIN_PASSWORD"] = TEST_PWD
    c = TestClient(create_app(f"sqlite:///{tmp}/t.db", preload_engine=False, import_history=False))
    assert c.get("/api/v1/config/draft").status_code == 401
    assert c.post("/api/v1/auth/login", json={"username": "moguolong", "password": "wrong"}).status_code == 401
    me = ok(c.post("/api/v1/auth/login", json={"username": "moguolong", "password": TEST_PWD}))
    assert me["must_change"] and "admin" in me["menus"]
    assert c.get("/api/v1/config/draft").status_code == 403          # 未改初始密码
    assert c.post("/api/v1/auth/password", json={"old_password": TEST_PWD, "new_password": "short"}).status_code == 422
    ok(c.post("/api/v1/auth/password", json={"old_password": TEST_PWD, "new_password": NEW_PWD}))
    ok(c.get("/api/v1/config/draft"))

    # 管理员建只读账号 + 自定义角色
    reader_password = "Reader1-" + secrets.token_urlsafe(16)
    ok(c.post("/api/v1/admin/users", json={"username": "reader", "display_name": "只读员", "role": "只读",
                                            "password": reader_password}))
    ok(c.put("/api/v1/admin/roles/仓库专员", json={"name": "仓库专员", "menus": ["config"], "perms": ["emergency"]}))
    assert c.put("/api/v1/admin/roles/管理员", json={"name": "管理员", "menus": [], "perms": []}).status_code == 422
    roles = {r["name"]: r for r in ok(c.get("/api/v1/admin/roles"))}
    assert roles["只读"]["users"] == 1 and "仓库专员" in roles

    r = TestClient(c.app)
    ok(r.post("/api/v1/auth/login", json={"username": "reader", "password": reader_password}))
    ok(r.post("/api/v1/auth/password", json={"old_password": reader_password,
                                            "new_password": "Reader2-" + secrets.token_urlsafe(16)}))
    me = ok(r.get("/api/v1/auth/me"))
    assert me["menus"] == ["dashboard", "tasks", "model", "history"] and me["perms"] == []
    assert r.get("/api/v1/config/draft").status_code == 403          # 没有配置菜单
    assert r.get("/api/v1/admin/users").status_code == 403
    ok(r.get("/api/v1/config/versions"))
    ok(r.get("/api/v1/dashboard"))
    # 停用后立即失效
    uid = next(u["id"] for u in ok(c.get("/api/v1/admin/users")) if u["username"] == "reader")
    ok(c.put(f"/api/v1/admin/users/{uid}", json={"username": "reader", "display_name": "只读员", "role": "只读",
                                                   "active": False}))
    assert r.get("/api/v1/auth/me").status_code == 401
    # 不能停用最后一个管理员（自己）
    assert c.put("/api/v1/admin/users/1", json={"username": "moguolong", "display_name": "管理员", "role": "只读"}).status_code == 422


def test_history_import():
    from service.tasks import store
    from service.db import make_engine, make_session_factory
    from service import settings
    tmp = tempfile.mkdtemp()
    S = make_session_factory(make_engine(f"sqlite:///{tmp}/h.db"))
    n = store.import_history(S, settings.HISTORY_DIR)
    assert n == 17 and store.import_history(S, settings.HISTORY_DIR) == 0
    from service.db import Task
    with S() as db:
        t = db.query(Task).filter(Task.task_no == "H20260917-135753-e90a4b").one()
        assert t.stats["units"] == 37830 and t.stats["skus"] == 10 and t.stats["batches"] == 14
        assert len(store.to_xlsx(t)) > 1000


def test_upload_compute_compare():
    c = client()
    f = next(p for p in GOLDEN.iterdir() if p.name.startswith("upload."))
    tid = ok(c.post("/api/v1/tasks", files={"file": ("F260086.csv", f.read_bytes(), "text/csv")},
                    data={"options": '{"supplier_force_keys": ["guangxi"]}'}))["id"]
    for _ in range(120):
        t = ok(c.get(f"/api/v1/tasks/{tid}"))
        if t["status"] != "计算中":
            break
        time.sleep(1)
    assert t["status"] == "已完成", t["error"]
    assert t["stats"]["units"] == 37830 and t["config_version"] == "1"
    cmp = ok(c.get(f"/api/v1/tasks/{tid}/compare"))
    assert cmp["comparable_units"] > 0 and sum(cmp["model"].values()) == cmp["comparable_units"]
    assert sum(cmp["current"].values()) == cmp["comparable_units"]
    x = c.get(f"/api/v1/tasks/{tid}/download")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    d = ok(c.get("/api/v1/dashboard"))
    assert d["totals"]["units"] == 37830 and d["totals"]["skus"] == 10

    # 切换为兜底比例后再算同一单：每批都标明兜底比例，总量与守恒不变
    ok(c.post("/api/v1/config/emergency/fallback", json={"on": True, "reason": "测试：模型异常"}))
    tid = ok(c.post("/api/v1/tasks", files={"file": ("F260086.csv", f.read_bytes(), "text/csv")},
                    data={"options": '{"supplier_force_keys": ["guangxi"]}'}))["id"]
    for _ in range(120):
        t = ok(c.get(f"/api/v1/tasks/{tid}"))
        if t["status"] != "计算中":
            break
        time.sleep(1)
    assert t["status"] == "已完成", t["error"]
    s = t["stats"]
    assert s["units"] == 37830 and s["checks_ok"] and t["config_version"] == "2"
    assert s["ratio_fallback_batches"] == s["batches"] and s["degraded_batches"] == 0
    assert all(b["比例来源"].startswith("应急切换") for b in t["result"]["sku_summary"])


if __name__ == "__main__":
    for name, fn in [(k, v) for k, v in dict(globals()).items() if k.startswith("test_")]:
        fn()
        print(f"✓ {name}")
