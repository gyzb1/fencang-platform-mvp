#!/usr/bin/env bash
# 一键回归：用 核心 代码重跑黄金基线全部用例，与基线逐件比对。退出码 0 = 全部一致。
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ="$(cd "$HERE/../.." && pwd)"
PY="$PROJ/venv/bin/python"; [ -x "$PY" ] || PY=python3
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
"$PY" "$HERE/run_core.py" --out "$OUT"
"$PY" "$HERE/diff_golden.py" "$HERE" "$OUT"
