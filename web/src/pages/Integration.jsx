// 对外服务：管理外部系统调用我们的开放接口（接入方 + 调用记录）。
import { useEffect, useState } from "react";

import { api, dt, num } from "../api.js";
import { Button, Drawer, Empty, Field, LoadError, Modal, Notice, Select, SkeletonRows, useToast } from "../components/ui.jsx";

// MVP：接入方（海鼎调我们）、调用记录。
const TABS = [["api", "接入方"], ["logs", "调用记录"]];

function Copy({ text, label = "复制" }) {
  const toast = useToast();
  return <Button kind="link" onClick={() => navigator.clipboard?.writeText(text).then(() => toast("已复制"), () => toast("复制失败，请手动选中复制"))}>{label}</Button>;
}

function Confirm({ title, desc, confirmText, onClose, onConfirm }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const go = async () => { setBusy(true); try { await onConfirm(); onClose(); } catch (e) { setErr(e.message); } finally { setBusy(false); } };
  return (
    <Modal title={title} onClose={onClose} footer={<><Button onClick={onClose}>取消</Button><Button kind="danger" loading={busy} onClick={go}>{confirmText}</Button></>}>
      <div className="stack">{err && <Notice tone="danger">{err}</Notice>}<p style={{ margin: 0 }}>{desc}</p></div>
    </Modal>
  );
}

// 新建 / 重置后只显示一次的凭证
function CredentialModal({ cred, kind, onClose }) {
  return (
    <Modal title={kind === "api" ? "调用凭证" : "MCP 令牌"} onClose={onClose} footer={<Button kind="primary" onClick={onClose}>我已妥善保存</Button>}>
      <div className="stack">
        <Notice tone="warning" title="只显示这一次">关闭后无法再查看{kind === "api" ? "密钥" : "令牌"}；丢失只能重置（旧的立即失效）。请通过安全渠道交给对方。</Notice>
        {cred.app_key && <Field label="AppKey"><div className="row"><code className="num">{cred.app_key}</code><Copy text={cred.app_key} /></div></Field>}
        {cred.secret && <Field label="签名密钥"><div className="row"><code className="num" style={{ wordBreak: "break-all" }}>{cred.secret}</code><Copy text={cred.secret} /></div></Field>}
        {cred.token && <Field label="令牌"><div className="row"><code className="num" style={{ wordBreak: "break-all" }}>{cred.token}</code><Copy text={cred.token} /></div></Field>}
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- 调用方（api / mcp 共用）
function ClientDrawer({ kind, initial, onClose, onSaved }) {
  const edit = !!initial;
  const [f, setF] = useState(initial ? { ...initial }
    : { name: "", scopes: kind === "api" ? ["submit", "query"] : [], note: "", enabled: true });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    if (!f.name.trim()) { setErr("请填写名称"); return; }
    setBusy(true);
    const body = { name: f.name.trim(), scopes: f.scopes || (kind === "api" ? ["submit", "query"] : []), ip_allowlist: [], note: f.note, enabled: f.enabled };
    try {
      const r = edit ? await api.putClient(initial.id, body) : await api.createClient({ kind, ...body });
      onSaved(r);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Drawer title={edit ? `编辑 ${initial.name}` : kind === "api" ? "新增调用方" : "新建 MCP 令牌"} onClose={onClose}
      footer={<><Button onClick={onClose}>取消</Button><Button kind="primary" loading={busy} onClick={save}>{edit ? "保存修改" : kind === "api" ? "创建并生成密钥" : "创建并生成令牌"}</Button></>}>
      <div className="form">
        {err && <Notice tone="danger">{err}</Notice>}
        <Field label="名称" required hint={kind === "api" ? "调用方系统，如：海鼎" : "使用方，如：业务助手（Claude）"}>
          <input className="input" maxLength={64} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        </Field>
        <Field label="备注"><input className="input" maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
        {edit && <label className="check"><input type="checkbox" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} />启用（停用后立即拒绝调用）</label>}
      </div>
    </Drawer>
  );
}

function ClientsCard({ kind, canManage, title, hint }) {
  const toast = useToast();
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const [drawer, setDrawer] = useState(null);       // {} = 新建；client = 编辑
  const [cred, setCred] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const load = () => { setError(""); api.clients(kind).then(setD).catch((e) => setError(e.message)); };
  useEffect(load, [kind]);
  return (
    <section className="card">
      <header><h2>{title}</h2><span className="hint">{hint}</span>
        {canManage && <div className="actions"><Button kind="primary" onClick={() => setDrawer({})}>{kind === "api" ? "新增调用方" : "新建令牌"}</Button></div>}
      </header>
      {error ? <LoadError error={error} onRetry={load} /> : !d ? <SkeletonRows rows={3} /> : d.items.length === 0
        ? <Empty title={kind === "api" ? "还没有调用方" : "还没有令牌"} desc={kind === "api" ? "新增调用方后把 AppKey 和签名密钥交给对方系统。" : "新建令牌后填到 MCP 客户端的请求头里。"} /> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>名称</th><th>状态</th>{kind === "api" && <th>AppKey</th>}<th className="num">创建</th>{canManage && <th className="ops">操作</th>}</tr></thead>
          <tbody>{d.items.map((c) => (
            <tr key={c.id}>
              <td><div className="cell-main">{c.name}</div>{c.note && <div className="cell-sub ellipsis">{c.note}</div>}</td>
              <td>{c.enabled ? <span className="tag success">启用</span> : <span className="tag">停用</span>}</td>
              {kind === "api" && <td className="mono nowrap">{c.app_key} <Copy text={c.app_key} /></td>}
              <td className="num">{dt(c.created_at)}<div className="cell-sub">{c.created_by}</div></td>
              {canManage && <td className="ops nowrap">
                <Button kind="link" onClick={() => setDrawer(c)}>编辑</Button>
                <Button kind="link" onClick={() => setConfirm({ type: "reset", c })}>重置{kind === "api" ? "密钥" : "令牌"}</Button>
                <Button kind="link" onClick={() => setConfirm({ type: "delete", c })}>删除</Button>
              </td>}
            </tr>))}</tbody>
        </table></div>)}
      {drawer && <ClientDrawer kind={kind} initial={drawer.id ? drawer : null} onClose={() => setDrawer(null)}
        onSaved={(r) => { setDrawer(null); if (r.credential) setCred(r.credential); else toast("已保存"); load(); }} />}
      {cred && <CredentialModal cred={cred} kind={kind} onClose={() => setCred(null)} />}
      {confirm?.type === "reset" && <Confirm title={`重置「${confirm.c.name}」的${kind === "api" ? "密钥" : "令牌"}`} confirmText="重置"
        desc="旧的立即失效，对方系统要换成新的才能继续调用。" onClose={() => setConfirm(null)}
        onConfirm={async () => { const r = await api.resetClient(confirm.c.id); setCred(r.credential); load(); }} />}
      {confirm?.type === "delete" && <Confirm title={`删除「${confirm.c.name}」`} confirmText="删除调用方"
        desc="删除后该调用方立即无法调用；历史提交记录和调用日志保留。" onClose={() => setConfirm(null)}
        onConfirm={async () => { await api.deleteClient(confirm.c.id); toast("已删除"); load(); }} />}
    </section>
  );
}

function RequestsCard({ canManage }) {
  const toast = useToast();
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const load = () => { setError(""); api.apiRequests().then(setD).catch((e) => setError(e.message)); };
  useEffect(load, []);
  const tone = { 已推送: "success", 推送失败: "danger", 待推送: "primary", 未配置: "warning" };
  return (
    <section className="card">
      <header><h2>接口提交与结果推送</h2><span className="hint">最近 100 次；计算完成后按「外部接口 → 推送计算结果」推回调用方</span>
        <div className="actions"><Button onClick={load}>刷新</Button></div></header>
      {error ? <LoadError error={error} onRetry={load} /> : !d ? <SkeletonRows rows={3} /> : d.items.length === 0
        ? <Empty title="还没有接口提交" desc="调用方通过开放接口提交计算后显示在这里。" /> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>request_id</th><th>调用方</th><th>任务</th><th>推送</th><th className="num">推送次数</th><th className="num">提交时间</th>{canManage && <th className="ops">操作</th>}</tr></thead>
          <tbody>{d.items.map((x) => (
            <tr key={x.id}>
              <td className="cell-main mono">{x.request_id}</td><td>{x.client}</td>
              <td>{x.task_no ? <a href={`#/tasks/${x.task_id}`}>{x.task_no}</a> : "—"}<div className="cell-sub">{x.task_status}</div></td>
              <td><span className={`tag ${tone[x.push_status] || ""}`}>{x.push_status}</span>
                {x.push_error && <div className="cell-sub field-error ellipsis" title={x.push_error}>{x.push_error}</div>}
                {x.push_status === "未配置" && <div className="cell-sub">没有启用推送地址，对方需主动查询</div>}</td>
              <td className="num">{x.push_attempts}</td><td className="num">{dt(x.created_at)}</td>
              {canManage && <td className="ops">{x.task_status && x.task_status !== "计算中" &&
                <Button kind="link" onClick={async () => { try { await api.repush(x.id); toast("已重新推送，稍后刷新查看结果"); } catch (e) { toast(e.message, "error"); } }}>重新推送</Button>}</td>}
            </tr>))}</tbody>
        </table></div>)}
    </section>
  );
}

// ---------------------------------------------------------------- 日志
function LogsTab() {
  const [f, setF] = useState({ direction: "", ok: "", q: "" });
  const [page, setPage] = useState(1);
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const size = 50;
  const load = () => { setError(""); api.integrationLogs({ ...f, page, size }).then(setD).catch((e) => setError(e.message)); };
  useEffect(load, [page, f.direction, f.ok]);  // eslint-disable-line react-hooks/exhaustive-deps
  const pages = d ? Math.max(1, Math.ceil(d.total / size)) : 1;
  return (
    <section className="card">
      <div className="filters">
        <Field label="方向"><Select width={120} value={f.direction} onChange={(v) => { setPage(1); setF({ ...f, direction: v }); }} ariaLabel="方向" options={[{ value: "", label: "全部" }, { value: "入站", label: "入站" }, { value: "出站", label: "出站" }, { value: "MCP", label: "MCP" }]} /></Field>
        <Field label="结果"><Select width={120} value={f.ok} onChange={(v) => { setPage(1); setF({ ...f, ok: v }); }} ariaLabel="结果" options={[{ value: "", label: "全部" }, { value: "1", label: "成功" }, { value: "0", label: "失败" }]} /></Field>
        <Field label="搜索"><input className="input" style={{ width: 240 }} placeholder="调用方 / 接口 / 任务号" value={f.q}
          onChange={(e) => setF({ ...f, q: e.target.value })} onKeyDown={(e) => e.key === "Enter" && (setPage(1), load())} /></Field>
        <Button onClick={() => { setPage(1); load(); }}>查询</Button>
      </div>
      {error ? <LoadError error={error} onRetry={load} /> : !d ? <SkeletonRows rows={8} /> : d.items.length === 0 ? <Empty title="没有调用记录" /> : <>
        <div className="table-wrap"><table className="table compact">
          <thead><tr><th className="num">时间</th><th>接入方</th><th>接口</th><th>结果</th><th className="num">耗时</th></tr></thead>
          <tbody>{d.items.map((x) => (
            <tr key={x.id}>
              <td className="num nowrap">{dt(x.at)}</td>
              <td className="nowrap">{x.party}</td>
              <td className="cell-sub mono" style={{ maxWidth: 320, wordBreak: "break-all" }}>{x.action}</td>
              <td>{x.ok ? <span className="tag success">成功</span> : <span className="tag danger">失败</span>}
                {x.error && <div className="cell-sub field-error ellipsis" title={x.error}>{x.error}</div>}</td>
              <td className="num">{num(x.ms)} ms</td>
            </tr>))}</tbody>
        </table></div>
        <div className="pager">
          <span>共 {num(d.total)} 条</span>
          <Button disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</Button>
          <span className="num">{page} / {pages}</span>
          <Button disabled={page >= pages} onClick={() => setPage(page + 1)}>下一页</Button>
        </div>
      </>}
    </section>
  );
}

export default function Integration({ me, sub }) {
  const tab = TABS.some(([k]) => k === sub) ? sub : "api";
  const canManage = me.perms.includes("integration_manage");
  return (
    <div className="page">
      <div className="page-head"><div>
        <h1>对外服务</h1>
        <p>管理对外对接：海鼎等系统调用我们的接口，以及调用记录。</p>
      </div></div>
      {!canManage && <Notice tone="info">你可以查看，不能修改。需要修改请联系管理员开通「管理对外接口」权限。</Notice>}
      <div className="tabs" role="tablist">{TABS.map(([k, l]) => (
        <button key={k} role="tab" aria-selected={tab === k} onClick={() => { window.location.hash = `#/integration/${k}`; }}>{l}</button>))}</div>
      {tab === "api" && <ClientsCard kind="api" canManage={canManage} title="接入方" hint="每个外部系统一组 AppKey + 签名密钥" />}
      {tab === "logs" && <div className="stack-lg">
        <RequestsCard canManage={canManage} />
        <LogsTab />
      </div>}
    </div>
  );
}
