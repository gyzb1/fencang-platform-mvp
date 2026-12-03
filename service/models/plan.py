"""
训练仓口径：配置里的每个仓在训练时怎么处理。

模型按「口径仓」出比例（当前 5 个），分货时再由配置的生命周期 / 覆盖变更规则把比例拆给实际发货的仓。
所以训练时每个仓三选一：

  独立    该仓有自己的历史口径，模型单独给它出比例（当前模型里已有的仓）
  并入    该仓的销量并入另一个仓的口径一起训练。迁仓的新仓（如吴江 → 奉贤口径）、承接覆盖区域的新仓
          （如华容 → 荆门口径）用它：它发的货本来就是老仓那部分需求，分货时由继任 / 覆盖变更规则按区域拆出来
  不参与  不计入训练（没有历史销量，也不承接别的仓的需求）

新仓暂不支持「独立」：要它自己有足够长的销量历史，且发布时要同步把转给它的覆盖变更标记为已吸收，
否则同一部分需求会被模型和覆盖变更各算一次。

default_plan()   按当前配置给出默认口径
check()          校验（errors 阻止训练，warnings 提示）
warehouse_map()  口径 → 离线流水线用的仓映射文件（offline/common.WarehouseMap 读它）
"""
from datetime import date

from ..config_center.snapshot import side_whs

MODES = ["独立", "并入", "不参与"]


def status_today(snap, name, today=None):
    today = today or date.today()
    w = next(x for x in snap["warehouses"] if x["name"] == name)
    st = w.get("initial_status") or "正常"
    for s in sorted(snap["status_changes"], key=lambda s: s["effective"]):
        if s["wh"] == name and date.fromisoformat(s["effective"]) <= today:
            st = s["status"]
    return st


def _sources(snap):
    """新仓的需求来源：继任关系（前任仓）、覆盖变更（原发货仓，按承接比例从大到小）。"""
    pred, transfer = {}, {}
    for w in snap["warehouses"]:
        if w.get("successor"):
            pred.setdefault(w["successor"], w["name"])
    for c in snap["coverage_changes"]:
        if c.get("absorbed"):
            continue
        for to in side_whs(snap, c["to"]):
            for wh, v in (c.get("computed") or {}).items():
                if v.get("share", 0) > 0 and wh != to:
                    transfer.setdefault(to, []).append((v["share"], wh, c["label"]))
    for k in transfer:
        transfer[k].sort(key=lambda x: -x[0])
    return pred, transfer


def default_plan(snap, slot_codes, today=None):
    pred, transfer = _sources(snap)
    out = []
    for w in snap["warehouses"]:
        n = w["name"]
        row = {"name": n, "model_code": w["model_code"], "status": status_today(snap, n, today), "slot": w["model_code"] in slot_codes}
        if row["slot"]:
            row.update(mode="独立", into=None, reason="当前模型已有该仓的历史口径")
        elif n in pred:
            row.update(mode="并入", into=pred[n], reason=f"{pred[n]}的继任仓：销量并入{pred[n]}口径，分货时由继任规则承接")
        elif n in transfer:
            share, src, label = transfer[n][0]
            row.update(mode="并入", into=src,
                       reason=f"承接{src}的覆盖区域（{label}）：销量并入{src}口径，分货时由覆盖变更按区域拆出")
        else:
            row.update(mode="不参与", into=None, reason="没有历史口径，也不承接其他仓的需求；分货完全按配置")
        out.append(row)
    return out


def resolve(plan):
    """并入链 → 最终口径仓 {仓: 口径仓}；不参与的不在结果里。链断或成环抛 ValueError。"""
    by = {r["name"]: r for r in plan}
    out = {}
    for r in plan:
        if r["mode"] == "不参与":
            continue
        seen, cur = [], r
        while cur["mode"] == "并入":
            if cur["name"] in seen:
                raise ValueError(f"并入关系成环：{' → '.join(seen + [cur['name']])}")
            seen.append(cur["name"])
            nxt = by.get(cur.get("into") or "")
            if nxt is None or nxt["mode"] == "不参与":
                raise ValueError(f"{cur['name']} 并入的「{cur.get('into') or '（未选择）'}」不是参与训练的仓")
            cur = nxt
        out[r["name"]] = cur["name"]
    return out


def check(plan, snap, slot_codes):
    errors, warnings = [], []
    names = {w["name"] for w in snap["warehouses"]}
    if {r["name"] for r in plan} != names:
        errors.append("仓库列表与当前配置不一致，请刷新页面后重试")
        return errors, warnings
    pred, transfer = _sources(snap)
    for r in plan:
        if r["mode"] not in MODES:
            errors.append(f"{r['name']}：未知的训练口径「{r['mode']}」")
        if r["mode"] == "独立" and r["model_code"] not in slot_codes:
            errors.append(f"{r['name']}：新仓暂不支持独立训练，请选择并入它承接的仓")
    if errors:
        return errors, warnings
    try:
        root = resolve(plan)
    except ValueError as e:
        return [str(e)], warnings
    slots = sorted({v for v in root.values()})
    if len(slots) < 2:
        errors.append("至少要有 2 个独立训练的仓")
    by = {r["name"]: r for r in plan}
    for r in plan:
        n = r["name"]
        if r["mode"] == "不参与" and (n in pred or n in transfer):
            src = pred.get(n) or transfer[n][0][1]
            warnings.append(f"{n} 承接了{src}的需求，设为不参与会让{src}口径少算这部分销量")
        if r["mode"] == "并入" and r["model_code"] in slot_codes:
            warnings.append(f"{n} 并入{root[n]}后，模型不再单独给{n}出比例；发布前请确认配置里的规则不再引用它")
        if r["mode"] == "独立" and r["status"] == "关闭":
            succ = next((w.get("successor") for w in snap["warehouses"] if w["name"] == n), None)
            if not succ:
                warnings.append(f"{n} 已关闭且没有继任仓：模型仍给它出比例，分货时这部分会按生命周期规则重新分摊")
    if all(by[n]["mode"] != "并入" for n in by) and (pred or transfer):
        warnings.append("有新仓承接老仓需求，但没有任何仓设为并入，它们的销量不会进入训练")
    return errors, warnings


def warehouse_map(plan, snap):
    """口径 → {"warehouses": [...]}，结构同 config/seed/warehouses.json（离线流水线只用其中四个字段）。"""
    root = resolve(plan)
    by = {w["name"]: w for w in snap["warehouses"]}
    out = []
    for w in snap["warehouses"]:                      # 保持配置顺序
        n = w["name"]
        if root.get(n) != n:
            continue
        members = [m for m in by if root.get(m) == n]
        codes, names = [], []
        for m in members:
            for c in [by[m]["model_code"], *by[m].get("history_codes", [])]:
                if int(c) not in codes:
                    codes.append(int(c))
            for x in by[m].get("history_names", []):
                if x not in names:
                    names.append(x)
        out.append({"name": n, "model_code": int(w["model_code"]), "history_codes": codes, "history_names": names,
                    "merged": [m for m in members if m != n]})
    return {"_说明": "平台按训练仓口径生成；merged = 并入本仓口径一起训练的仓", "warehouses": out}


def describe(plan):
    """口径的一句话说明，如「奉贤（含吴江）、荆门（含华容）」。"""
    root = resolve(plan)
    out = []
    for r in plan:
        if root.get(r["name"]) == r["name"]:
            m = [x for x, v in root.items() if v == r["name"] and x != r["name"]]
            out.append(r["name"] + (f"（含{'、'.join(m)}）" if m else ""))
    return out
