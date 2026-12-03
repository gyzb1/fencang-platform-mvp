#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
用 fencang_core + service/haiding 重跑黄金基线的全部用例，输出结构与冻结时相同，
再用 diff_golden.py 与基线逐件比对。

  ./venv/bin/python tests/golden/run_core.py --out <目录>
  ./venv/bin/python tests/golden/diff_golden.py tests/golden <目录>

输入与冻结时一致：模型产物读 models/initial（即当时的 V4/cache），业务表格读 data/，规则/参数读 config/seed。
开始前会核对 manifest 里的输入指纹，输入变过就拒绝运行（否则比对没有意义）。
manifest 里的指纹按 V4 目录记录，V4_LAYOUT 把它们对到现在的位置；V4 代码（src/*.py）已不是输入，不再核对。
"""
import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROD = HERE.parents[1]
sys.path.insert(0, str(PROD))

from fencang_core import Allocator                                     # noqa: E402
from fencang_core.io import master, seed, v4_cache                      # noqa: E402
from service.haiding.columns import ORDER_HEADER, SCCP_HEADER, routes   # noqa: E402
from service.haiding.order_builder import build_orders                 # noqa: E402
from service.haiding.upload import read_upload_table                    # noqa: E402

from common import FIXED_TODAY, VARIANTS, canon, sha256                 # noqa: E402

MODEL = PROD / "models" / "initial"
DATA = PROD / "data"
# 冻结时的 V4 相对路径 → 现在的位置
V4_LAYOUT = {"cache/": MODEL, "data/": DATA}
V4_FILES = {"src/config/ml_weight_grid.csv": MODEL / "ml_weight_grid.csv",
            "output_size_dist/size_wh_dist_20260723_134746.csv": MODEL / "size_wh_dist.csv"}

# 环境场景 → 配置开关（V4 用环境变量，生产版是配置字段）
SCENARIO_SWITCHES = {
    "base": dict(geo=False, region=False),
    "region_conservative": dict(geo=False, region=True, region_mode="conservative"),
    "region_full": dict(geo=False, region=True, region_mode="full"),
    "geo": dict(geo=True, region=False),
}


def located(rel):
    if rel in V4_FILES:
        return V4_FILES[rel]
    for prefix, d in V4_LAYOUT.items():
        if rel.startswith(prefix):
            return d / rel[len(prefix):]
    return None                     # V4 代码


def check_fingerprints(manifest):
    bad = [rel for rel, h in manifest["fingerprints"].items()
           if (p := located(rel)) is not None and (not p.exists() or sha256(p) != h)]
    if bad:
        raise SystemExit(f"输入文件与冻结时不一致，基线需重新冻结：{bad}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--golden", default=str(HERE))
    ap.add_argument("--scenarios", default=",".join(SCENARIO_SWITCHES))
    args = ap.parse_args()
    golden, out = Path(args.golden), Path(args.out)
    manifest = json.loads((golden / "manifest.json").read_text(encoding="utf-8"))
    check_fingerprints(manifest)

    t0 = time.time()
    base_cfg = seed.load_config(DATA)
    code_to_name = {w.model_code: w.name for w in base_cfg.warehouses}
    art = v4_cache.load_artifact(MODEL, code_to_name)
    products = master.load_products(DATA / "品牌分类.csv")
    inv = master.load_inventory(MODEL / "inventory_current_snapshot.pkl",
                                MODEL / "inventory_snapshot_date.txt",
                                code_to_name, seed.big_categories())
    print(f"加载完成 {time.time() - t0:.1f}s  模型仓 {art.model_names}  数据截止 {art.ym_label(art.latest_ym)}")

    for sc in [s.strip() for s in args.scenarios.split(",") if s.strip()]:
        cfg = seed.with_switches(base_cfg, **SCENARIO_SWITCHES[sc])
        alloc = Allocator(art, cfg, inventory=inv, products=products)
        rts = routes(cfg)
        all_keys = {r.key for r in cfg.supplier_rules}

        calls = []
        orig = alloc.allocate

        def recording(*a, **kw):
            res = orig(*a, **kw)
            # delivery_date 是生产版新增入参（仓状态/覆盖变更按交货日生效），V4 没有，不参与比对
            calls.append({"args": list(a), "kwargs": {k: v for k, v in kw.items() if k != "delivery_date"},
                          "result": res})
            return res

        alloc.allocate = recording
        case_dir = out / "cases" / sc
        case_dir.mkdir(parents=True, exist_ok=True)
        for oid in manifest["orders"]:
            in_dir = golden / "inputs" / oid
            up = next(p for p in in_dir.iterdir() if p.name.startswith("upload."))
            meta = json.loads((in_dir / "meta.json").read_text(encoding="utf-8"))
            filename = meta.get("filename") or up.name
            doc = {"order_id": oid, "filename": filename, "scenario": sc,
                   "switches": SCENARIO_SWITCHES[sc], "variants": {}}
            for vname, v in VARIANTS.items():
                calls.clear()
                force = all_keys if v["force"] else set()
                df = read_upload_table(str(up), filename=filename)
                res = build_orders(df, alloc, rts, use_inventory=v["inventory"], inv_override=None,
                                   supplier_force_keys=force, today=FIXED_TODAY)
                doc["variants"][vname] = {
                    "request": {"supplier_force_keys": sorted(force), "use_inventory": v["inventory"]},
                    "order_header": list(ORDER_HEADER),
                    "sccp_header": list(SCCP_HEADER),
                    "result": canon(res),
                    "allocate_calls": canon(calls),
                }
            (case_dir / f"{oid}.json").write_text(
                json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  [{sc}] {len(manifest['orders'])} 笔完成", flush=True)
    print(f"用时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
