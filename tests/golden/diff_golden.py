#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
比较两份基线输出（freeze_baseline.py 的 --out 目录），逐用例找差异。

  diff_golden.py <期望目录> <实际目录> [--float-tol 0] [--show 5]

判定分两层，便于定位：
  · result          最终产出（订单汇总 / SCCP 明细 / 汇总 / 自检）——业务对账口径，必须逐件一致
  · allocate_calls  逐批 allocate 的入参与返回（比例、起分量、净需求等中间量）

退出码：0 = 全部一致；1 = 有差异；2 = 用例缺失。
"""
import argparse
import json
import sys
from pathlib import Path


def walk_diff(a, b, path, tol, out):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a:
                out.append((f"{path}.{k}", "<缺>", b[k]))
            elif k not in b:
                out.append((f"{path}.{k}", a[k], "<缺>"))
            else:
                walk_diff(a[k], b[k], f"{path}.{k}", tol, out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((f"{path}[len]", len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            walk_diff(x, y, f"{path}[{i}]", tol, out)
    elif (isinstance(a, float) or isinstance(b, float)) and \
            isinstance(a, (int, float)) and isinstance(b, (int, float)) and \
            not isinstance(a, bool) and not isinstance(b, bool):
        if abs(a - b) > tol:
            out.append((path, a, b))
    elif a != b:
        out.append((path, a, b))


def short(v, n=80):
    s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
    return s if len(s) <= n else s[:n] + "…"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("expected")
    ap.add_argument("actual")
    ap.add_argument("--float-tol", type=float, default=0.0)
    ap.add_argument("--show", type=int, default=5, help="每个用例最多展示几条差异")
    args = ap.parse_args()
    exp_root, act_root = Path(args.expected) / "cases", Path(args.actual) / "cases"

    missing, n_cases, n_bad = [], 0, 0
    for sc_dir in sorted(p for p in exp_root.iterdir() if p.is_dir()):
        for f in sorted(sc_dir.glob("*.json")):
            if f.name.startswith("_"):
                continue
            g = act_root / sc_dir.name / f.name
            if not g.exists():
                missing.append(f"{sc_dir.name}/{f.name}")
                continue
            a = json.loads(f.read_text(encoding="utf-8"))
            b = json.loads(g.read_text(encoding="utf-8"))
            for vname in a["variants"]:
                n_cases += 1
                va, vb = a["variants"][vname], b["variants"].get(vname)
                if vb is None:
                    missing.append(f"{sc_dir.name}/{f.stem}/{vname}")
                    continue
                layers = {}
                for layer in ("result", "allocate_calls"):
                    d = []
                    walk_diff(va.get(layer), vb.get(layer), layer, args.float_tol, d)
                    if d:
                        layers[layer] = d
                if layers:
                    n_bad += 1
                    print(f"✗ {sc_dir.name} / {f.stem} / {vname}  "
                          + "  ".join(f"{k}:{len(v)}处" for k, v in layers.items()))
                    for d in [x for v in layers.values() for x in v][:args.show]:
                        print(f"    {d[0]}\n      期望 {short(d[1])}\n      实际 {short(d[2])}")

    print(f"\n用例 {n_cases}，不一致 {n_bad}，缺失 {len(missing)}")
    for m in missing[:20]:
        print("  缺失:", m)
    sys.exit(2 if missing else (1 if n_bad else 0))


if __name__ == "__main__":
    main()
