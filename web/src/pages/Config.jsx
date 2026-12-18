// 配置：调整分仓（高频操作）、基础设置（低频地基）、应急暂停、生效预览，用页签切换。
// 所有修改先进草稿，在本页顶部统一发布；没有编辑权限时页面只读。
import { useCallback, useEffect, useState } from "react";

import { api } from "../api.js";
import { ConfigCtx } from "../context.js";
import { Button, Field, LoadError, Modal, Notice, SkeletonRows, useToast } from "../components/ui.jsx";
import Adjust from "./Adjust.jsx";
import Base from "./Base.jsx";
import Emergency from "./Emergency.jsx";
import Overview from "./Overview.jsx";

const TABS = [
  { id: "adjust", label: "调整分仓", el: Adjust },
  { id: "base", label: "基础设置", el: Base },
  { id: "emergency", label: "应急措施", el: Emergency, perm: "emergency" },
  { id: "preview", label: "效果预览", el: Overview },
];

function PublishModal({ draft, onClose, onDone }) {
  const toast = useToast();
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const { errors, warnings } = draft.validation;
  const submit = async () => {
    if (!note.trim()) { setErr("请填写本次发布的依据"); return; }
    setBusy(true);
    try {
      const v = await api.publish(note.trim());
      toast(`已发布为版本 ${v.id}，之后的计算按新版本执行`);
      onDone();
      onClose();
    } catch (e) { setErr(e.message + (e.details.length ? "：" + e.details.join("；") : "")); }
    finally { setBusy(false); }
  };
  return (
    <Modal wide title={`发布 ${draft.pending.length} 项配置变更`} onClose={onClose} footer={<>
      <Button kind="link" onClick={() => { onClose(); window.location.hash = "#/config/preview"; }}>先预览效果</Button>
      <Button onClick={onClose}>取消</Button>
      <Button kind="primary" loading={busy} disabled={errors.length > 0} onClick={submit}>发布配置</Button>
    </>}>
      <div className="stack">
        {errors.length > 0 && <Notice tone="danger" title={`${errors.length} 个问题必须先修正`} items={errors} />}
        {warnings.length > 0 && <Notice tone="warning" title="请确认以下提示" items={warnings} />}
        <div className="table-wrap" style={{ maxHeight: 280 }}><table className="table compact">
          <thead><tr><th style={{ width: 120 }}>类别</th><th style={{ width: 64 }}>变更</th><th>对象</th></tr></thead>
          <tbody>{draft.pending.map((c, i) => (
            <tr key={i}><td>{c.section}</td><td>{c.action}</td><td>{c.key}</td></tr>))}</tbody>
        </table></div>
        <p className="hint" style={{ margin: 0 }}>发布后立即生效：之后提交的计算按新版本执行，已完成的计算不受影响。</p>
        <Field label="发布依据" required error={err}>
          <textarea className="textarea" value={note} onChange={(e) => setNote(e.target.value)}
            placeholder="例如：奉贤迁吴江第一批区域，业务 11-03 通知" />
        </Field>
      </div>
    </Modal>
  );
}

export default function Config({ me, sub }) {
  const toast = useToast();
  const [draft, setDraft] = useState(null);
  const [meta, setMeta] = useState(null);
  const [error, setError] = useState("");
  const [publishing, setPublishing] = useState(false);
  const canEdit = me.perms.includes("config_edit");
  const tabs = TABS;
  const tab = tabs.find((t) => t.id === sub) || tabs[0];

  const reload = useCallback(async () => {
    try {
      const [d, m] = await Promise.all([api.draft(), meta ? Promise.resolve(meta) : api.meta()]);
      setDraft(d); setMeta(m); setError("");
    } catch (e) { setError(e.message); }
  }, [meta]);
  useEffect(() => { reload(); }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  const run = useCallback(async (fn, okText) => {
    const r = await fn();
    await reload();
    if (okText) toast(okText);
    return r;
  }, [reload, toast]);

  const discard = async () => {
    if (!window.confirm(`放弃草稿里的 ${draft.pending.length} 项未发布变更？此操作不可撤销。`)) return;
    try { await run(() => api.discard(), "已放弃草稿，回到最新发布版本"); } catch (e) { toast(e.message, "error"); }
  };

  const pending = draft?.pending.length || 0;
  const editable = tab.perm ? me.perms.includes(tab.perm) : canEdit;
  const verLabel = draft?.latest
    ? `版本 ${draft.latest.id}（${draft.latest.created_at ? String(draft.latest.created_at).replace("T", " ").slice(5, 16) : ""}${draft.latest.note ? " · " + draft.latest.note : ""}）`
    : `版本 ${draft?.latest_version ?? ""}`;
  return (
    <ConfigCtx.Provider value={{ draft, meta, reload, run, user: me.name }}>
      <div className="page">
        <div className="page-head">
          <div>
            <h1>配置</h1>
            <p>调整分仓、基础设置与分仓规则。普通修改先存草稿、点「发布」才生效；「应急措施」立即生效。</p>
          </div>
          {draft && canEdit && <div className="actions">
            {pending > 0 && <Button onClick={discard}>放弃草稿</Button>}
            <Button kind="primary" disabled={pending === 0} onClick={() => setPublishing(true)}>
              发布配置{pending > 0 ? `（${pending}）` : ""}
            </Button>
          </div>}
        </div>

        {draft && (pending > 0
          ? <div className="draft-bar" role="status"><span className="badge-count">{pending}</span>
            <span className="grow">项修改尚未发布，计算仍使用 {verLabel}。</span>
            {draft.validation.errors.length > 0 && <span className="tag danger">{draft.validation.errors.length} 个问题需修正</span>}</div>
          : <p className="hint" style={{ margin: 0 }}>当前生效：{verLabel}，没有未发布的修改。</p>)}

        <div className="tabs" role="tablist" aria-label="配置分类">{tabs.map((t) => (
          <button key={t.id} role="tab" aria-selected={t.id === tab.id} onClick={() => { window.location.hash = `#/config/${t.id}`; }}>
            {t.label}{t.desc && <span className="hint">（{t.desc}）</span>}
          </button>))}</div>

        {!editable && tab.id !== "preview" && <Notice tone="info">你的账号只能查看这一页；需要修改请联系管理员开通「{tab.perm === "emergency" ? "应急暂停 / 恢复" : "修改并发布配置"}」权限。</Notice>}
        {error ? <section className="card"><LoadError error={error} onRetry={reload} /></section>
          : !draft ? <section className="card"><SkeletonRows rows={6} /></section>
            : <fieldset className="plain" disabled={!editable && tab.id !== "preview"}><tab.el /></fieldset>}
      </div>
      {publishing && draft && <PublishModal draft={draft} onClose={() => setPublishing(false)} onDone={reload} />}
    </ConfigCtx.Provider>
  );
}
