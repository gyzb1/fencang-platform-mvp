"""配置中心接口：/api/v1/config/*。所有编辑改草稿，发布后生效；应急暂停立即生效。"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..config_center import analysis, store
from ..config_center.snapshot import STATUSES, compute_shares, group_members, ratio_fallback

router = APIRouter(prefix="/api/v1/config", tags=["配置中心"])


# ---------------------------------------------------------------- 依赖
def get_ctx():
    """由 app 注入：数据库会话、基期发货、模型仓。"""
    raise NotImplementedError


# 权限依赖由 app 注入（见 app.create_app）：返回操作人姓名
def viewer():
    """配置菜单：读。"""
    raise NotImplementedError


def current_user():
    """配置菜单 + 修改并发布配置。"""
    raise NotImplementedError


def emergency_user():
    """配置菜单 + 应急暂停 / 恢复。"""
    raise NotImplementedError


def history_viewer():
    """发布记录菜单。"""
    raise NotImplementedError


def need_basis(basis):
    if not (basis or "").strip():
        raise HTTPException(422, "请填写修改依据（例如业务通知的日期和发起人）")


def find(items, key, value, what):
    for i, x in enumerate(items):
        if x.get(key) == value:
            return i
    raise HTTPException(404, f"{what}「{value}」不存在")


# ---------------------------------------------------------------- 读取
@router.get("/meta")
def meta(_=Depends(viewer), ctx=Depends(get_ctx)):
    lane = ctx["lane"]
    provinces = sorted({p for provs in (lane or {}).get("shipments", {}).values() for p in provs})
    return {"statuses": STATUSES, "model_warehouses": ctx["model_whs"](), "provinces": provinces,
            "lane_window": (lane or {}).get("window"), "lane_level": (lane or {}).get("level")}


@router.get("/draft")
def get_draft(_=Depends(viewer), ctx=Depends(get_ctx)):
    db = ctx["db"]
    d, v = store.draft(db), store.latest(db)
    return {"snapshot": d.snapshot, "base_version": d.base_version, "latest_version": v.id,
            "latest": {"id": v.id, "created_at": v.created_at.isoformat() if v.created_at else None,
                       "note": v.note, "kind": v.kind, "author": v.author},
            "updated_at": d.updated_at, "updated_by": d.updated_by,
            "pending": store.pending(db), "validation": analysis.validate(d.snapshot, ctx["model_whs"]())}


@router.get("/references/{wh}")
def get_references(wh: str, _=Depends(viewer), ctx=Depends(get_ctx)):
    return analysis.references(store.draft(ctx["db"]).snapshot, wh)


@router.get("/preview")
def get_preview(on: date, source: str = Query("draft", pattern="^(draft|published)$"), _=Depends(viewer),
                ctx=Depends(get_ctx)):
    db = ctx["db"]
    snap = store.draft(db).snapshot if source == "draft" else store.latest(db).snapshot
    return analysis.preview(snap, on, ctx["lane"])


@router.get("/versions")
def versions(_=Depends(history_viewer), ctx=Depends(get_ctx)):
    from sqlalchemy import select
    from ..db import ConfigVersion
    rows = ctx["db"].scalars(select(ConfigVersion).order_by(ConfigVersion.id.desc())).all()
    return [{"id": v.id, "created_at": v.created_at, "author": v.author, "note": v.note, "kind": v.kind,
             "changes": v.changes} for v in rows]


@router.get("/audit")
def audit(limit: int = 200, _=Depends(history_viewer), ctx=Depends(get_ctx)):
    from sqlalchemy import select
    from ..db import AuditLog
    rows = ctx["db"].scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
    return [{"id": a.id, "at": a.at, "user": a.user, "action": a.action, "target": a.target, "detail": a.detail}
            for a in rows]


# ---------------------------------------------------------------- 仓库
class WarehouseIn(BaseModel):
    name: str = Field(min_length=1, max_length=20)
    model_code: int
    receive_code: int
    order_col: str = Field(min_length=1)
    sccp_name: str = Field(min_length=1)
    group: str = ""
    successor: Optional[str] = None
    backup: list[str] = []
    size_profile: Optional[str] = None
    history_codes: list[int] = []
    history_names: list[str] = []
    initial_status: Optional[str] = None
    add_to_columns: bool = False
    basis: str = ""


@router.put("/draft/warehouses/{name}")
def put_warehouse(name: str, body: WarehouseIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)
    data = body.model_dump(exclude={"basis", "add_to_columns"})
    data["successor"] = data["successor"] or None
    data["size_profile"] = data["size_profile"] or None

    def fn(snap):
        whs = snap["warehouses"]
        idx = next((i for i, w in enumerate(whs) if w["name"] == name), None)
        if idx is None:
            if any(w["name"] == body.name for w in whs):
                raise HTTPException(409, f"仓库「{body.name}」已存在")
            # 新建的仓在第一条状态记录生效前不参与分仓
            data["initial_status"] = "筹备"
            whs.append(data)
            if body.add_to_columns and data["order_col"] not in snap["order_wh_columns"]:
                snap["order_wh_columns"].append(data["order_col"])
            return
        data["initial_status"] = whs[idx].get("initial_status") or "正常"
        if body.name != name:
            raise HTTPException(422, "仓库名称是各项配置的引用键，不能修改；如需改名请新建仓库并设为继任仓")
        whs[idx] = data
    action = "新建仓库" if not any(w["name"] == name for w in store.draft(ctx["db"]).snapshot["warehouses"]) else "修改仓库"
    return store.edit(ctx["db"], user, action, body.name, fn, {"basis": body.basis, "data": data})


@router.delete("/draft/warehouses/{name}")
def delete_warehouse(name: str, basis: str, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(basis)
    if name in ctx["model_whs"]():
        raise HTTPException(422, f"{name} 是当前模型的仓，不能删除；请把状态改为「关闭」并配置继任仓")
    snap = store.draft(ctx["db"]).snapshot
    refs = analysis.references(snap, name)
    if refs or any(s["wh"] == name for s in snap["status_changes"]):
        desc = [f"{r['kind']}「{r['item']}」的{r['field']}" for r in refs]
        n = sum(1 for s in snap["status_changes"] if s["wh"] == name)
        if n:
            desc.append(f"{n} 条状态记录")
        raise HTTPException(422, {"message": f"{name} 暂时删不掉，还被以下配置引用：", "errors": desc})

    def fn(s):
        s["warehouses"] = [w for w in s["warehouses"] if w["name"] != name]
        s["order_wh_columns"] = [c for c in s["order_wh_columns"]
                                 if c != next(w["order_col"] for w in snap["warehouses"] if w["name"] == name)]
    return store.edit(ctx["db"], user, "删除仓库", name, fn, {"basis": basis})


@router.post("/draft/warehouses/{name}/release-references")
def release_references(name: str, user=Depends(current_user), ctx=Depends(get_ctx)):
    """一键解除其它仓指向 name 的字段引用（继任仓 / 尺码参考仓 / 替补仓）。规则类引用不在此列。"""
    def fn(snap):
        for w in snap["warehouses"]:
            if w["name"] == name:
                continue
            if w.get("successor") == name:
                w["successor"] = None
            if w.get("size_profile") == name:
                w["size_profile"] = None
            if name in (w.get("backup") or []):
                w["backup"] = [b for b in w["backup"] if b != name]
    return store.edit(ctx["db"], user, "解除仓库引用", name, fn)


# ---------------------------------------------------------------- 仓状态
class StatusIn(BaseModel):
    wh: str
    status: str
    effective: date
    basis: str = ""


@router.post("/draft/status-changes")
def add_status(body: StatusIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)
    if body.status not in STATUSES:
        raise HTTPException(422, f"状态只能是：{'、'.join(STATUSES)}")
    item = {"id": store.new_id("st"), "wh": body.wh, "status": body.status,
            "effective": body.effective.isoformat(), "basis": body.basis}

    def fn(snap):
        find(snap["warehouses"], "name", body.wh, "仓库")
        if any(s["wh"] == body.wh and s["effective"] == item["effective"] for s in snap["status_changes"]):
            raise HTTPException(409, f"{body.wh} 在 {item['effective']} 已有一条状态记录，请先删除再添加")
        snap["status_changes"].append(item)
    return store.edit(ctx["db"], user, "新增仓状态", f"{body.wh} {body.status} {item['effective']}", fn, item)


@router.delete("/draft/status-changes/{sid}")
def delete_status(sid: str, user=Depends(current_user), ctx=Depends(get_ctx)):
    def fn(snap):
        snap["status_changes"].pop(find(snap["status_changes"], "id", sid, "状态记录"))
    return store.edit(ctx["db"], user, "删除仓状态", sid, fn)


# ---------------------------------------------------------------- 覆盖变更
class Side(BaseModel):
    type: str = Field(pattern="^(wh|group)$")
    name: str


class Region(BaseModel):
    province: str
    city: Optional[str] = None


class CoverageChangeIn(BaseModel):
    label: str = Field(min_length=1)
    regions: list[Region] = Field(min_length=1)
    from_: Side = Field(alias="from")
    to: Side
    effective: date
    share_mode: str = Field("auto", pattern="^(auto|manual)$")
    manual_share: dict[str, float] = {}
    basis: str = ""


def _coverage_item(body, snap, lane, cid):
    item = {"id": cid, "label": body.label, "regions": [r.model_dump() for r in body.regions],
            "from": body.from_.model_dump(), "to": body.to.model_dump(),
            "effective": body.effective.isoformat(), "share_mode": body.share_mode,
            "manual_share": body.manual_share, "absorbed": False, "basis": body.basis}
    for side in ("from", "to"):
        sd = item[side]
        if sd["type"] == "wh":
            find(snap["warehouses"], "name", sd["name"], "仓库")
        elif not group_members(snap, sd["name"]):
            raise HTTPException(422, f"仓组「{sd['name']}」没有仓")
    item["computed"] = compute_shares(snap, item, lane)
    return item


@router.post("/draft/coverage-changes/estimate")
def estimate_coverage(body: CoverageChangeIn, _=Depends(viewer), ctx=Depends(get_ctx)):
    """不保存，只算承接比例（新建表单里实时显示）。"""
    snap = store.draft(ctx["db"]).snapshot
    return _coverage_item(body, snap, ctx["lane"], "preview")["computed"]


@router.post("/draft/coverage-changes")
def add_coverage(body: CoverageChangeIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)
    cid = store.new_id("cc")

    def fn(snap):
        snap["coverage_changes"].append(_coverage_item(body, snap, ctx["lane"], cid))
    return store.edit(ctx["db"], user, "新增覆盖变更", body.label, fn, {"basis": body.basis})


@router.put("/draft/coverage-changes/{cid}")
def put_coverage(cid: str, body: CoverageChangeIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)

    def fn(snap):
        i = find(snap["coverage_changes"], "id", cid, "覆盖变更")
        absorbed = snap["coverage_changes"][i].get("absorbed", False)
        snap["coverage_changes"][i] = {**_coverage_item(body, snap, ctx["lane"], cid), "absorbed": absorbed}
    return store.edit(ctx["db"], user, "修改覆盖变更", body.label, fn, {"basis": body.basis})


class AbsorbIn(BaseModel):
    absorbed: bool
    basis: str = ""


@router.post("/draft/coverage-changes/{cid}/absorbed")
def absorb_coverage(cid: str, body: AbsorbIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)

    def fn(snap):
        snap["coverage_changes"][find(snap["coverage_changes"], "id", cid, "覆盖变更")]["absorbed"] = body.absorbed
    return store.edit(ctx["db"], user, "标记已并入模型" if body.absorbed else "取消并入模型", cid, fn,
                      {"basis": body.basis})


@router.delete("/draft/coverage-changes/{cid}")
def delete_coverage(cid: str, user=Depends(current_user), ctx=Depends(get_ctx)):
    def fn(snap):
        snap["coverage_changes"].pop(find(snap["coverage_changes"], "id", cid, "覆盖变更"))
    return store.edit(ctx["db"], user, "删除覆盖变更", cid, fn)


# ---------------------------------------------------------------- 覆盖区域（现行区域 → 仓组）
class CoverageRowIn(BaseModel):
    area_code: Optional[str] = None
    name: Optional[str] = None
    province: str
    city: Optional[str] = None
    group: str
    note: Optional[str] = None
    basis: str = ""


@router.put("/draft/coverage/{rid}")
def put_coverage_row(rid: str, body: CoverageRowIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)
    row = {"id": rid if rid != "new" else store.new_id("cov"), **body.model_dump(exclude={"basis"})}

    def fn(snap):
        if not group_members(snap, body.group):
            raise HTTPException(422, f"仓组「{body.group}」没有仓")
        dup = [c for c in snap["coverage"] if c["id"] != row["id"] and c["province"] == body.province
               and (c.get("city") or None) == (body.city or None)]
        if dup:
            raise HTTPException(409, f"{body.province}{body.city or '（整省）'} 已有覆盖记录")
        if rid == "new":
            snap["coverage"].append(row)
        else:
            snap["coverage"][find(snap["coverage"], "id", rid, "覆盖区域")] = row
    return store.edit(ctx["db"], user, "修改覆盖区域", f"{body.province}{body.city or ''}", fn, {"basis": body.basis})


@router.delete("/draft/coverage/{rid}")
def delete_coverage_row(rid: str, user=Depends(current_user), ctx=Depends(get_ctx)):
    def fn(snap):
        snap["coverage"].pop(find(snap["coverage"], "id", rid, "覆盖区域"))
    return store.edit(ctx["db"], user, "删除覆盖区域", rid, fn)


# ---------------------------------------------------------------- 规则
class MergeRuleIn(BaseModel):
    key: str = Field(min_length=1)
    label: str = Field(min_length=1)
    from_wh: str
    to_wh: str
    dalei: Optional[list[str]] = None
    exclude_kids: bool = False
    enabled: bool = True
    basis: str = ""


@router.put("/draft/merge-rules/{key}")
def put_merge_rule(key: str, body: MergeRuleIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)
    data = body.model_dump()

    def fn(snap):
        for w in (body.from_wh, body.to_wh):
            find(snap["warehouses"], "name", w, "仓库")
        rules = snap["merge_rules"]
        idx = next((i for i, r in enumerate(rules) if r["key"] == key), None)
        if idx is None:
            rules.append(data)
        else:
            rules[idx] = data
    return store.edit(ctx["db"], user, "修改品类临时规则", body.label, fn, {"basis": body.basis})


@router.delete("/draft/merge-rules/{key}")
def delete_merge_rule(key: str, user=Depends(current_user), ctx=Depends(get_ctx)):
    def fn(snap):
        snap["merge_rules"].pop(find(snap["merge_rules"], "key", key, "品类临时规则"))
    return store.edit(ctx["db"], user, "删除品类临时规则", key, fn)


class SupplierRuleIn(BaseModel):
    key: str = Field(min_length=1)
    label: str = Field(min_length=1)
    wh: str
    suppliers: list[str] = Field(min_length=1)
    order_col: Optional[str] = None
    sccp_name: Optional[str] = None
    receive_code: Optional[int] = None
    note: str = ""
    basis: str = ""


@router.put("/draft/supplier-rules/{key}")
def put_supplier_rule(key: str, body: SupplierRuleIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)
    data = body.model_dump(exclude={"basis"})

    def fn(snap):
        find(snap["warehouses"], "name", body.wh, "仓库")
        rules = snap["supplier_rules"]
        idx = next((i for i, r in enumerate(rules) if r["key"] == key), None)
        if idx is None:
            rules.append(data)
        else:
            rules[idx] = data
    return store.edit(ctx["db"], user, "修改供应商直发", body.label, fn, {"basis": body.basis})


@router.delete("/draft/supplier-rules/{key}")
def delete_supplier_rule(key: str, user=Depends(current_user), ctx=Depends(get_ctx)):
    def fn(snap):
        snap["supplier_rules"].pop(find(snap["supplier_rules"], "key", key, "供应商直发"))
    return store.edit(ctx["db"], user, "删除供应商直发", key, fn)


class QflFallbackIn(BaseModel):
    main_wh: str
    sub_wh: str
    sub_min_share: float = Field(ge=0, le=1)
    basis: str = ""


@router.put("/draft/qfl-fallback")
def put_qfl_fallback(body: QflFallbackIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)

    def fn(snap):
        for w in (body.main_wh, body.sub_wh):
            find(snap["warehouses"], "name", w, "仓库")
        snap["qfl_fallback"] = body.model_dump(exclude={"basis"})
    return store.edit(ctx["db"], user, "修改起分量兜底", "起分量兜底", fn, {"basis": body.basis})


class FallbackFixedIn(BaseModel):
    fixed: dict[str, float]
    basis: str = ""


@router.put("/draft/ratio-fallback")
def put_ratio_fallback(body: FallbackFixedIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    """兜底比例第 3 级（固定比例）。份额按输入保存，计算时归一化；全为 0 = 清空（模型仓均分）。"""
    need_basis(body.basis)
    if any(v < 0 for v in body.fixed.values()):
        raise HTTPException(422, "份额不能为负数")
    fixed = {k: float(v) for k, v in body.fixed.items() if v > 0}

    def fn(snap):
        for w in fixed:
            find(snap["warehouses"], "name", w, "仓库")
        snap["ratio_fallback"] = {**ratio_fallback(snap), "fixed": fixed}
    return store.edit(ctx["db"], user, "修改兜底固定比例", "兜底比例", fn, {"basis": body.basis, "fixed": fixed})


class OrderColumnsIn(BaseModel):
    columns: list[str] = Field(min_length=1)
    basis: str = ""


@router.put("/draft/order-columns")
def put_order_columns(body: OrderColumnsIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)
    cols = [c.strip() for c in body.columns if c.strip()]
    if len(set(cols)) != len(cols):
        raise HTTPException(422, "仓列名称重复")

    def fn(snap):
        snap["order_wh_columns"] = cols
    return store.edit(ctx["db"], user, "修改订单汇总仓列", "订单汇总仓列", fn, {"basis": body.basis, "columns": cols})


class LeadIn(BaseModel):
    lead_months: dict[str, int]
    default_lead: int = Field(ge=0, le=12)
    basis: str = ""


@router.put("/draft/lead-months")
def put_lead(body: LeadIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.basis)
    if any(v < 0 or v > 12 for v in body.lead_months.values()):
        raise HTTPException(422, "生产周期应在 0~12 个月之间")

    def fn(snap):
        snap["params"]["lead_months"] = body.lead_months
        snap["params"]["default_lead"] = body.default_lead
    return store.edit(ctx["db"], user, "修改生产周期", "生产周期", fn, {"basis": body.basis})


# ---------------------------------------------------------------- 发布
class PublishIn(BaseModel):
    note: str = ""


@router.post("/publish")
def publish(body: PublishIn, user=Depends(current_user), ctx=Depends(get_ctx)):
    need_basis(body.note)
    try:
        v = store.publish(ctx["db"], user, body.note, ctx["model_whs"]())
    except store.PublishBlocked as e:
        raise HTTPException(422, {"message": "校验未通过，不能发布", "errors": e.errors})
    return {"id": v.id, "changes": v.changes}


@router.post("/discard")
def discard(user=Depends(current_user), ctx=Depends(get_ctx)):
    store.discard(ctx["db"], user)
    return {"ok": True}


# ---------------------------------------------------------------- 应急
class PauseIn(BaseModel):
    wh: str
    reason: str = ""


@router.post("/emergency/pause")
def pause(body: PauseIn, user=Depends(emergency_user), ctx=Depends(get_ctx)):
    need_basis(body.reason)
    snap = store.latest(ctx["db"]).snapshot
    find(snap["warehouses"], "name", body.wh, "仓库")
    if any(x["wh"] == body.wh for x in snap["paused"]):
        raise HTTPException(409, f"{body.wh} 已在暂停中")
    item = {"wh": body.wh, "since": date.today().isoformat(), "reason": body.reason, "by": user}

    def fn(s):
        s["paused"] = [x for x in s["paused"] if x["wh"] != body.wh] + [item]
    v = store.emergency(ctx["db"], user, f"暂停 {body.wh}：{body.reason}", fn, "应急暂停", body.wh)
    return {"version": v.id}


@router.post("/emergency/resume")
def resume(body: PauseIn, user=Depends(emergency_user), ctx=Depends(get_ctx)):
    need_basis(body.reason)

    def fn(s):
        s["paused"] = [x for x in s["paused"] if x["wh"] != body.wh]
    v = store.emergency(ctx["db"], user, f"恢复 {body.wh}：{body.reason}", fn, "恢复分货", body.wh)
    return {"version": v.id}


class FallbackSwitchIn(BaseModel):
    on: bool
    reason: str = ""


@router.post("/emergency/fallback")
def switch_fallback(body: FallbackSwitchIn, user=Depends(emergency_user), ctx=Depends(get_ctx)):
    """应急切换：全部计算改用兜底比例（模型异常时），或切回模型。立即生效，生成新版本。"""
    need_basis(body.reason)
    active = ratio_fallback(store.latest(ctx["db"]).snapshot)["active"]
    if body.on == bool(active):
        raise HTTPException(409, "已经是兜底比例" if body.on else "当前没有切换到兜底比例")
    item = {"since": date.today().isoformat(), "reason": body.reason, "by": user} if body.on else None

    def fn(s):
        s["ratio_fallback"] = {**ratio_fallback(s), "active": item}
    label = "切换为兜底比例" if body.on else "切回模型"
    v = store.emergency(ctx["db"], user, f"{label}：{body.reason}", fn, label, "兜底比例")
    return {"version": v.id}
