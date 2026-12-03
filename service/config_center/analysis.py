"""
配置分析：发布前校验、某仓被哪些配置引用、按交货日预览生效结果、两个快照的差异。

全部是纯函数（输入快照，输出 JSON 可序列化的结构），页面和发布流程共用。
"""
from datetime import date, timedelta

import numpy as np

from fencang_core.model import PARTICIPATING
from fencang_core.rules import coverage_transfer, lifecycle

from .snapshot import STATUSES, ratio_fallback, side_whs, to_core



# ---------------------------------------------------------------- 引用
def references(snap, wh):
    """引用 wh 的全部配置。follow=True 表示 wh 停止分货后该引用自动跟随继任仓。"""
    refs = []
    fb = snap["qfl_fallback"]
    for field, label in (("main_wh", "主仓"), ("sub_wh", "副仓")):
        if fb[field] == wh:
            refs.append({"kind": "起分量兜底", "item": "起分量兜底", "field": label, "follow": True})
    if float(ratio_fallback(snap)["fixed"].get(wh, 0)) > 0:
        refs.append({"kind": "兜底比例", "item": "兜底固定比例", "field": "份额", "follow": True})
    for r in snap["merge_rules"]:
        for field, label in (("from_wh", "原仓"), ("to_wh", "承接仓")):
            if r[field] == wh:
                refs.append({"kind": "品类临时规则", "item": r["label"], "field": label, "follow": True})
    for r in snap["supplier_rules"]:
        if r["wh"] == wh:
            refs.append({"kind": "供应商直发", "item": r["label"], "field": "去向仓", "follow": True})
    for c in snap["coverage_changes"]:
        for side, label in (("from", "原发货方"), ("to", "承接方")):
            if wh in side_whs(snap, c[side]):
                refs.append({"kind": "覆盖变更", "item": c["label"], "field": label, "follow": True})
    for w in snap["warehouses"]:
        if w["name"] == wh:
            continue
        for field, label in (("successor", "继任仓"), ("size_profile", "尺码参考仓")):
            if w.get(field) == wh:
                refs.append({"kind": "仓库", "item": w["name"], "field": label, "follow": False})
        if wh in (w.get("backup") or []):
            refs.append({"kind": "仓库", "item": w["name"], "field": "替补仓", "follow": False})
    return refs


# ---------------------------------------------------------------- 校验
def validate(snap, model_whs, today=None, max_lead=3):
    """返回 {errors: [...], warnings: [...]}；有 error 不能发布。

    model_whs：当前模型训练时的仓（模型给它们出比例，配置里不能删，只能改状态）。
    """
    today = today or date.today()
    errors, warnings = [], []
    names = [w["name"] for w in snap["warehouses"]]
    by_name = {w["name"]: w for w in snap["warehouses"]}

    dup = {n for n in names if names.count(n) > 1}
    if dup:
        errors.append(f"仓库名称重复：{'、'.join(sorted(dup))}")
    for m in model_whs:
        if m not in by_name:
            errors.append(f"{m} 是当前模型的仓，不能删除；已不用请把状态改为「关闭」并配置继任仓")
    for w in snap["warehouses"]:
        n = w["name"]
        for field, label in (("successor", "继任仓"), ("size_profile", "尺码参考仓")):
            v = w.get(field)
            if v and v not in by_name:
                errors.append(f"{n} 的{label}「{v}」不存在")
            if v == n:
                errors.append(f"{n} 的{label}不能是自己")
        for b in w.get("backup") or []:
            if b not in by_name:
                errors.append(f"{n} 的替补仓「{b}」不存在")
        if n not in model_whs and not w.get("size_profile"):
            warnings.append(f"{n} 不在当前模型里，建议配置尺码参考仓，否则明细尺码无法预拆")
    # 继任链不能成环
    for n in names:
        seen, x = set(), n
        while x and x not in seen:
            seen.add(x)
            x = by_name.get(x, {}).get("successor")
        if x and x in seen and x == n:
            errors.append(f"继任仓形成循环：从 {n} 出发")
            break

    for s in snap["status_changes"]:
        if s["wh"] not in by_name:
            errors.append(f"状态变更引用了不存在的仓「{s['wh']}」")
        if s["status"] not in STATUSES:
            errors.append(f"{s['wh']} 的状态「{s['status']}」无效")
        if s["status"] in ("停止分货", "关闭") and not by_name.get(s["wh"], {}).get("successor"):
            warnings.append(f"{s['wh']} 将{s['status']}但没有继任仓：份额会按比例分给其余仓，引用它的规则会失效")

    cols = set(snap["order_wh_columns"])
    for w in snap["warehouses"]:
        ever = any(s["wh"] == w["name"] and s["status"] in PARTICIPATING for s in snap["status_changes"])
        no_status = (w.get("initial_status") or "正常") in PARTICIPATING
        if (ever or no_status) and w["order_col"] not in cols:
            errors.append(f"{w['name']} 会参与分仓，但订单汇总仓列里没有「{w['order_col']}」")
        if (ever or no_status) and not w.get("sccp_name"):
            errors.append(f"{w['name']} 会参与分仓，但没有填写 SCCP 入仓地")

    totals = {}
    for c in snap["coverage_changes"]:
        for side in ("from", "to"):
            sd = c[side]
            if sd["type"] == "wh" and sd["name"] not in by_name:
                errors.append(f"覆盖变更「{c['label']}」的仓「{sd['name']}」不存在")
            if sd["type"] == "group" and not side_whs(snap, sd):
                errors.append(f"覆盖变更「{c['label']}」的仓组「{sd['name']}」没有仓")
        if c.get("absorbed"):
            continue
        for wh, v in (c.get("computed") or {}).items():
            totals[wh] = totals.get(wh, 0.0) + v["share"]
            if v.get("note") and v["share"] == 0:
                warnings.append(f"覆盖变更「{c['label']}」：{wh} {v['note']}")
    for wh, t in totals.items():
        if t > 1 + 1e-9:
            errors.append(f"{wh} 各条覆盖变更转出的份额合计 {t:.1%}，超过 100%")

    # 生效日太近：已有在途订单按旧配置算过
    horizon = today + timedelta(days=31 * (max_lead + 1))
    for s in snap["status_changes"]:
        eff = date.fromisoformat(s["effective"])
        if today <= eff < horizon:
            warnings.append(f"{s['wh']}「{s['status']}」{s['effective']} 生效，距今不足 {max_lead + 1} 个月："
                            f"交货日在此之后、已经算过的订单仍是旧配置，必要时重算")
    for c in snap["coverage_changes"]:
        eff = date.fromisoformat(c["effective"])
        if today <= eff < horizon:
            warnings.append(f"覆盖变更「{c['label']}」{c['effective']} 生效，距今不足 {max_lead + 1} 个月")
    for x in snap["paused"]:
        if x["wh"] not in by_name:
            errors.append(f"应急暂停的仓「{x['wh']}」不存在")
    fixed = ratio_fallback(snap)["fixed"]
    for k, v in fixed.items():
        if k not in by_name:
            errors.append(f"兜底固定比例里的仓「{k}」不存在")
        if float(v) < 0:
            errors.append(f"兜底固定比例：{k} 的份额不能为负数")
    if fixed and sum(float(v) for v in fixed.values()) <= 0:
        errors.append("兜底固定比例的份额合计必须大于 0")
    return {"errors": errors, "warnings": warnings}


# ---------------------------------------------------------------- 预览
def preview(snap, on, lane):
    """交货日 on 的生效结果：各仓状态、生效中的覆盖变更、规则引用解析、示意份额。

    示意份额 = 基期各仓发货占比经过 继任 → 覆盖变更 → 应急暂停 后的结果，只用来看配置方向是否正确；
    实际分仓按每个 SKU 的模型比例算，品类临时规则也会因品类不同而不同（这里不计）。
    """
    cfg = to_core(snap)
    names = cfg.warehouse_names
    whs = []
    for w in snap["warehouses"]:
        n = w["name"]
        st = cfg.status_on(n, on)
        whs.append({"name": n, "group": w.get("group", ""), "status": st, "participating": st in PARTICIPATING,
                    "paused": n in cfg.paused, "goes_to": cfg.resolve(n, on) if st not in PARTICIPATING else None})
    base = np.zeros(len(names))
    if lane:
        for i, n in enumerate(names):
            base[i] = sum(lane["shipments"].get(n, {}).values())
    base = base / base.sum() if base.sum() > 0 else base
    r, succ = lifecycle.succession(base, names, cfg, on)
    r, moves = coverage_transfer.apply(r, names, cfg, on)
    r, paused = lifecycle.pause(r, names, cfg, on)
    resolve = lambda x: cfg.resolve(x, on)                    # noqa: E731
    fb = snap["qfl_fallback"]
    refs = [{"item": "起分量兜底", "field": "主仓", "configured": fb["main_wh"], "effective": resolve(fb["main_wh"])},
            {"item": "起分量兜底", "field": "副仓", "configured": fb["sub_wh"], "effective": resolve(fb["sub_wh"])}]
    for m in snap["merge_rules"]:
        if m.get("enabled", True):
            refs.append({"item": m["label"], "field": "原仓 → 承接仓", "configured": f"{m['from_wh']} → {m['to_wh']}",
                         "effective": f"{resolve(m['from_wh'])} → {resolve(m['to_wh'])}"})
    for s in snap["supplier_rules"]:
        refs.append({"item": s["label"], "field": "去向仓", "configured": s["wh"], "effective": resolve(s["wh"])})
    return {
        "on": on.isoformat(),
        "warehouses": whs,
        "transfers": [{"label": next((t.label for t in cfg.transfers if t.key == k), k), "from": src,
                       "to": dst, "moved": round(m, 6)} for k, src, dst, m in moves],
        "references": refs,
        "shares": [{"name": n, "base": round(float(base[i]), 6), "effective": round(float(r[i]), 6)}
                   for i, n in enumerate(names)],
        "base_window": lane.get("window") if lane else None,
    }


# ---------------------------------------------------------------- 差异
# 段 → (中文名, 主键, 展示名)
SECTIONS = {
    "warehouses": ("仓库", "name", lambda x: x["name"]),
    "status_changes": ("仓状态变更", "id", lambda x: f'{x["wh"]} {x["effective"]} 起{x["status"]}'),
    "coverage": ("覆盖区域", "id", lambda x: f'{x["province"]}{x.get("city") or ""} → {x["group"]}'),
    "coverage_changes": ("覆盖变更", "id", lambda x: x["label"]),
    "merge_rules": ("品类临时规则", "key", lambda x: x["label"]),
    "supplier_rules": ("供应商直发", "key", lambda x: x["label"]),
    "paused": ("应急暂停", "wh", lambda x: x["wh"]),
}
SINGLE = {"order_wh_columns": "订单汇总仓列", "qfl_fallback": "起分量兜底", "params": "全局参数",
          "ratio_fallback": "兜底比例"}


def diff(old, new):
    """返回 [{section, action(新增|修改|删除), key(展示名)}]。"""
    out = []
    for sec, (label, key, show) in SECTIONS.items():
        a = {x[key]: x for x in (old or {}).get(sec, [])}
        b = {x[key]: x for x in new.get(sec, [])}
        for k in b.keys() - a.keys():
            out.append({"section": label, "action": "新增", "key": show(b[k])})
        for k in a.keys() - b.keys():
            out.append({"section": label, "action": "删除", "key": show(a[k])})
        for k in a.keys() & b.keys():
            if a[k] != b[k]:
                out.append({"section": label, "action": "修改", "key": show(b[k])})
    for sec, label in SINGLE.items():
        if (old or {}).get(sec) != new.get(sec):
            out.append({"section": label, "action": "修改", "key": label})
    return out
