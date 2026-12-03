#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
仓库生命周期 / 覆盖变更 / 应急暂停 / 引用跟随继任仓 的场景测试。

  ./venv/bin/python tests/core/test_warehouse_lifecycle.py

前半部分是纯规则测试（构造比例向量，不需要模型）；后半部分用 V4 缓存的真实模型跑整条 allocate，
以「奉贤 → 吴江 迁仓」「新开华容」为例。仓名、日期、份额都只是测试数据，不代表业务决定。
"""
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from fencang_core import (AllocationConfig, CoverageTransfer, QflTable, Warehouse,  # noqa: E402
                          WarehouseMergeRule, WarehouseStatusChange)
from fencang_core.rules import coverage_transfer, lifecycle                          # noqa: E402

D = date
NAMES = ["嘉定", "奉贤", "荆门", "天津", "南宁", "吴江", "华容"]
R0 = np.array([0.2, 0.2, 0.3, 0.15, 0.15, 0.0, 0.0])


def wh(name, group, **kw):
    return Warehouse(name, 0, 0, f"{name}列", f"{name}SCCP", group=group, **kw)


def base_cfg(**kw):
    whs = (wh("嘉定", "上海"), wh("奉贤", "上海", successor="吴江"), wh("荆门", "湖北"),
           wh("天津", "天津"), wh("南宁", "广东"), wh("吴江", "上海", size_profile="奉贤"),
           wh("华容", "湖北", size_profile="荆门"))
    cfg = AllocationConfig(warehouses=whs, lead_months={}, qfl=QflTable({}, {}))
    return replace(cfg, **kw)


MIGRATION = dict(
    status_changes=(
        WarehouseStatusChange("吴江", "筹备", D(2026, 11, 1)),
        WarehouseStatusChange("吴江", "爬坡", D(2026, 12, 1)),
        WarehouseStatusChange("奉贤", "迁出中", D(2026, 12, 1)),
        WarehouseStatusChange("奉贤", "停止分货", D(2027, 3, 1)),
        WarehouseStatusChange("华容", "筹备", D(2026, 9, 1)),
        WarehouseStatusChange("华容", "爬坡", D(2026, 12, 1)),
    ),
    transfers=(
        CoverageTransfer("fx_wj_1", "江苏 奉贤→吴江", "奉贤", ("吴江",), 0.4, D(2026, 12, 1), "江苏省"),
        CoverageTransfer("fx_wj_2", "浙江 奉贤→吴江", "奉贤", ("吴江",), 0.3, D(2027, 1, 1), "浙江省"),
        CoverageTransfer("jm_hr", "湖南 荆门→华容", "荆门", ("华容",), 0.25, D(2026, 12, 1), "湖南省"),
    ),
)


def ratio_on(cfg, on, r=R0):
    r, _ = lifecycle.succession(r, NAMES, cfg, on)
    r, _ = coverage_transfer.apply(r, NAMES, cfg, on)
    r, _ = lifecycle.pause(r, NAMES, cfg, on)
    return dict(zip(NAMES, np.round(r, 6)))


def close(a, b):
    return abs(a - b) < 1e-6          # ratio_on 保留 6 位小数


# ---------------------------------------------------------------- 纯规则
def test_no_config_is_identity():
    cfg = base_cfg()
    r, moves = lifecycle.succession(R0, NAMES, cfg, D(2027, 1, 1))
    assert r is R0 and not moves
    r, moves = coverage_transfer.apply(R0, NAMES, cfg, D(2027, 1, 1))
    assert r is R0 and not moves


def test_status_by_delivery_date():
    cfg = base_cfg(**MIGRATION)
    assert cfg.status_on("吴江", D(2026, 10, 31)) == "正常"      # 没有更早记录 → 默认
    assert cfg.status_on("吴江", D(2026, 11, 15)) == "筹备"
    assert cfg.status_on("奉贤", D(2027, 2, 28)) == "迁出中"
    assert cfg.status_on("奉贤", D(2027, 3, 1)) == "停止分货"
    assert cfg.resolve("奉贤", D(2027, 2, 28)) == "奉贤"
    assert cfg.resolve("奉贤", D(2027, 3, 1)) == "吴江"


def test_migration_phases():
    cfg = base_cfg(**MIGRATION)
    # 承接前：筹备中的新仓不参与，比例不变
    r = ratio_on(cfg, D(2026, 11, 20))
    assert r["吴江"] == 0 and r["华容"] == 0 and close(r["奉贤"], 0.2)
    # 12 月：江苏转给吴江（奉贤份额 × 0.4），湖南从荆门转给华容
    r = ratio_on(cfg, D(2026, 12, 10))
    assert close(r["吴江"], 0.08) and close(r["奉贤"], 0.12)
    assert close(r["华容"], 0.075) and close(r["荆门"], 0.225)
    assert close(r["嘉定"], 0.2)                                   # 其他仓不动
    # 1 月：浙江也转过去，两条都按施用前的奉贤份额算，不连乘
    r = ratio_on(cfg, D(2027, 1, 10))
    assert close(r["吴江"], 0.14) and close(r["奉贤"], 0.06)
    # 3 月：奉贤停止分货，剩余份额整体转给继任仓吴江
    r = ratio_on(cfg, D(2027, 3, 10))
    assert r["奉贤"] == 0 and close(r["吴江"], 0.2)
    assert close(sum(r.values()), 1.0)


def test_transfer_to_group_splits_by_current_ratio():
    t = CoverageTransfer("ly", "临沂 天津→上海组", "天津", ("嘉定", "奉贤"), 0.2, D(2026, 8, 1))
    cfg = base_cfg(transfers=(t,))
    r = ratio_on(cfg, D(2026, 9, 1))
    assert close(r["天津"], 0.12) and close(r["嘉定"], 0.215) and close(r["奉贤"], 0.215)


def test_pause_goes_to_backup_then_group():
    cfg = base_cfg(paused=frozenset({"嘉定"}))
    r = ratio_on(cfg, D(2026, 12, 1))
    assert r["嘉定"] == 0 and close(r["奉贤"], 0.4)              # 同组替补
    cfg = base_cfg(paused=frozenset({"荆门"}),
                   warehouses=tuple(replace(w, backup=("南宁",)) if w.name == "荆门" else w
                                    for w in base_cfg().warehouses))
    r = ratio_on(cfg, D(2026, 12, 1))
    assert r["荆门"] == 0 and close(r["南宁"], 0.45)              # 指定替补优先
    cfg = base_cfg(paused=frozenset({"天津"}))                    # 天津组只有一个仓 → 其余仓按比例
    r = ratio_on(cfg, D(2026, 12, 1))
    assert r["天津"] == 0 and close(sum(r.values()), 1.0) and close(r["荆门"], 0.3 / 0.85)


def test_closed_without_successor_is_spread():
    cfg = base_cfg(status_changes=(WarehouseStatusChange("南宁", "停止分货", D(2027, 1, 1)),))
    r = ratio_on(cfg, D(2027, 1, 1))
    assert r["南宁"] == 0 and close(sum(r.values()), 1.0) and close(r["荆门"], 0.3 / 0.85)


def test_share_of():
    ship = {("奉贤", "江苏省", None): 400, ("奉贤", "浙江省", None): 300, ("奉贤", "上海市", None): 300,
            ("嘉定", "江苏省", None): 999}
    share, note = coverage_transfer.share_of(ship, "奉贤", [("江苏省", None)])
    assert close(share, 0.4) and note == ""
    share, note = coverage_transfer.share_of(ship, "奉贤", [("江苏省", "苏州市")])
    assert share == 0 and note


# ---------------------------------------------------------------- 整条 allocate（真实模型）
def real_allocator(extra_cfg):
    from fencang_core import Allocator
    from fencang_core.io import master, seed, v4_cache
    from offline import settings
    cfg = seed.load_config(settings.RAW_DIR)
    code_to_name = {w.model_code: w.name for w in cfg.warehouses}
    art = v4_cache.load_artifact(settings.INITIAL_MODEL_DIR, code_to_name)
    whs = tuple(replace(w, successor="吴江") if w.name == "奉贤" else w for w in cfg.warehouses) + (
        Warehouse("吴江", 9044, 9044, "吴江列", "电商吴江仓", group="上海", size_profile="奉贤"),
        Warehouse("华容", 9049, 9049, "华容列", "电商华容仓", group="湖北", size_profile="荆门"))
    cfg = replace(cfg, warehouses=whs, **extra_cfg)
    return Allocator(art, cfg, products=master.load_products(settings.RAW_DIR / "品牌分类.csv")), art


def test_allocate_end_to_end():
    alloc, art = real_allocator(MIGRATION)
    assert alloc.names[-2:] == ["吴江", "华容"]
    sku = art.sku_meta.index[0]
    ym = 2027 * 12 + 1
    res = alloc.allocate(sku, 10000, ym, delivery_date=D(2027, 1, 10))
    t = res["wh_totals"]
    assert sum(t.values()) == 10000 and t["吴江"] > 0 and t["华容"] > 0 and t["奉贤"] > 0
    assert [m[0] for m in res["transfers"]] == ["fx_wj_1", "fx_wj_2", "jm_hr"]
    # 新仓的尺码借用参考仓
    assert any(r["仓"] == "吴江" and r["尺码"] != "(未分尺码)" for r in res["rows"])
    # 奉贤停止分货后不再分到货
    res = alloc.allocate(sku, 10000, 2027 * 12 + 3, delivery_date=D(2027, 3, 10))
    assert res["wh_totals"]["奉贤"] == 0 and res["succession"][0][:2] == ("奉贤", "吴江")


def test_references_follow_successor():
    """奉贤停止分货后：起分量兜底主仓、仓合并规则、供应商直发里写的「奉贤」都跟随继任仓吴江。"""
    alloc, art = real_allocator(MIGRATION)
    sku = art.sku_meta.index[0]
    after, ym = D(2027, 3, 10), 2027 * 12 + 3
    # 起分量兜底：量很小时只在主仓 / 副仓之间分；主仓配置的是奉贤
    assert alloc.cfg.qfl_fallback.main_wh == "奉贤"
    res = alloc.allocate(sku, 10, ym, delivery_date=after)
    assert not res["qfl_passed"] and res["wh_totals"]["吴江"] > 0 and res["wh_totals"]["奉贤"] == 0
    # 供应商直发写的是奉贤 → 进吴江
    res = alloc.allocate(sku, 500, ym, force_wh="奉贤", delivery_date=after)
    assert res["wh_totals"]["吴江"] == 500
    # 仓合并规则「配件 奉贤 → 嘉定」：迁出中只挪奉贤；停止分货后挪的是继任仓吴江那一份
    rule = WarehouseMergeRule("t", "配件 奉贤→嘉定", "奉贤", "嘉定", dalei=("配件",), exclude_kids=True)
    alloc.cfg = replace(alloc.cfg, merge_rules=(rule,))
    acc = art.sku_meta[art.sku_meta["dalei"] == "配件"].index[0]
    res = alloc.allocate(acc, 10000, ym, dalei="配件", delivery_date=after)
    assert res["wh_totals"]["吴江"] == 0 and res["wh_totals"]["奉贤"] == 0
    assert res["wh_merge_tag"] == "吴江→嘉定"
    res = alloc.allocate(acc, 10000, 2027 * 12 + 1, dalei="配件", delivery_date=D(2027, 1, 10))
    assert res["wh_totals"]["奉贤"] == 0 and res["wh_merge_tag"] == "奉贤→嘉定"


if __name__ == "__main__":
    tests = [(k, v) for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"✓ {name}")
        except Exception as e:                       # noqa: BLE001
            failed += 1
            print(f"✗ {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed}/{len(tests)} 通过")
    sys.exit(1 if failed else 0)
