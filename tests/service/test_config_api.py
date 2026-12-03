#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配置中心接口测试：用临时 SQLite 库走一遍「新建吴江 → 设状态 → 覆盖变更 → 预览 → 发布 → 应急暂停」。

  ./venv/bin/python tests/service/test_config_api.py
"""
import os
import secrets
import sys
import tempfile
from pathlib import Path

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from fastapi.testclient import TestClient   # noqa: E402

from service.app import create_app           # noqa: E402

H = {}                     # 身份走登录 Cookie（TestClient 自动携带）
B = "/api/v1/config"
TEST_PWD = "Test1-" + secrets.token_urlsafe(16)
NEW_PWD = "Test2-" + secrets.token_urlsafe(16)


def client():
    """临时库 + 登录好的管理员（已改过初始密码）。"""
    tmp = tempfile.mkdtemp()
    os.environ["FENCANG_ADMIN_PASSWORD"] = TEST_PWD
    c = TestClient(create_app(f"sqlite:///{tmp}/t.db", preload_engine=False, import_history=False))
    ok(c.post("/api/v1/auth/login", json={"username": "moguolong", "password": TEST_PWD}))
    ok(c.post("/api/v1/auth/password", json={"old_password": TEST_PWD, "new_password": NEW_PWD}))
    return c


def ok(r):
    assert r.status_code < 300, (r.status_code, r.text)
    return r.json()


def test_flow():
    c = client()
    d = ok(c.get(f"{B}/draft"))
    assert d["pending"] == [] and not d["validation"]["errors"], d["validation"]
    names = [w["name"] for w in d["snapshot"]["warehouses"]]
    assert names == ["嘉定", "奉贤", "荆门", "天津", "南宁"]
    meta = ok(c.get(f"{B}/meta"))
    assert meta["model_warehouses"] == ["嘉定", "奉贤", "荆门", "天津", "南宁"] or set(meta["model_warehouses"]) == set(names)

    # 没有依据 → 拒绝
    wj = {"name": "吴江", "model_code": 9044, "receive_code": 9044, "order_col": "吴江电商仓A00000A",
          "sccp_name": "电商吴江仓", "group": "上海", "size_profile": "奉贤", "basis": ""}
    assert c.put(f"{B}/draft/warehouses/吴江", json=wj, headers=H).status_code == 422
    wj["basis"] = "测试：奉贤迁吴江"
    ok(c.put(f"{B}/draft/warehouses/吴江", json=wj, headers=H))
    # 新建的仓处于筹备、不参与分仓：缺订单列暂不报错
    d = ok(c.get(f"{B}/draft"))
    assert next(w for w in d["snapshot"]["warehouses"] if w["name"] == "吴江")["initial_status"] == "筹备"
    assert not any("订单汇总仓列" in e for e in d["validation"]["errors"])
    pv = ok(c.get(f"{B}/preview", params={"on": "2026-01-01"}))
    assert next(w for w in pv["warehouses"] if w["name"] == "吴江")["status"] == "筹备"

    fx = next(w for w in d["snapshot"]["warehouses"] if w["name"] == "奉贤")
    ok(c.put(f"{B}/draft/warehouses/奉贤", json={**fx, "successor": "吴江", "basis": "奉贤由吴江承接"}, headers=H))
    for wh, st, eff in (("吴江", "爬坡", "2027-01-01"),
                        ("奉贤", "迁出中", "2027-01-01"), ("奉贤", "停止分货", "2027-04-01")):
        ok(c.post(f"{B}/draft/status-changes", json={"wh": wh, "status": st, "effective": eff, "basis": "测试"},
                  headers=H))
    # 吴江将参与分仓，订单列还没加 → 校验报错，不能发布
    d = ok(c.get(f"{B}/draft"))
    assert any("订单汇总仓列" in e for e in d["validation"]["errors"])
    assert c.post(f"{B}/publish", json={"note": "试发布"}, headers=H).status_code == 422
    cols = d["snapshot"]["order_wh_columns"] + ["吴江电商仓A00000A"]
    ok(c.put(f"{B}/draft/order-columns", json={"columns": cols, "basis": "加吴江列"}, headers=H))
    body = {"label": "江苏 奉贤→吴江", "regions": [{"province": "江苏省"}], "from": {"type": "wh", "name": "奉贤"},
            "to": {"type": "wh", "name": "吴江"}, "effective": "2027-01-01", "basis": "测试"}
    est = ok(c.post(f"{B}/draft/coverage-changes/estimate", json=body))
    assert 0 < est["奉贤"]["share"] < 1, est
    ok(c.post(f"{B}/draft/coverage-changes", json=body, headers=H))

    refs = ok(c.get(f"{B}/references/奉贤"))
    kinds = {r["kind"] for r in refs}
    assert {"起分量兜底", "品类临时规则", "覆盖变更"} <= kinds, refs

    pv = ok(c.get(f"{B}/preview", params={"on": "2027-02-01"}))
    sh = {s["name"]: s for s in pv["shares"]}
    assert sh["吴江"]["effective"] > 0 and sh["奉贤"]["effective"] < sh["奉贤"]["base"]
    pv = ok(c.get(f"{B}/preview", params={"on": "2027-04-01"}))
    sh = {s["name"]: s for s in pv["shares"]}
    assert sh["奉贤"]["effective"] == 0
    main = next(r for r in pv["references"] if r["field"] == "主仓")
    assert main["configured"] == "奉贤" and main["effective"] == "吴江"

    d = ok(c.get(f"{B}/draft"))
    assert not d["validation"]["errors"], d["validation"]
    assert len(d["pending"]) >= 4
    v = ok(c.post(f"{B}/publish", json={"note": "奉贤迁吴江（测试）"}, headers=H))
    assert ok(c.get(f"{B}/draft"))["pending"] == []

    # 应急暂停：立即生成新版本，草稿同步
    ok(c.post(f"{B}/emergency/pause", json={"wh": "嘉定", "reason": "测试：爆仓"}, headers=H))
    d = ok(c.get(f"{B}/draft"))
    assert d["latest_version"] == v["id"] + 1 and d["pending"] == []
    assert [x["wh"] for x in d["snapshot"]["paused"]] == ["嘉定"]
    pv = ok(c.get(f"{B}/preview", params={"on": "2026-12-01", "source": "published"}))
    assert next(s for s in pv["shares"] if s["name"] == "嘉定")["effective"] == 0
    ok(c.post(f"{B}/emergency/resume", json={"wh": "嘉定", "reason": "测试：恢复"}, headers=H))

    vs = ok(c.get(f"{B}/versions"))
    assert [x["kind"] for x in vs] == ["应急", "应急", "发布", "初始化"]
    assert len(ok(c.get(f"{B}/audit"))) >= 10
    # 模型仓不能删
    assert c.delete(f"{B}/draft/warehouses/奉贤", params={"basis": "x"}, headers=H).status_code == 422


def test_ratio_fallback():
    from service.config_center.snapshot import to_core
    c = client()
    # 固定比例：进草稿，发布后生效；负数、不存在的仓拒绝
    assert c.put(f"{B}/draft/ratio-fallback", json={"fixed": {"嘉定": -1}, "basis": "x"}).status_code == 422
    assert c.put(f"{B}/draft/ratio-fallback", json={"fixed": {"不存在": 1}, "basis": "x"}).status_code == 404
    assert c.put(f"{B}/draft/ratio-fallback", json={"fixed": {"嘉定": 0.6}, "basis": ""}).status_code == 422
    ok(c.put(f"{B}/draft/ratio-fallback", json={"fixed": {"嘉定": 0.6, "荆门": 0.4, "天津": 0}, "basis": "测试"}))
    d = ok(c.get(f"{B}/draft"))
    assert d["snapshot"]["ratio_fallback"]["fixed"] == {"嘉定": 0.6, "荆门": 0.4}
    assert [p["section"] for p in d["pending"]] == ["兜底比例"]
    v = ok(c.post(f"{B}/publish", json={"note": "兜底固定比例（测试）"}))

    # 应急切换：立即生成版本，草稿同步；重复切换 409；必须填依据
    assert c.post(f"{B}/emergency/fallback", json={"on": True, "reason": ""}).status_code == 422
    ok(c.post(f"{B}/emergency/fallback", json={"on": True, "reason": "测试：模型异常"}))
    assert c.post(f"{B}/emergency/fallback", json={"on": True, "reason": "再来"}).status_code == 409
    d = ok(c.get(f"{B}/draft"))
    assert d["latest_version"] == v["id"] + 1 and d["pending"] == []
    fb = d["snapshot"]["ratio_fallback"]
    assert fb["active"]["reason"] == "测试：模型异常" and fb["fixed"] == {"嘉定": 0.6, "荆门": 0.4}
    cfg = to_core(d["snapshot"])
    assert cfg.fallback.active and cfg.fallback.fixed == {"嘉定": 0.6, "荆门": 0.4}
    ok(c.post(f"{B}/emergency/fallback", json={"on": False, "reason": "测试：恢复"}))
    d = ok(c.get(f"{B}/draft"))
    assert d["snapshot"]["ratio_fallback"]["active"] is None and not to_core(d["snapshot"]).fallback.active
    assert [x["action"] for x in ok(c.get(f"{B}/audit"))[:2]] == ["切回模型", "切换为兜底比例"]

    # 早期版本的快照没有 ratio_fallback：按缺省读
    snap = dict(d["snapshot"])
    snap.pop("ratio_fallback")
    assert to_core(snap).fallback.active is False


if __name__ == "__main__":
    for fn in (test_flow, test_ratio_fallback):
        fn()
        print(f"✓ {fn.__name__}")
