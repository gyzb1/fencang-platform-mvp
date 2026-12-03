#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
原始数据目录扫描：每个 .data 文件覆盖哪些月份、每月多少行、有几天的数据。

约定：数据中心导出的文件直接放进 FENCANG_RAW_DIR（缺省 data/），文件名里带类型关键字即可，例如
  11月_dw_temp.调拨_销售明细数据.data   → 销售明细（训练 / 尺码分布 / 回测实际销量）
  11月_dw_temp.调拨_库存明细数据.data   → 库存明细（现有系统代理 / 库存快照）
  dw_temp.h5ccarrier_sf_fee_2027.data   → 顺丰运费（地区需求 / 跨仓溢价）
文件不要求按日期排序；第一列必须是日期（YYYY-MM-DD 开头）。

只读每行开头的日期，约 1 GB/秒。结果按（文件名, 大小, 修改时间）缓存在 <WORK_DIR>/data_scan.json，
文件没变就不重扫。

  ./venv/bin/python offline/ingest/scan_files.py            # 扫描新文件 / 变过的文件并打印覆盖
  ./venv/bin/python offline/ingest/scan_files.py --force    # 全部重扫
"""
import argparse
import calendar
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from offline import settings     # noqa: E402

BLOCK = 64 << 20
KINDS = [("sales", "销售明细", "销售明细"), ("inventory", "库存明细", "库存明细"), ("freight", "sf_fee", "顺丰运费")]
KIND_LABEL = {k: l for k, _, l in KINDS} | {"other": "其他（训练不用）"}
# 各类文件的列数（与离线构建脚本读取的列位置对应）；对不上说明导出格式变了
COLUMNS = {"sales": 23, "inventory": 19, "freight": 47}
CACHE_NAME = "data_scan.json"


def kind_of(name):
    for k, key, _ in KINDS:
        if key in name:
            return k
    return "other"


def scan_file(path, on_progress=None):
    """→ {months: {"2026-09": {"rows", "days", "last_day"}}, columns, bad_rows}。"""
    keys, cnts = [], []
    rest, ncols, bad = b"", None, 0
    digits = [0, 1, 2, 3, 5, 6, 8, 9]
    with open(path, "rb") as f:
        while True:
            buf = f.read(BLOCK)
            if not buf and not rest:
                break
            # 每次处理到最后一个换行符为止，剩下的半行并入下一块；所以 data 总是从行首开始
            data = rest + buf
            if buf:
                cut = data.rfind(b"\n")
                if cut < 0:
                    rest = data
                    continue
                rest, data = data[cut + 1:], data[:cut + 1]
            else:
                rest = b""                              # 文件末尾没有换行符的最后一行
            if ncols is None:
                end = data.find(b"\n")
                ncols = data[:end if end >= 0 else None].count(b"\t") + 1
            a = np.frombuffer(data, dtype=np.uint8)
            starts = np.concatenate([[0], np.flatnonzero(a == 10)[:-1] + 1]).astype(np.int64)
            starts = starts[starts + 10 <= len(a)]
            if len(starts):
                s = a[starts[:, None] + np.arange(10)].astype(np.int32) - 48
                ok = (s[:, 4] == -3) & (s[:, 7] == -3) & np.all((s[:, digits] >= 0) & (s[:, digits] <= 9), axis=1)
                bad += int((~ok).sum())
                s = s[ok]
                key = ((s[:, 0] * 1000 + s[:, 1] * 100 + s[:, 2] * 10 + s[:, 3]) * 100 + s[:, 5] * 10 + s[:, 6]) * 100 \
                    + s[:, 8] * 10 + s[:, 9]
                u, c = np.unique(key, return_counts=True)
                keys.append(u)
                cnts.append(c)
            if on_progress:
                on_progress(len(buf))
            if not buf:
                break
    out = {}
    if keys:
        k = np.concatenate(keys)
        c = np.concatenate(cnts)
        u, inv = np.unique(k, return_inverse=True)
        tot = np.bincount(inv, weights=c).astype(np.int64)
        for day, n in zip(u.tolist(), tot.tolist()):
            y, md = divmod(day, 10000)
            m, d = divmod(md, 100)
            if not (2000 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31):
                bad += n
                continue
            x = out.setdefault(f"{y}-{m:02d}", {"rows": 0, "days": 0, "last_day": 0})
            x["rows"] += n
            x["days"] += 1
            x["last_day"] = max(x["last_day"], d)
    return {"months": dict(sorted(out.items())), "columns": ncols, "bad_rows": bad}


def month_complete(month, info):
    """这个月的数据是否到月底（最后一天距月底不超过 1 天）。"""
    y, m = map(int, month.split("-"))
    return info["last_day"] >= calendar.monthrange(y, m)[1] - 1


def load_cache(work_dir=None):
    p = Path(work_dir or settings.WORK_DIR) / CACHE_NAME
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_cache(cache, work_dir=None):
    p = Path(work_dir or settings.WORK_DIR) / CACHE_NAME
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def listing(raw_dir=None):
    """原始目录里的 .data 文件 → [(Path, size, mtime)]。"""
    d = Path(raw_dir or settings.RAW_DIR)
    if not d.exists():
        return []
    return [(p, p.stat().st_size, int(p.stat().st_mtime)) for p in sorted(d.glob("*.data")) if p.is_file()]


def stale(cache, raw_dir=None, force=False):
    """需要（重新）扫描的文件。"""
    return [(p, size, mt) for p, size, mt in listing(raw_dir)
            if force or (c := cache.get(p.name)) is None or c["size"] != size or c["mtime"] != mt]


def scan(raw_dir=None, work_dir=None, force=False, on_file=None, on_progress=None):
    """扫描新文件 / 变过的文件，删除已不存在的文件记录，返回最新缓存。"""
    cache = load_cache(work_dir)
    names = {p.name for p, _, _ in listing(raw_dir)}
    for n in [n for n in cache if n not in names]:
        del cache[n]
    for p, size, mt in stale(cache, raw_dir, force):
        if on_file:
            on_file(p.name, size)
        t = time.time()
        r = scan_file(p, on_progress)
        k = kind_of(p.name)
        cache[p.name] = {"size": size, "mtime": mt, "kind": k, **r, "elapsed_sec": round(time.time() - t, 1),
                         "scanned_at": datetime.now().isoformat(timespec="seconds"),
                         "format_ok": k == "other" or r["columns"] == COLUMNS[k]}
        save_cache(cache, work_dir)
    save_cache(cache, work_dir)
    return cache


def main():
    ap = argparse.ArgumentParser(description="扫描原始数据目录")
    ap.add_argument("--force", action="store_true", help="全部重扫")
    args = ap.parse_args()
    cache = scan(force=args.force, on_file=lambda n, s: print(f"  扫描 {n}（{s / 1e9:.1f} GB）", flush=True))
    for n, c in sorted(cache.items(), key=lambda x: (x[1]["kind"], min(x[1]["months"] or ["9999"]))):
        ms = list(c["months"])
        cover = f"{ms[0]} ~ {ms[-1]}（{len(ms)} 个月）" if ms else "无有效日期"
        print(f"{KIND_LABEL[c['kind']]:8s} {n:44s} {cover}{'' if c['format_ok'] else '  ⚠️ 列数不对'}")


if __name__ == "__main__":
    main()
