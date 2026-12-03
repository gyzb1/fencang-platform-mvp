#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
原始数据文件体检：拿到一份新导出的 .data 就先跑它，确认「这份数据到底是哪个月的、
覆盖多少、口径对不对」，再决定要不要并进缓存。
================================================================================
背景：data/ 下的 dw_temp.调拨_* 是无表头 tab 分隔的裸文件，列含义只写在各脚本的
      USECOLS 里。文件名(数据3/4/5)不带月份，业务口头说的月份**不一定等于**文件
      实际内容——2026-09-01 那批「8月数据」里，销售文件实际是 2026-06 的重导。
      本脚本的作用就是用文件自己的内容说话。

支持三种文件，按首行字段数自动识别（也可 --type 强制）：
  sales      23 列  销售明细   列义同 prepare_data.py USECOLS
  inventory  19 列  库存明细   列义同 build_inventory_snapshot.py COLS
  transfer    9 列  调拨明细   列义同 experiment_june_transfer_validation.py

口径说明：
  · 仓库白名单/合并规则取自 config/seed/warehouses.json（9039鄂州→9031荆门 等），
    与月度销量构建同源，避免这里报的分仓数字和缓存对不上。
  · 销售件数一律按 sales_qty>0 统计（退货行单独报，不混入），与 prepare_data 一致。
  · 日期列全部按**文件内容**统计，不做任何推断或补全。

用法：
    # 文件名相对 FENCANG_RAW_DIR，也可给绝对路径
    ./venv/bin/python offline/ingest/inspect_data_file.py dw_temp.调拨_销售明细数据5.data
    ./venv/bin/python offline/ingest/inspect_data_file.py <文件> --sample 2000000   # 快速抽查前N行
    ./venv/bin/python offline/ingest/inspect_data_file.py <文件> --vs-cache         # 与月度销量缓存对照
    ./venv/bin/python offline/ingest/inspect_data_file.py <文件> --csv <目录>
"""
import argparse
from collections import Counter
from datetime import datetime
from pathlib import Path
import sys

import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))

from offline import settings                # noqa: E402
from offline.common import WarehouseMap     # noqa: E402

_WH = WarehouseMap()
WAREHOUSE_MERGE = _WH.code_merge
SHORT = _WH.short
CHUNK = 500_000

SCHEMA = {
    "sales": dict(ncols=23,
                  usecols=[0, 2, 3, 4, 7, 10, 13, 16, 22],
                  names=["date", "natural_month", "wh_code", "wh_name", "sku",
                         "dalei", "first_entry_date", "qty", "size"]),
    "inventory": dict(ncols=19,
                      usecols=[0, 2, 3, 6, 9, 11, 14, 16, 18],
                      names=["date", "natural_month", "sku", "dalei", "brand",
                             "wh_name", "stock_type", "stock", "size"]),
    "transfer": dict(ncols=9,
                     usecols=list(range(9)),
                     names=["date", "ttype", "flag", "sku", "from_wh", "to_wh",
                            "qty", "status", "size"]),
}


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}", flush=True)


def detect_type(path: Path) -> str:
    with path.open("r", encoding="utf-8", errors="replace") as f:
        n = len(f.readline().rstrip("\n").split("\t"))
    for k, v in SCHEMA.items():
        if v["ncols"] == n:
            return k
    raise SystemExit(f"无法识别的列数 {n}，请用 --type 指定（sales/inventory/transfer）")


def read_chunks(path: Path, kind: str, sample: int | None):
    s = SCHEMA[kind]
    reader = pd.read_csv(path, sep="\t", header=None, usecols=s["usecols"],
                         names=s["names"], dtype=str, chunksize=CHUNK,
                         on_bad_lines="skip")
    seen = 0
    for ch in reader:
        if sample and seen + len(ch) > sample:
            ch = ch.iloc[: sample - seen]
        seen += len(ch)
        yield ch
        if sample and seen >= sample:
            break


def _fmt_table(title, df):
    print(f"\n── {title} " + "─" * max(0, 60 - len(title)))
    print(df.to_string())


def profile(path: Path, kind: str, sample=None):
    """返回 (总行数, 各维度统计表 dict)。一次遍历同时累计所有维度。"""
    total = 0
    by_daymon = Counter()          # 出库/库存日期 → 年月
    by_day = Counter()             # 年月日（只留首末用）
    nat_cross = Counter()          # (date年月, natural_month) 交叉，查口径漂移
    by_wh = Counter()              # 仓 → 行数
    wh_qty = Counter()             # 仓 → 件数
    dalei_qty = Counter()
    size_qty = Counter()
    skus = set()
    qty_pos = qty_nonpos = 0
    qty_sum = 0.0
    extra = Counter()              # 库存类型 / 调拨类型
    day_stock = Counter()          # 库存：每日「正常库存」结余（库存是日快照，跨天求和无意义）
    lane = Counter()               # 调拨 from→to
    bad_date = bad_sku = 0

    for ch in read_chunks(path, kind, sample):
        total += len(ch)
        d = ch["date"].astype(str)
        bad_date += int((~d.str.match(r"\d{4}-\d{2}-\d{2}")).sum())
        ym = d.str[:7]
        by_daymon.update(ym.value_counts().to_dict())
        by_day.update(d.str[:10].value_counts().to_dict())
        if "natural_month" in ch.columns:
            nat_cross.update(pd.Series(list(zip(ym, ch["natural_month"].astype(str))))
                             .value_counts().to_dict())

        sku = ch["sku"].astype(str)
        bad_sku += int(sku.isin(["\\N", "", "N", "nan"]).sum())
        skus.update(sku[~sku.isin(["\\N", "", "N", "nan"])].unique())

        if kind == "sales":
            q = pd.to_numeric(ch["qty"], errors="coerce").fillna(0)
            qty_pos += int((q > 0).sum()); qty_nonpos += int((q <= 0).sum())
            qty_sum += float(q[q > 0].sum())
            code = pd.to_numeric(ch["wh_code"], errors="coerce")
            wh = code.map(WAREHOUSE_MERGE)
            key = wh.map(SHORT).fillna(ch["wh_name"].astype(str) + "(非EC)")
            by_wh.update(key.value_counts().to_dict())
            wh_qty.update(q[q > 0].groupby(key[q > 0]).sum().to_dict())
            dalei_qty.update(q[q > 0].groupby(ch["dalei"].astype(str)[q > 0]).sum().to_dict())
            size_qty.update(q[q > 0].groupby(ch["size"].astype(str)[q > 0]).sum().to_dict())
        elif kind == "inventory":
            q = pd.to_numeric(ch["stock"], errors="coerce").fillna(0)
            qty_sum += float(q.sum())
            extra.update(ch["stock_type"].astype(str).value_counts().to_dict())
            ok = ch["stock_type"].astype(str) == "正常库存"
            day_stock.update(q[ok].groupby(d[ok].str[:10]).sum().to_dict())
            by_wh.update(ch["wh_name"].astype(str).value_counts().to_dict())
            wh_qty.update(q.groupby(ch["wh_name"].astype(str)).sum().to_dict())
            dalei_qty.update(q.groupby(ch["dalei"].astype(str)).sum().to_dict())
        else:  # transfer
            q = pd.to_numeric(ch["qty"], errors="coerce").fillna(0)
            qty_sum += float(q.sum())
            extra.update((ch["ttype"].astype(str) + " / " + ch["status"].astype(str))
                         .value_counts().to_dict())
            f = pd.to_numeric(ch["from_wh"], errors="coerce").map(WAREHOUSE_MERGE).map(SHORT)
            t = pd.to_numeric(ch["to_wh"], errors="coerce").map(WAREHOUSE_MERGE).map(SHORT)
            lane.update(q.groupby(f.fillna("外部") + "→" + t.fillna("外部")).sum().to_dict())

    return dict(total=total, by_daymon=by_daymon, by_day=by_day, nat_cross=nat_cross,
                by_wh=by_wh, wh_qty=wh_qty, dalei_qty=dalei_qty, size_qty=size_qty,
                skus=len(skus), qty_pos=qty_pos, qty_nonpos=qty_nonpos, qty_sum=qty_sum,
                extra=extra, lane=lane, bad_date=bad_date, bad_sku=bad_sku,
                day_stock=day_stock)


def report(path: Path, kind: str, r: dict, outdir: Path | None):
    size_gb = path.stat().st_size / 1e9
    print("=" * 68)
    print(f"文件：{path.name}")
    print(f"类型：{kind}    大小：{size_gb:.2f} GB    行数：{r['total']:,}")
    print(f"修改时间：{datetime.fromtimestamp(path.stat().st_mtime):%Y-%m-%d %H:%M}")
    print("=" * 68)

    mon = pd.DataFrame(sorted(r["by_daymon"].items()), columns=["年月", "行数"])
    days = sorted(r["by_day"])
    print(f"\n★ 日期覆盖：{days[0]} ~ {days[-1]}    共 {len(days)} 天    "
          f"跨 {len(mon)} 个月")
    _fmt_table("按年月行数", mon.assign(占比=lambda x: (x.行数 / r["total"]).map("{:.1%}".format)))
    if len(mon) == 1:
        print(f"  → 该文件只含 {mon.iloc[0]['年月']} 一个月")

    exp_days = pd.Period(days[-1][:7], "M").days_in_month
    if len(mon) == 1 and len(days) < exp_days:
        print(f"  ⚠️  该月应有 {exp_days} 天，文件只有 {len(days)} 天，可能是**未导完的部分月**")

    if r["nat_cross"]:
        cross = pd.DataFrame([(a, b, c) for (a, b), c in r["nat_cross"].items()],
                             columns=["日期年月", "自然月字段", "行数"]).sort_values("行数", ascending=False)
        mism = cross[cross["日期年月"].str[5:7] != cross["自然月字段"].str.zfill(2)]
        print(f"\n★ 日期月 vs 自然月字段：{'完全一致' if mism.empty else f'有 {int(mism.行数.sum()):,} 行不一致'}")
        if not mism.empty:
            _fmt_table("不一致明细(缓存按自然月归月，此处不一致会导致归月漂移)", mism.head(10))

    print(f"\n★ SKU 去重数：{r['skus']:,}    异常SKU行(\\N/空)：{r['bad_sku']:,}    "
          f"非法日期行：{r['bad_date']:,}")

    if kind == "sales":
        print(f"★ 销量：正向行 {r['qty_pos']:,}（{r['qty_sum']:,.0f} 件）    "
              f"退货/零行 {r['qty_nonpos']:,}（按 prepare_data 口径不计入）")
        t = pd.DataFrame({"行数": pd.Series(r["by_wh"]), "件数": pd.Series(r["wh_qty"])}).fillna(0)
        t["件数占比"] = (t["件数"] / t["件数"].sum()).map("{:.1%}".format)
        _fmt_table("按仓(EC仓已按生产规则合并)", t.astype({"行数": int, "件数": int}).sort_values("件数", ascending=False))
        ec = sum(v for k, v in r["wh_qty"].items() if k in SHORT.values())
        print(f"  EC 5仓件数占比：{ec / r['qty_sum']:.1%}")
        _fmt_table("按大类件数", pd.Series(r["dalei_qty"]).sort_values(ascending=False).astype(int).to_frame("件数"))
        _fmt_table("按尺码件数 Top15", pd.Series(r["size_qty"]).sort_values(ascending=False).head(15).astype(int).to_frame("件数"))
    elif kind == "inventory":
        # 库存是**每日快照**，跨天求和没有业务含义（31天会把同一批货数31遍），
        # 所以这里报最后一天的结余，并给出日结余曲线看月内趋势。
        ds = pd.Series(r["day_stock"]).sort_index()
        if len(ds):
            print(f"★ 正常库存结余（末日 {ds.index[-1]}）：{ds.iloc[-1]:,.0f} 件"
                  f"    月内日均 {ds.mean():,.0f}    最低 {ds.min():,.0f} / 最高 {ds.max():,.0f}")
            _fmt_table("正常库存日结余（每5天抽样）", ds.iloc[::5].astype(int).to_frame("件数"))
        print(f"(参考)全部状态×全部天数的机械求和：{r['qty_sum']:,.0f}——跨天累加，无业务含义，勿引用")
        _fmt_table("库存类型分布(行数)", pd.Series(r["extra"]).sort_values(ascending=False).astype(int).to_frame("行数"))
        _fmt_table("按仓库名(原始名，未合并)", pd.DataFrame(
            {"行数": pd.Series(r["by_wh"]), "库存量": pd.Series(r["wh_qty"])}).fillna(0).astype(int).sort_values("库存量", ascending=False))
    else:
        print(f"★ 调拨件数合计：{r['qty_sum']:,.0f}")
        _fmt_table("调拨类型 / 状态", pd.Series(r["extra"]).sort_values(ascending=False).astype(int).to_frame("行数"))
        _fmt_table("调拨路径件数 Top20", pd.Series(r["lane"]).sort_values(ascending=False).head(20).astype(int).to_frame("件数"))

    if outdir:
        outdir.mkdir(parents=True, exist_ok=True)
        mon.to_csv(outdir / "按年月.csv", index=False, encoding="utf-8-sig")
        pd.Series(r["by_day"]).sort_index().to_frame("行数").to_csv(
            outdir / "按天.csv", encoding="utf-8-sig")
        pd.DataFrame({"行数": pd.Series(r["by_wh"]), "数量": pd.Series(r["wh_qty"])}).to_csv(
            outdir / "按仓.csv", encoding="utf-8-sig")
        print(f"\n✅ 明细表已写入 {outdir}")


def vs_cache(r: dict, cache_path: Path, kind: str):
    """把文件里的月度件数和现有缓存对一下，判断这份数据是不是真的「新」。"""
    if kind != "sales":
        print("\n(--vs-cache 目前只对销售文件有意义，已跳过)")
        return
    m = pd.read_pickle(cache_path)
    cov = f"{m.year.max()}-{m[m.year == m.year.max()].month.max()}"
    print(f"\n★ 与缓存 {cache_path.name} 对照（缓存覆盖至 {cov}）")
    rows = []
    for ym in sorted(r["by_daymon"]):
        y, mm = ym.split("-")
        c = m[(m.year == int(y)) & (m.month == mm)]["sales_qty"].sum()
        rows.append({"年月": ym, "缓存件数": int(c),
                     "状态": "缓存已有该月 → 本文件是重复导出/修订" if c > 0 else "缓存没有 → 真增量"})
    print(pd.DataFrame(rows).to_string(index=False))
    print("  注：文件件数含全部仓，缓存只含EC 5仓，两边件数不能直接相减；这里只看该月在缓存中是否存在。")


def main():
    ap = argparse.ArgumentParser(description="原始 .data 文件体检")
    ap.add_argument("file", help="原始 .data 文件名（相对 FENCANG_RAW_DIR）或绝对路径")
    ap.add_argument("--type", choices=list(SCHEMA), help="强制指定文件类型，默认按列数自动识别")
    ap.add_argument("--sample", type=int, help="只扫前 N 行做快速抽查（默认全量）")
    ap.add_argument("--vs-cache", nargs="?", const=str(settings.CACHE_DIR / "warehouse_monthly.pkl"),
                    help="与月度销量缓存对照，判断是否真增量（不给路径则用工作目录的缓存）")
    ap.add_argument("--csv", help="把明细表导出到该目录")
    a = ap.parse_args()

    path = Path(a.file)
    if not path.is_absolute():
        path = settings.RAW_DIR / a.file
    if not path.exists():
        raise SystemExit(f"文件不存在：{path}")

    kind = a.type or detect_type(path)
    log(f"识别类型：{kind}（{SCHEMA[kind]['ncols']} 列）"
        + ("  [抽样模式]" if a.sample else "  [全量扫描]"))
    r = profile(path, kind, a.sample)
    report(path, kind, r, Path(a.csv) if a.csv else None)
    if a.vs_cache:
        cp = Path(a.vs_cache)
        vs_cache(r, cp, kind)


if __name__ == "__main__":
    main()
