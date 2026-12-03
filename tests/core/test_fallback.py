#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
兜底比例（fencang_core/fallback.py）：应急切换、自动降级、三级回退、规则层照常施用。

  ./venv/bin/python tests/core/test_fallback.py

用初始模型的真实数据；仓名、日期、份额只是测试数据。
"""
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))
sys.path.insert(0, str(PROD / "tests" / "core"))

from fencang_core import FallbackConfig                          # noqa: E402
from test_warehouse_lifecycle import MIGRATION, real_allocator    # noqa: E402

D = date
_CACHE = {}


def alloc_with(**extra):
    """复用一份模型产物（加载约 10 秒），只换配置。"""
    if "art" not in _CACHE:
        _CACHE["alloc"], _CACHE["art"] = real_allocator({})
    from fencang_core import Allocator
    base = _CACHE["alloc"]
    return Allocator(_CACHE["art"], replace(base.cfg, **extra), products=base.products), _CACHE["art"]


def sku_with_history(art, asof):
    for sku, h in art.sku_hist.items():
        h = h[(h.ym >= asof - 11) & (h.ym <= asof)]
        if h["sales_qty"].sum() > 1000 and h["wh"].nunique() >= 4:
            return sku, h
    raise AssertionError("找不到有近期销售的 SKU")


def test_normal_has_no_fallback_record():
    alloc, art = alloc_with()
    sku = art.sku_meta.index[0]
    res = alloc.allocate(sku, 5000, art.latest_ym + 2)
    assert "fallback" not in res


def test_active_uses_sku_recent_share():
    alloc, art = alloc_with(fallback=FallbackConfig(active=True, reason="模型异常演练"))
    asof = art.latest_ym
    sku, h = sku_with_history(art, asof)
    lead = alloc.lead_of(art.sku_meta.loc[sku, "dalei"])
    res = alloc.allocate(sku, 100000, asof + lead + art.hp.data_lag)
    fb = res["fallback"]
    assert fb["mode"] == "应急切换" and fb["level"] == "SKU 近期销售" and fb["reason"] == "模型异常演练"
    s = h.groupby("wh")["sales_qty"].sum()
    expect = {art.code_to_name[c]: s.get(c, 0) / s.sum() for c in art.model_codes}
    for n, v in expect.items():
        assert abs(res["ratios"][n] - v) < 1e-3, (n, res["ratios"][n], v)
    assert sum(res["wh_totals"].values()) == 100000


def test_new_sku_falls_to_category_then_fixed():
    fixed = {"嘉定": 0.5, "荆门": 0.5}
    alloc, art = alloc_with(fallback=FallbackConfig(active=True, fixed=fixed))
    sku, _ = sku_with_history(art, art.latest_ym)      # 取一个近期有销售的小类
    meta = art.sku_meta.loc[sku]
    res = alloc.allocate("NEW-SKU-X", 1000, art.latest_ym + 2, dalei=meta["dalei"],
                         zhonglei=meta["zhonglei"], xiaolei=meta["xiaolei"])
    assert res["fallback"]["level"] == "品类近期销售" and "小类" in res["fallback"]["basis"]
    assert not res["has_history"]
    res = alloc.allocate("NEW-SKU-X", 10000, art.latest_ym + 2, dalei="不存在的大类")
    assert res["fallback"]["level"] == "固定比例" and res["fallback"]["basis"] == "业务配置"
    assert res["wh_totals"]["嘉定"] + res["wh_totals"]["荆门"] == 10000


def test_fixed_missing_spreads_over_model_warehouses():
    alloc, art = alloc_with(fallback=FallbackConfig(active=True))
    res = alloc.allocate("NEW-SKU-X", 10000, art.latest_ym + 2, dalei="不存在的大类")
    assert res["fallback"]["basis"].startswith("未配置")
    assert all(abs(res["ratios"][n] - 0.2) < 1e-9 for n in art.model_names)


def test_rules_still_apply():
    alloc, art = alloc_with(fallback=FallbackConfig(active=True), **MIGRATION)
    sku, _ = sku_with_history(art, art.latest_ym)
    res = alloc.allocate(sku, 10000, 2027 * 12 + 3, delivery_date=D(2027, 3, 10))
    t = res["wh_totals"]
    assert res["fallback"]["mode"] == "应急切换"
    assert t["奉贤"] == 0 and t["吴江"] > 0 and t["华容"] > 0      # 继任 + 覆盖变更照常
    assert sum(t.values()) == 10000


class Broken:
    def predict(self, x):
        raise RuntimeError("模型文件损坏")


def test_model_error_degrades_single_batch():
    alloc, art = alloc_with()
    sku, _ = sku_with_history(art, art.latest_ym)
    good = art.gb_model
    art.gb_model = Broken()
    try:
        res = alloc.allocate(sku, 3000, art.latest_ym + 2)
    finally:
        art.gb_model = good
    fb = res["fallback"]
    assert fb["mode"] == "自动降级" and "模型文件损坏" in fb["error"] and fb["level"] == "SKU 近期销售"
    assert sum(res["wh_totals"].values()) == 3000
    assert "fallback" not in alloc.allocate(sku, 3000, art.latest_ym + 2)


def test_history_unusable_uses_fixed():
    from fencang_core import fallback
    alloc, art = alloc_with()

    class BadHist(dict):
        def get(self, *a):
            raise KeyError("sku_hist 损坏")
    names = alloc.names
    fake = replace(art, sku_hist=BadHist())
    r, has, info = fallback.ratio(fake, names, "X", "", "", "", art.latest_ym, 12, {"天津": 1})
    assert info["level"] == "固定比例" and "历史销量不可用" in info["basis"]
    assert np.isclose(r[names.index("天津")], 1.0)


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
