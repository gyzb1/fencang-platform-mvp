#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
模型训练：训练仓口径规则 + 接口 +（--real）一次真实训练、发布、用新模型计算。

  ./venv/bin/python tests/service/test_models.py           # 口径规则与接口校验，几秒
  ./venv/bin/python tests/service/test_models.py --real    # 再跑一次真实训练（复用数据缓存，约 10 分钟）

训练目录用临时目录，不影响 workspace/model_runs；数据缓存（workspace/cache）只读复用。
"""
import copy
import os
import sys
import tempfile
import time
from pathlib import Path

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))
sys.path.insert(0, str(Path(__file__).parent))
os.environ["FENCANG_RUNS_DIR"] = tempfile.mkdtemp(prefix="model_runs_")

from service.config_center.seed_import import build_initial   # noqa: E402
from service.models import plan as P                           # noqa: E402
from service import settings                                    # noqa: E402
from test_config_api import client, ok                         # noqa: E402

SLOTS = [9037, 9034, 9031, 9040, 9042]
GOLDEN = PROD / "tests" / "golden" / "inputs" / "20260917-135753-e90a4b"


def snap_with_new_warehouses():
    """奉贤 → 吴江（继任），华容承接荆门的湖南（覆盖变更）。"""
    s = copy.deepcopy(build_initial(settings.DATA_DIR))
    tpl = next(w for w in s["warehouses"] if w["name"] == "奉贤")
    s["warehouses"].append({**tpl, "name": "吴江", "model_code": 9050, "receive_code": 9050, "history_codes": [],
                            "history_names": ["吴江电商仓"], "successor": None, "initial_status": "筹备"})
    s["warehouses"].append({**tpl, "name": "华容", "model_code": 9051, "receive_code": 9051, "history_codes": [],
                            "history_names": [], "successor": None, "group": "湖北", "initial_status": "筹备"})
    tpl["successor"] = "吴江"
    s["coverage_changes"].append({"id": "c1", "label": "华容承接湖南", "regions": [{"province": "湖南省"}],
                                  "from": {"type": "wh", "name": "荆门"}, "to": {"type": "wh", "name": "华容"},
                                  "effective": "2026-12-01", "computed": {"荆门": {"share": 0.1, "note": ""}}})
    return s


def test_plan_rules():
    s = snap_with_new_warehouses()
    plan = P.default_plan(s, SLOTS)
    by = {r["name"]: r for r in plan}
    assert [by[n]["mode"] for n in ["嘉定", "奉贤", "荆门", "天津", "南宁"]] == ["独立"] * 5
    assert (by["吴江"]["mode"], by["吴江"]["into"]) == ("并入", "奉贤")
    assert (by["华容"]["mode"], by["华容"]["into"]) == ("并入", "荆门")
    errors, warnings = P.check(plan, s, SLOTS)
    assert not errors and not warnings, (errors, warnings)
    m = {w["name"]: w for w in P.warehouse_map(plan, s)["warehouses"]}
    assert list(m) == ["嘉定", "奉贤", "荆门", "天津", "南宁"]
    assert 9050 in m["奉贤"]["history_codes"] and "吴江电商仓" in m["奉贤"]["history_names"]
    assert m["奉贤"]["merged"] == ["吴江"] and 9051 in m["荆门"]["history_codes"]
    assert P.describe(plan)[1] == "奉贤（含吴江）"

    # 新仓不能独立；不参与会少算需求；并入链要落到独立仓；成环要报错
    p2 = [dict(r, mode="独立") if r["name"] == "华容" else r for r in plan]
    assert any("新仓暂不支持独立" in e for e in P.check(p2, s, SLOTS)[0])
    p3 = [dict(r, mode="不参与", into=None) if r["name"] == "吴江" else r for r in plan]
    assert any("少算" in w for w in P.check(p3, s, SLOTS)[1])
    p4 = [dict(r, into="吴江") if r["name"] == "华容" else r for r in plan]
    assert not P.check(p4, s, SLOTS)[0] and P.resolve(p4)["华容"] == "奉贤"
    p5 = [dict(r, mode="并入", into="天津") if r["name"] == "嘉定" else
          dict(r, mode="并入", into="嘉定") if r["name"] == "天津" else r for r in plan]
    assert any("成环" in e for e in P.check(p5, s, SLOTS)[0])
    p6 = [dict(r, mode="并入", into="荆门") if r["name"] == "嘉定" else r for r in plan]
    errors, warnings = P.check(p6, s, SLOTS)
    assert not errors and any("不再单独给嘉定出比例" in w for w in warnings)
    p7 = [dict(r, mode="不参与", into=None) for r in plan]
    assert any("至少要有 2 个" in e for e in P.check(p7, s, SLOTS)[0])


def body(prep, files=None, **win):
    d = copy.deepcopy(prep["defaults"])
    d["windows"].update(win)
    return {"plan": [{"name": r["name"], "mode": r["mode"], "into": r["into"]} for r in prep["plan"]],
            "files": files or d["files"], "windows": d["windows"]}


def test_api(real=False):
    c = client()
    prep = ok(c.get("/api/v1/models/prepare"))
    assert [r["mode"] for r in prep["plan"]] == ["独立"] * 5 and prep["active"] == "V4 初始模型"
    ds = ok(c.get("/api/v1/models/datasets"))
    assert not ds["unscanned"], f"先扫描原始数据：./venv/bin/python offline/ingest/scan_files.py（未扫描 {ds['unscanned']}）"
    kinds = {f["name"]: f["kind"] for f in ds["files"]}
    assert all(kinds[n] == "sales" for n in prep["defaults"]["files"]["sales"])
    ck = ok(c.post("/api/v1/models/check", json=body(prep)))
    assert not ck["errors"] and ck["baseline"] == "V4 初始模型", ck
    assert ck["rebuild"] == [], ck                             # 缺省选择与数据缓存一致，不用重建
    assert ck["info"]["feature"] == "2024-01 ~ 2024-12" and ck["info"]["current_system_cutoff"] == "2025-12-31"

    # 时间范围：缺数据、顺序、泄漏
    ck = ok(c.post("/api/v1/models/check", json=body(prep, test_to="2030-01")))
    assert any("测试期缺少销售数据" in e for e in ck["issues"]["windows"]["errors"])
    ck = ok(c.post("/api/v1/models/check", json=body(prep, test_from="2025-03")))
    assert any("偏乐观" in w for w in ck["warnings"])
    ck = ok(c.post("/api/v1/models/check", json=body(prep, target_from="2024-06")))
    assert any("目标期要在特征期之后" in e for e in ck["errors"])
    ck = ok(c.post("/api/v1/models/check", json=body(prep, validation={"mode": "time", "from": "2025-06", "to": "2025-08"})))
    assert any("验证期与目标期重叠" in e for e in ck["errors"])
    ck = ok(c.post("/api/v1/models/check", json=body(prep, validation={"mode": "time", "from": "2026-01", "to": "2026-03"})))
    assert not ck["errors"] and ck["info"]["validation_feature"] == "2025-01 ~ 2025-12", ck

    # 数据文件：同一月份重复、换快照、加新文件 → 只重建受影响的步骤
    files = copy.deepcopy(prep["defaults"]["files"])
    extra = [f["name"] for f in ds["files"] if f["kind"] == "sales" and f["name"] not in files["sales"]]
    ck = ok(c.post("/api/v1/models/check", json=body(prep, files={**files, "sales": files["sales"] + extra})))
    assert not ck["errors"] and {x["step"] for x in ck["rebuild"]} == {"sales", "logistics"}, ck["rebuild"]   # 新文件在目标期之后，尺码分布不受影响
    ck = ok(c.post("/api/v1/models/check", json=body(prep, files={**files, "snapshot": "dw_temp.调拨_库存明细数据.data"})))
    assert [x["step"] for x in ck["rebuild"]] == ["inventory"] and any("库存快照用的是" in w for w in ck["warnings"]), ck
    if ds["suggest"]:
        sg = ds["suggest"]
        ck = ok(c.post("/api/v1/models/check", json={**body(prep), "files": sg["files"], "windows": sg["windows"]}))
        assert not ck["errors"], ck["errors"]
    b = body(prep)
    b["plan"][0] = {"name": "嘉定", "mode": "并入", "into": "奉贤"}
    ck = ok(c.post("/api/v1/models/check", json=b))
    assert ck["rebuild"] and ck["baseline"] is None and ck["slots"][0] == "奉贤（含嘉定）", ck
    assert c.post("/api/v1/models/runs", json=body(prep, test_to="2030-01")).status_code == 422
    ov = ok(c.get("/api/v1/models/overview"))
    assert ov["active"]["version"] == "V4 初始模型" and ov["runs"] == []
    if not real:
        return

    # 真实训练：复用数据缓存，训练 → 打包 → 回测新模型 → 回测生效模型
    t0 = time.time()
    rid = ok(c.post("/api/v1/models/runs", json={**body(prep), "note": "接口测试"}))["id"]
    assert c.post("/api/v1/models/runs", json=body(prep)).status_code == 409    # 同时只跑一个
    while True:
        r = ok(c.get(f"/api/v1/models/runs/{rid}"))
        if r["status"] != "运行中":
            break
        cur = r["progress"]["current"]
        print(f"  {time.time() - t0:5.0f}s  {cur}", flush=True)
        time.sleep(20)
    assert r["status"] == "已完成", (r["status"], r["error"])
    rep = r["report"]
    o = rep["backtest"]["overall"]
    print("  满足率 新模型 %.4f  生效模型 %.4f  现有系统 %.4f" % (o["model"], o["baseline"], o["current"]))
    assert 0.5 < o["model"] < 1 and o["baseline"] and abs(o["model"] - o["baseline"]) < 0.01   # 同口径重训，应几乎一致
    assert [x["key"] for x in rep["backtest"]["by_wh"]] == ["嘉定", "奉贤", "荆门", "天津", "南宁"]
    assert ok(c.get(f"/api/v1/models/runs/{rid}/log", params={"step": "train"}))["text"]
    assert rep["train"]["feature_window"] == "2024-01 ~ 2024-12" and rep["data_files"]["snapshot"]
    assert [s["step"] for s in r["progress"]["steps"]][:2] == ["geo", "train"]       # 复用缓存，不跑数据步骤

    # 发布 → 引擎换成新模型 → 计算一单
    assert c.post(f"/api/v1/models/runs/{rid}/publish", json={"basis": ""}).status_code == 422
    ok(c.post(f"/api/v1/models/runs/{rid}/publish", json={"basis": "接口测试"}))
    ov = ok(c.get("/api/v1/models/overview"))
    assert ov["active"]["version"] == r["run_no"] and ov["runs"][0]["active"]
    assert c.delete(f"/api/v1/models/runs/{rid}").status_code == 409            # 发布过的不能删
    from service.tasks.engine import ENGINE
    ENGINE.load()
    tid = ok(c.post("/api/v1/tasks", files={"file": ("F260086.csv", (GOLDEN / "upload.csv").read_bytes(), "text/csv")},
                    data={"options": "{}"}))["id"]
    while (t := ok(c.get(f"/api/v1/tasks/{tid}")))["status"] == "计算中":
        time.sleep(2)
    assert t["status"] == "已完成" and t["model_version"].startswith(r["run_no"]), (t["status"], t["model_version"], t["error"])
    ok(c.post("/api/v1/models/restore-initial", json={"basis": "接口测试回退"}))
    assert ok(c.get("/api/v1/models/overview"))["active"]["version"] == "V4 初始模型"
    print(f"  真实训练用时 {time.time() - t0:.0f}s")


def test_backtest():
    """单独回测：选项与校验、取消、真实跑 1 个月、结果进初始模型信息、删除。"""
    from test_config_api import client
    c = client()
    p = ok(c.get("/api/v1/models/backtest/prepare", params={"model": "initial"}))
    assert p["model"]["target_window"] == "2025-01 ~ 2025-12" and p["busy"] is None
    assert p["sources"][0]["key"] == "initial" and p["sources"][0]["ok"]
    assert p["default"] == {"source": "initial", "from": "2026-01", "to": p["sources"][0]["to"]}
    assert c.get("/api/v1/models/backtest/prepare", params={"model": "run:999"}).status_code == 404
    body = {"model": "initial", "source": "initial", "from": "2026-08", "to": "2026-08"}
    chk = lambda **kw: ok(c.post("/api/v1/models/backtest/check", json={**body, **kw}))
    assert chk()["errors"] == [] and chk()["est_seconds"] > 0
    assert "偏乐观" in chk(**{"from": "2025-12"})["warnings"][0]
    assert chk(**{"from": "2026-09"})["errors"] == ["开始月不能晚于结束月"]
    assert "范围内" in chk(to="2026-10")["errors"][0]
    assert "最多" in chk(**{"from": "2023-01"})["errors"][0]
    assert chk(source="nope")["errors"] == ["数据不存在，请刷新页面"]
    assert c.post("/api/v1/models/backtests", json={**body, "to": "2030-01"}).status_code == 422

    # 取消
    bid = ok(c.post("/api/v1/models/backtests", json=body))["id"]
    assert c.post("/api/v1/models/backtests", json=body).status_code == 409          # 同时只跑一个
    assert ok(c.get("/api/v1/models/overview"))["backtest_running"]
    ok(c.post(f"/api/v1/models/backtests/{bid}/cancel"))
    while (b := ok(c.get(f"/api/v1/models/backtests/{bid}")))["status"] == "运行中":
        time.sleep(1)
    assert b["status"] == "已取消"

    # 真实跑 1 个月（约 30 秒）
    bid = ok(c.post("/api/v1/models/backtests", json={**body, "note": "接口测试"}))["id"]
    while (b := ok(c.get(f"/api/v1/models/backtests/{bid}")))["status"] == "运行中":
        time.sleep(2)
    assert b["status"] == "已完成", b["error"]
    assert b["progress"]["done"] == b["progress"]["total"] == 1
    o = b["report"]["overall"]
    assert o["actual"] > 0 and 0 < o["current"] < o["model"] < 1 and b["report"]["months"] == "2026-08:2026-08"
    assert {x["key"] for x in b["report"]["by_wh"]} == {"嘉定", "奉贤", "荆门", "天津", "南宁"}
    assert "2026-08" in ok(c.get(f"/api/v1/models/backtests/{bid}/log"))["text"]
    # 评测指标：错配件数、各仓分配总量、运费估算、SKU 胜负
    r = b["report"]
    assert r["metrics"] and o["model_abs"] < o["current_abs"] and sum(x["model_alloc"] for x in r["by_wh"]) == o["actual"]
    assert r["cost"][-1]["key"] == "合计" and r["cost"][-1]["model"] < r["cost"][-1]["current"]
    s = r["sku"]["vs_current"]
    assert s["win"] + s["tie"] + s["lose"] == s["n"] == r["sku"]["sku_months"] > 0 and s["win"] > s["lose"]
    assert b["options"]["baseline"] is None and "baseline" not in o            # 回测的就是生效模型：只对比现有系统
    # 对照：同一份输出当对照，各项应与本模型相同；两轮进度
    from service.models import backtests as BT, metrics
    out = BT.bt_dir() / b["bt_no"] / "out"
    m2 = metrics.report(out, out)
    assert m2["overall"]["baseline"] == m2["overall"]["model"] and m2["sku"]["vs_baseline"]["tie"] == m2["sku"]["vs_baseline"]["n"]
    assert all(x["baseline"] == x["model"] for x in m2["cost"])
    log = "加载 1s\n  2026-07: 10 个 SKU\n  2026-08: 10 个 SKU\n== 对照 ==\n加载 1s\n  2026-07: 10 个 SKU\n"
    pg = BT.progress_of(log, {"from": "2026-07", "to": "2026-08"}, rounds=2)
    assert (pg["round"], pg["done"], pg["total"], pg["current"], pg["summarizing"]) == (2, 3, 4, "2026-08", False)
    pg = BT.progress_of(log.rsplit("加载", 1)[0], {"from": "2026-07", "to": "2026-08"}, rounds=2)
    assert (pg["round"], pg["loaded"]) == (2, False)
    assert [x["bt_no"] for x in ok(c.get("/api/v1/models/backtests", params={"model": "initial"}))] == [b["bt_no"], b["bt_no"][:-2] + "01"]
    i = ok(c.get("/api/v1/models/initial"))
    assert i["backtest"]["from_backtest"] == b["bt_no"] and i["backtest"]["overall"]["model"] == o["model"]
    ok(c.delete(f"/api/v1/models/backtests/{bid}"))
    assert ok(c.get("/api/v1/models/initial"))["backtest"] is None


if __name__ == "__main__":
    test_plan_rules()
    print("✓ 训练仓口径规则")
    test_backtest()
    print("✓ 单独回测")
    test_api(real="--real" in sys.argv)
    print("✓ 模型接口" + ("（含真实训练、发布、计算、回退）" if "--real" in sys.argv else ""))
