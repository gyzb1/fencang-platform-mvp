"""
训练数据集：扫描原始数据目录、按页面上的选择生成本次训练的离线配置、检查选择是否可用、判断哪些数据步骤要重建。

约定：新数据直接放进原始数据目录（FENCANG_RAW_DIR，缺省 data/），文件名带类型关键字
（销售明细 / 库存明细 / sf_fee），在「模型 → 训练新模型」里点「扫描」后即可选用。扫描逻辑见 offline/ingest/scan_files.py。

页面上的选择（ModelRun.options）：
  files    {sales: [...], inventory: [...], snapshot: "...", freight: [...]}
  windows  {feature_to, target_from, target_to, test_from, test_to,
            validation: {mode: "random", share} | {mode: "time", from, to}}     月份均为 "YYYY-MM"
特征期固定为 feature_to 往前 12 个月（线上推理取最近 12 个月）。其余窗口由这些推出：
  SKU 尺码分布 = 目标期；品类尺码分布截至目标期末；现有系统代理只用测试期开始前的库存（防泄漏）。
"""
import json
import threading
from datetime import datetime
from pathlib import Path

from offline import windows as W
from offline.common import SIGNED_STEPS, step_signatures
from offline.ingest import scan_files as S

from .. import settings

CACHE_DIR = None          # 由 runner 设置（与离线工作目录一致）
WORK_DIR = None
MARK = "data_signature.json"
OVERLAP_SHARE = 0.99      # 同一月份主来源文件的行占比低于此值 → 多个文件重复覆盖（与 ingest/sales_monthly 一致）
STEP_REASON = {"sales": "月度销量", "size": "尺码分布", "inventory": "库存（现有系统代理 / 库存快照）",
               "logistics": "物流与地区需求"}

_scan_lock = threading.Lock()
_scan = {"running": False, "current": None, "files_done": 0, "files_total": 0, "bytes_done": 0, "bytes_total": 0,
         "started_at": None, "finished_at": None, "error": None}


# ---------------------------------------------------------------- 扫描
def scan_state():
    return dict(_scan)


def start_scan(force=False):
    """后台扫描新文件 / 变过的文件（force 时全部重扫）。已在扫描时直接返回 False。"""
    with _scan_lock:
        if _scan["running"]:
            return False
        todo = S.stale(S.load_cache(WORK_DIR), settings.RAW_DIR, force)
        _scan.update(running=True, current=None, files_done=0, files_total=len(todo), bytes_done=0,
                     bytes_total=sum(s for _, s, _ in todo), started_at=datetime.now().isoformat(timespec="seconds"),
                     finished_at=None, error=None)

    def on_file(name, size):
        if _scan["current"] is not None:
            _scan["files_done"] += 1
        _scan["current"] = name

    def on_progress(n):
        _scan["bytes_done"] += n

    def run():
        try:
            S.scan(settings.RAW_DIR, WORK_DIR, force, on_file, on_progress)
        except Exception as e:          # noqa: BLE001 —— 显示在页面上
            _scan["error"] = f"{type(e).__name__}: {e}"
        finally:
            _scan.update(running=False, current=None, files_done=_scan["files_total"],
                         finished_at=datetime.now().isoformat(timespec="seconds"))
    threading.Thread(target=run, daemon=True, name="data-scan").start()
    return True


def files():
    """原始目录里的文件 + 扫描结果（未扫描 / 扫描后有变动的标出来）。"""
    cache = S.load_cache(WORK_DIR)
    out = []
    for p, size, mt in S.listing(settings.RAW_DIR):
        c = cache.get(p.name)
        fresh = c is not None and c["size"] == size and c["mtime"] == mt
        row = {"name": p.name, "kind": S.kind_of(p.name), "kind_label": S.KIND_LABEL[S.kind_of(p.name)],
               "size": size, "modified": datetime.fromtimestamp(mt).isoformat(timespec="seconds"),
               "scanned": fresh, "months": None}
        if fresh:
            ms = c["months"]
            keys = list(ms)
            row.update(months=ms, first=keys[0] if keys else None, last=keys[-1] if keys else None,
                       rows=sum(x["rows"] for x in ms.values()), format_ok=c["format_ok"], columns=c["columns"],
                       scanned_at=c["scanned_at"], gaps=_gaps(keys),
                       last_complete=bool(keys) and S.month_complete(keys[-1], ms[keys[-1]]),
                       last_date=f'{keys[-1]}-{ms[keys[-1]]["last_day"]:02d}' if keys else None)
        out.append(row)
    return out


def _gaps(keys):
    if not keys:
        return []
    have = {W.ym(k) for k in keys}
    return [W.label(v) for v in range(min(have), max(have) + 1) if v not in have]


# ---------------------------------------------------------------- 选择 → 离线配置
def _by_name():
    return {f["name"]: f for f in files()}


def _first(f):
    return W.ym(f["first"]) if f.get("first") else 10 ** 9


def derive(options):
    """页面选择 → 各窗口（年*12+月）。"""
    w = options["windows"]
    ft = W.ym(w["feature_to"])
    v = w.get("validation") or {"mode": "random", "share": 0.2}
    val = {"mode": "random", "share": float(v.get("share", 0.2))} if v.get("mode") != "time" else \
        {"mode": "time", "span": (W.ym(v["from"]), W.ym(v["to"]))}
    test = (W.ym(w["test_from"]), W.ym(w["test_to"]))
    target = (W.ym(w["target_from"]), W.ym(w["target_to"]))
    return {"feature": (ft - W.FEATURE_MONTHS + 1, ft), "target": target, "validation": val, "test": test,
            "size_sku": target, "size_until": target[1], "current_system_cutoff": W.month_end(test[0] - 1)}


def offline_config(base, options, by_name=None):
    """在缺省离线配置上套用本次选择，生成本次训练的 offline.json。"""
    by_name = by_name or _by_name()
    d = derive(options)
    fs = options["files"]
    order = lambda names: sorted(names, key=lambda n: (_first(by_name.get(n, {})), n))
    sales = order(fs["sales"])
    cut = W.ym(d["current_system_cutoff"])
    off = json.loads(json.dumps(base))
    off["sales_files"] = sales
    # 尺码分布只看目标期末及以前的销量；没有这段时间数据的文件不用读
    off["size_history_files"] = [n for n in sales if _first(by_name.get(n, {})) <= d["size_until"]]
    off["current_system_inventory_files"] = [n for n in order(fs["inventory"]) if _first(by_name.get(n, {})) <= cut]
    off["snapshot_inventory_file"] = fs["snapshot"]
    off["sf_fee_files"] = order(fs["freight"])
    val = d["validation"]
    off["windows"] = {
        "_说明": "平台按页面选择生成，口径见 offline/windows.py",
        "train_feature_months": W.spec(*d["feature"]), "train_target_months": W.spec(*d["target"]),
        "validation": {"mode": "random", "share": val["share"]} if val["mode"] == "random"
        else {"mode": "time", "months": W.spec(*val["span"])},
        "backtest_months": W.spec(*d["test"]), "sku_size_months": W.spec(*d["size_sku"]),
        "category_size_until": W.label(d["size_until"]), "current_system_cutoff": d["current_system_cutoff"],
    }
    return off


def options_from_offline(off):
    """离线配置 → 页面选择（缺省值：沿用命令行流水线的配置）。"""
    w = W.normalize(off["windows"])
    v = w["validation"]
    return {"files": {"sales": list(off["sales_files"]),
                      "inventory": sorted(set(off["current_system_inventory_files"]) | {off["snapshot_inventory_file"]}),
                      "snapshot": off["snapshot_inventory_file"], "freight": list(off["sf_fee_files"])},
            "windows": {"feature_to": W.label(w["feature"][1]), "target_from": W.label(w["target"][0]),
                        "target_to": W.label(w["target"][1]), "test_from": W.label(w["test"][0]),
                        "test_to": W.label(w["test"][1]),
                        "validation": {"mode": "random", "share": v.get("share", 0.2)} if v["mode"] == "random"
                        else {"mode": "time", "from": W.label(v["span"][0]), "to": W.label(v["span"][1])}}}


def suggest(test_months=3, share=0.2):
    """按最新数据排布：选全部可用文件；测试期 = 最近 test_months 个完整月，目标期 = 之前 12 个月，特征期 = 再之前 12 个月。"""
    fl = [f for f in files() if f["scanned"] and f.get("format_ok") and f.get("first")]
    sales, seen = [], {}
    for f in sorted([f for f in fl if f["kind"] == "sales"], key=_first):
        big = {m for m, x in f["months"].items() if x["rows"] >= 1000}
        if big & set(seen):            # 与已选文件重复覆盖同一月份 → 不自动选，留给用户判断
            continue
        sales.append(f["name"])
        for m, x in f["months"].items():
            seen[m] = x
    inv = [f for f in fl if f["kind"] == "inventory"]
    freight = [f["name"] for f in fl if f["kind"] == "freight"]
    if not sales or not inv:
        return None
    keys = sorted(seen, key=W.ym)
    last = W.ym(keys[-1])
    if not S.month_complete(keys[-1], seen[keys[-1]]):
        last -= 1                      # 最后一个月不完整，不放进测试期
    test = (last - test_months + 1, last)
    target = (test[0] - 12, test[0] - 1)
    snap = max(inv, key=lambda f: (W.ym(f["last"]), f["months"][f["last"]]["last_day"]))
    return {"files": {"sales": sales, "inventory": [f["name"] for f in sorted(inv, key=_first)], "snapshot": snap["name"],
                      "freight": freight},
            "windows": {"feature_to": W.label(target[0] - 1), "target_from": W.label(target[0]),
                        "target_to": W.label(target[1]), "test_from": W.label(test[0]), "test_to": W.label(test[1]),
                        "validation": {"mode": "random", "share": share}}}


# ---------------------------------------------------------------- 检查
def check(options):
    """→ (issues, info)。issues = {"files": {errors, warnings}, "windows": {...}}，按页面步骤分开；
    info 给页面显示：各窗口、数据覆盖、派生口径。"""
    issues = {k: {"errors": [], "warnings": []} for k in ("files", "windows")}
    fe, fw = issues["files"]["errors"], issues["files"]["warnings"]
    we, ww = issues["windows"]["errors"], issues["windows"]["warnings"]
    by_name = _by_name()
    fs = options["files"]
    fs = {**fs, "sales": list(dict.fromkeys(fs["sales"])), "inventory": list(dict.fromkeys(fs["inventory"])),
          "freight": list(dict.fromkeys(fs["freight"]))}
    try:
        d = derive(options)
    except (ValueError, KeyError, AttributeError):
        we.append("月份格式应为 YYYY-MM")
        return issues, None

    def picked(names, kind, label):
        out = []
        for n in names:
            f = by_name.get(n)
            if f is None:
                fe.append(f"找不到文件 {n}（已从原始数据目录移走？）")
            elif not f["scanned"]:
                fe.append(f"{n} 还没扫描（或扫描后文件有变动），请先点「扫描新文件」")
            elif f["kind"] != kind:
                fe.append(f"{n} 不是{label}文件")
            elif not f["format_ok"]:
                fe.append(f"{n} 的列数是 {f['columns']}，{label}应为 {S.COLUMNS[kind]} 列，导出格式可能变了")
            else:
                out.append(f)
        return out

    sales = picked(fs["sales"], "sales", "销售明细")
    inv = picked(fs["inventory"], "inventory", "库存明细")
    picked(fs["freight"], "freight", "顺丰运费")
    snap = [by_name[fs["snapshot"]]] if fs.get("snapshot") in by_name and by_name[fs["snapshot"]].get("months") else []
    if not fs["sales"]:
        fe.append("至少选一个销售明细文件")
    if not fs["inventory"]:
        fe.append("至少选一个库存明细文件（训练样本要求有库存记录，回测要用库存做现有系统对照）")
    if not fs.get("snapshot"):
        fe.append("选一个库存明细文件作为库存快照")
    elif fs["snapshot"] not in fs["inventory"]:
        fe.append("库存快照文件要在已选的库存明细里")
    if not fs["freight"]:
        fe.append("至少选一个顺丰运费文件（地区需求与跨仓溢价）")

    # 销售：同一月份不能在多个文件里都有大量数据（会重复计数）
    cover = {}
    for f in sales:
        for m, x in f["months"].items():
            cover.setdefault(m, []).append((x["rows"], f["name"], x))
    dup = {}
    for m, srcs in sorted(cover.items(), key=lambda kv: W.ym(kv[0])):
        if len(srcs) > 1:
            srcs.sort(key=lambda x: -x[0])
            if srcs[0][0] / sum(x[0] for x in srcs) < OVERLAP_SHARE:
                dup.setdefault(tuple(sorted(x[1] for x in srcs)), []).append(m)
    for names, ms in dup.items():
        fe.append(f"{'、'.join(names)} 都含有 {_short(ms)} 的销售数据，会重复计数；只保留其中一个文件")
    have = {W.ym(m) for m in cover}

    def need(span, label):
        miss = [W.label(v) for v in W.months(*span) if v not in have]
        if miss and sales:
            we.append(f"{label}缺少销售数据：{_short(miss)}")
        return [W.label(v) for v in W.months(*span) if v in have and not _complete(W.label(v), cover[W.label(v)])]

    feature, target, test, val = d["feature"], d["target"], d["test"], d["validation"]
    partial = need(feature, "特征期") + need(target, "目标期") + need(test, "测试期")
    if target[1] < target[0]:
        we.append("目标期结束月不能早于开始月")
    if test[1] < test[0]:
        we.append("测试期结束月不能早于开始月")
    if target[0] <= feature[1]:
        we.append("目标期要在特征期之后（模型用特征期的销量预测目标期的各仓占比）")
    elif target[0] > feature[1] + 1:
        ww.append(f"特征期与目标期之间空了 {target[0] - feature[1] - 1} 个月；线上是用最近 12 个月预测接下来的占比，建议紧挨着")
    if 0 < target[1] - target[0] + 1 < 6:
        ww.append("目标期不到 6 个月，各仓占比受季节影响大，模型可能不稳定")
    if test[0] <= target[1] and test[1] >= feature[0]:
        ww.append("测试期与训练用的月份重叠，回测满足率会偏乐观；建议测试期放在目标期之后")
    if val["mode"] == "time":
        vs = val["span"]
        if vs[1] < vs[0]:
            we.append("验证期结束月不能早于开始月")
        partial += need((vs[0] - W.FEATURE_MONTHS, vs[1]), "验证期（含之前 12 个月特征）")
        if vs[0] <= target[1] and vs[1] >= target[0]:
            we.append("验证期与目标期重叠：验证期的销量参与了训练，验证结果没有意义")
        elif vs[1] < target[0]:
            ww.append("验证期在目标期之前：验证的是模型对过去的拟合，不能说明对未来的效果")
        if vs[0] <= test[1] and vs[1] >= test[0]:
            ww.append("验证期与测试期重叠，两者的结果不是相互独立的")
    elif not 0.05 <= val["share"] <= 0.5:
        we.append("随机留出比例应在 5%–50% 之间")
    if partial:
        ww.append(f"这些月份的数据不是整月（最后一天离月底超过 1 天）：{_short(sorted(set(partial), key=W.ym))}")

    # 库存：现有系统代理只用测试期开始前的库存
    cut = W.ym(d["current_system_cutoff"])
    inv_months = sorted({W.ym(m) for f in inv for m in f["months"]})
    before = [v for v in inv_months if v <= cut]
    if inv and not before:
        we.append(f"已选的库存明细里没有 {d['current_system_cutoff']} 及以前的数据，无法构建现有系统对照；"
                  "选上更早的库存文件，或把测试期往后挪")
    elif before:
        gaps = [W.label(v) for v in range(before[0], cut + 1) if v not in set(inv_months)]
        if gaps:
            fw.append(f"库存明细缺 {_short(gaps)}：现有系统对照只用到有数据的月份")
    if snap and inv:
        latest = max(inv, key=lambda f: W.ym(f["last"]))
        if W.ym(snap[0]["last"]) < W.ym(latest["last"]):
            fw.append(f"库存快照用的是 {snap[0]['name']}（截至 {snap[0]['last_date']}），比 {latest['name']}"
                      f"（截至 {latest['last_date']}）旧；线上扣库存会用这份快照")
    info = {"feature": W.text(*feature), "target": W.text(*target), "test": W.text(*test),
            "validation": W.text(*val["span"]) if val["mode"] == "time" else None,
            "validation_feature": W.text(val["span"][0] - 12, val["span"][0] - 1) if val["mode"] == "time" else None,
            "size_sku": W.text(*d["size_sku"]), "size_until": W.label(d["size_until"]),
            "current_system_cutoff": d["current_system_cutoff"],
            "snapshot_date": snap[0]["last_date"] if snap else None,
            "coverage": {m: {"rows": sum(x[0] for x in srcs), "complete": _complete(m, srcs),
                             "files": [x[1] for x in srcs]} for m, srcs in cover.items()},
            "inventory_months": [W.label(v) for v in inv_months]}
    return issues, info


def _complete(month, srcs):
    """这个月在任一来源文件里到了月底即算整月。"""
    return any(S.month_complete(month, x) for _, _, x in srcs)


def _short(ms):
    return "、".join(ms) if len(ms) <= 6 else f"{'、'.join(ms[:5])} 等 {len(ms)} 个月"


# ---------------------------------------------------------------- 数据缓存：哪些步骤要重建
def marks():
    """数据缓存里各步骤的输入签名。旧格式（只记仓口径 + 销售文件）按缺省离线配置升级一次。"""
    p = Path(CACHE_DIR) / MARK
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if d.get("version") == 2:
        return d["steps"]
    if "warehouses" in d and "sales_files" in d:
        base = json.loads((settings.PROD / "config" / "offline.json").read_text(encoding="utf-8"))
        if d["sales_files"] != base["sales_files"]:
            return {}
        sig = step_signatures(base, [], settings.RAW_DIR)
        for s in sig.values():
            s["warehouses"] = d["warehouses"]
        sig["logistics"]["sales"]["warehouses"] = d["warehouses"]
        p.write_text(json.dumps({"version": 2, "steps": sig}, ensure_ascii=False), encoding="utf-8")
        return sig
    return {}


def rebuild_steps(off, warehouses, force=False):
    """本次训练要重建的数据步骤 → [(步骤, 原因)]。"""
    if force:
        return [(s, "按你的选择重建") for s in SIGNED_STEPS]
    now = step_signatures(off, warehouses, settings.RAW_DIR)
    old = marks()
    out = []
    for s in SIGNED_STEPS:
        o = old.get(s)
        if o is None:
            out.append((s, "还没有构建过"))
        elif o != now[s]:
            out.append((s, _diff_reason(o, now[s])))
    return out


def _diff_reason(o, n):
    if o.get("warehouses") != n.get("warehouses"):
        return "训练仓口径变了"
    if [f[0] for f in o.get("files", [])] != [f[0] for f in n.get("files", [])]:
        return "选用的文件变了"
    if (o.get("snapshot") or [None])[0] != (n.get("snapshot") or [None])[0]:
        return "库存快照换了文件"
    if o.get("files") != n.get("files") or o.get("snapshot") != n.get("snapshot"):
        return "文件内容有更新（重新导出过）"
    if o.get("sales") != n.get("sales"):
        return "销售数据变了"
    return "时间范围变了"
