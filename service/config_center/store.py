"""
配置读写：草稿编辑、发布成版本、应急变更（立即生成版本）、审计。

规则：
  · 所有编辑都改草稿，并记一条审计；草稿与最新版本的差异就是「待发布变更」。
  · 发布：校验无 error 才能发布；生成不可变的新版本，草稿基于新版本继续。
  · 应急：暂停 / 恢复某仓不等发布，直接在最新版本上生成新版本，同时同步到草稿。
"""
import copy
import uuid
from datetime import datetime

from sqlalchemy import select

from ..db import AuditLog, ConfigDraft, ConfigVersion
from . import analysis


class PublishBlocked(Exception):
    def __init__(self, errors):
        super().__init__("；".join(errors))
        self.errors = errors


def new_id(prefix):
    return f"{prefix}{uuid.uuid4().hex[:8]}"


def latest(db):
    return db.scalars(select(ConfigVersion).order_by(ConfigVersion.id.desc()).limit(1)).first()


def ensure_initialized(db, build_initial):
    """数据库里没有任何版本时，用种子配置建第一个版本和草稿。"""
    if latest(db) is not None:
        return
    snap = build_initial()
    v = ConfigVersion(author="系统", note="由迁移期种子配置导入", kind="初始化", snapshot=snap, changes=[])
    db.add(v)
    db.flush()
    db.add(ConfigDraft(id=1, base_version=v.id, snapshot=copy.deepcopy(snap), updated_by="系统"))
    db.add(AuditLog(user="系统", action="初始化配置", target=f"版本 {v.id}"))
    db.commit()


def draft(db):
    return db.get(ConfigDraft, 1)


def edit(db, user, action, target, fn, detail=None):
    """fn(snapshot) 原地修改草稿快照；记审计。返回修改后的快照。"""
    d = draft(db)
    snap = copy.deepcopy(d.snapshot)
    fn(snap)
    d.snapshot = snap
    d.updated_at, d.updated_by = datetime.now(), user
    db.add(AuditLog(user=user, action=action, target=target, detail=detail or {}))
    db.commit()
    return snap


def pending(db):
    return analysis.diff(latest(db).snapshot, draft(db).snapshot)


def publish(db, user, note, model_whs):
    d, base = draft(db), latest(db)
    changes = analysis.diff(base.snapshot, d.snapshot)
    if not changes:
        raise PublishBlocked(["没有待发布的变更"])
    check = analysis.validate(d.snapshot, model_whs)
    if check["errors"]:
        raise PublishBlocked(check["errors"])
    v = ConfigVersion(author=user, note=note, kind="发布", snapshot=copy.deepcopy(d.snapshot), changes=changes)
    db.add(v)
    db.flush()
    d.base_version = v.id
    db.add(AuditLog(user=user, action="发布配置", target=f"版本 {v.id}", detail={"note": note, "changes": changes}))
    db.commit()
    return v


def discard(db, user):
    d, base = draft(db), latest(db)
    d.snapshot, d.base_version = copy.deepcopy(base.snapshot), base.id
    db.add(AuditLog(user=user, action="放弃草稿", target=f"回到版本 {base.id}"))
    db.commit()


def emergency(db, user, note, fn, action, target):
    """应急变更：fn 同时施用到最新版本（生成新版本，立即生效）和草稿。"""
    base = latest(db)
    snap = copy.deepcopy(base.snapshot)
    fn(snap)
    v = ConfigVersion(author=user, note=note, kind="应急", snapshot=snap,
                      changes=analysis.diff(base.snapshot, snap))
    db.add(v)
    db.flush()
    d = draft(db)
    ds = copy.deepcopy(d.snapshot)
    fn(ds)
    d.snapshot = ds
    if d.base_version == base.id:
        d.base_version = v.id
    db.add(AuditLog(user=user, action=action, target=target, detail={"note": note, "version": v.id}))
    db.commit()
    return v
