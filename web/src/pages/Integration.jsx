// 对外服务：对外接口（别人调我们）、外部接口（我们调别人）、MCP 服务、调用日志。
import { useEffect, useState } from "react";

import { api, dt, num } from "../api.js";
import { Button, Drawer, Empty, Field, LoadError, Modal, Notice, SkeletonRows, useToast } from "../components/ui.jsx";

const TABS = [["api", "对外接口"], ["endpoints", "外部接口"], ["mcp", "MCP 服务"], ["logs", "调用日志"]];
const ORIGIN = window.location.origin;

function Copy({ text, label = "复制" }) {
  const toast = useToast();
  return <Button kind="link" onClick={() => navigator.clipboard?.writeText(text).then(() => toast("已复制"), () => toast("复制失败，请手动选中复制"))}>{label}</Button>;
}

function Code({ children }) {
  return <pre className="log" style={{ maxHeight: 320 }}>{children}</pre>;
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
function ClientDrawer({ kind, meta, initial, onClose, onSaved }) {
  const edit = !!initial;
  const [f, setF] = useState(initial ? { ...initial, ip: (initial.ip_allowlist || []).join("\n") }
    : { name: "", scopes: kind === "api" ? ["submit", "query"] : [], ip: "", note: "", enabled: true });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const options = kind === "api" ? Object.entries(meta.api_scopes) : meta.mcp_tools.map((t) => [t.name, `${t.title}${t.write ? "（写操作）" : ""}`]);
  const toggle = (k) => setF({ ...f, scopes: f.scopes.includes(k) ? f.scopes.filter((x) => x !== k) : [...f.scopes, k] });
  const save = async () => {
    if (!f.name.trim()) { setErr("请填写名称"); return; }
    setBusy(true);
    const body = { name: f.name.trim(), scopes: f.scopes, ip_allowlist: f.ip.split(/[\s,，]+/).filter(Boolean), note: f.note, enabled: f.enabled };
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
        <Field label={kind === "api" ? "接口权限" : "可用工具"} required={kind === "api"}
          hint={kind === "mcp" ? "都不勾 = 可用「MCP 服务」里开启的全部工具" : undefined}>
          <div className="stack">{options.map(([k, l]) => (
            <label key={k} className="check"><input type="checkbox" checked={f.scopes.includes(k)} onChange={() => toggle(k)} />{l}</label>))}</div>
        </Field>
        <Field label="IP 白名单" hint="每行一个，支持前缀通配如 10.1.2.*；留空不限制（生产环境建议填写）">
          <textarea className="textarea" value={f.ip} onChange={(e) => setF({ ...f, ip: e.target.value })} placeholder={"10.1.2.15\n10.1.3.*"} />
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
  const toolTitle = (n) => d?.mcp_tools.find((t) => t.name === n)?.title || n;
  return (
    <section className="card">
      <header><h2>{title}</h2><span className="hint">{hint}</span>
        {canManage && <div className="actions"><Button kind="primary" onClick={() => setDrawer({})}>{kind === "api" ? "新增调用方" : "新建令牌"}</Button></div>}
      </header>
      {error ? <LoadError error={error} onRetry={load} /> : !d ? <SkeletonRows rows={3} /> : d.items.length === 0
        ? <Empty title={kind === "api" ? "还没有调用方" : "还没有令牌"} desc={kind === "api" ? "新增调用方后把 AppKey 和签名密钥交给对方系统。" : "新建令牌后填到 MCP 客户端的请求头里。"} /> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>名称</th><th>状态</th>{kind === "api" && <th>AppKey</th>}<th>{kind === "api" ? "权限" : "可用工具"}</th><th>IP 白名单</th>
            <th className="num">最近调用</th><th className="num">创建</th>{canManage && <th className="ops">操作</th>}</tr></thead>
          <tbody>{d.items.map((c) => (
            <tr key={c.id}>
              <td><div className="cell-main">{c.name}</div>{c.note && <div className="cell-sub ellipsis">{c.note}</div>}</td>
              <td>{c.enabled ? <span className="tag success">启用</span> : <span className="tag">停用</span>}</td>
              {kind === "api" && <td className="mono nowrap">{c.app_key} <Copy text={c.app_key} /></td>}
              <td className="cell-sub">{kind === "api" ? c.scopes.map((s) => d.api_scopes[s]).join("、") : c.scopes.length ? c.scopes.map(toolTitle).join("、") : "全部已开启的工具"}</td>
              <td className="cell-sub">{c.ip_allowlist.length ? c.ip_allowlist.join("、") : "不限"}</td>
              <td className="num">{dt(c.last_used_at)}</td>
              <td className="num">{dt(c.created_at)}<div className="cell-sub">{c.created_by}</div></td>
              {canManage && <td className="ops nowrap">
                <Button kind="link" onClick={() => setDrawer(c)}>编辑</Button>
                <Button kind="link" onClick={() => setConfirm({ type: "reset", c })}>重置{kind === "api" ? "密钥" : "令牌"}</Button>
                <Button kind="link" onClick={() => setConfirm({ type: "delete", c })}>删除</Button>
              </td>}
            </tr>))}</tbody>
        </table></div>)}
      {drawer && <ClientDrawer kind={kind} meta={d} initial={drawer.id ? drawer : null} onClose={() => setDrawer(null)}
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

function ApiDocs() {
  const py = `import hashlib, hmac, json, time, requests

APP_KEY, SECRET = "<AppKey>", "<签名密钥>"
BASE = "${ORIGIN}"

def call(method, path, body=None):
    raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
    ts = str(int(time.time()))
    to_sign = f"{method}\\n{path}\\n{ts}\\n{hashlib.sha256(raw).hexdigest()}"
    sig = hmac.new(SECRET.encode(), to_sign.encode(), hashlib.sha256).hexdigest()
    headers = {"X-App-Key": APP_KEY, "X-Timestamp": ts, "X-Signature": sig, "Content-Type": "application/json"}
    return requests.request(method, BASE + path, data=raw or None, headers=headers)

# 提交计算（异步，返回任务号）
r = call("POST", "/open/v1/allocation-tasks", {
    "request_id": "HD-20261104-0001",          # 幂等键：重复提交返回原任务
    "callback_tag": "可选，推送时原样带回",
    "options": {"use_inventory": False},
    "order_lines": [{"订单编号": "F260086", "款号": "AYKWC69", "尺码": "M", "合计需求数量": 120, "确认交期": "2026-10-25"}],
})
task_id = r.json()["task_id"]

# 查询（签名只含路径，不含 ? 后的参数）
call("GET", f"/open/v1/allocation-tasks/{task_id}")`;
  return (
    <section className="card">
      <header><h2>接口文档</h2><span className="hint">交给调用方开发</span></header>
      <div className="card-body stack-lg">
        <div className="table-wrap"><table className="table compact">
          <thead><tr><th>接口</th><th>权限</th><th>说明</th></tr></thead>
          <tbody>
            <tr><td className="mono nowrap">POST /open/v1/allocation-tasks</td><td>提交计算</td><td>提交订单明细，异步计算，返回 202 和任务号。order_lines 每行字段同分仓订单信息表，必含 订单编号、款号、尺码、合计需求数量、确认交期。校验错误返回 400，逐行列出问题。</td></tr>
            <tr><td className="mono nowrap">GET /open/v1/allocation-tasks/{"{task_id}"}</td><td>查询任务与结果</td><td>查询状态与摘要；加 <code>?with_result=true</code> 返回订单汇总与 SCCP 明细。只能查自己提交的任务。</td></tr>
            <tr><td className="nowrap">推送（我们 → 调用方）</td><td>—</td><td>计算结束后 POST 到「外部接口 → 推送计算结果」配置的地址：task_id、request_id、callback_tag、status、order_summary、sccp_detail。失败按配置重试，可在上方手动重新推送。</td></tr>
          </tbody>
        </table></div>
        <div>
          <h3 className="sub-title" style={{ marginTop: 0 }}>签名</h3>
          <p style={{ margin: "4px 0" }}>请求头带 <code>X-App-Key</code>、<code>X-Timestamp</code>（Unix 秒，与服务器相差 ≤ 5 分钟）、<code>X-Signature</code>：</p>
          <Code>{`X-Signature = hex( HMAC_SHA256( 签名密钥, "<方法>\\n<路径>\\n<时间戳>\\n<sha256(请求体) 的 hex>" ) )`}</Code>
        </div>
        <div>
          <div className="row"><h3 className="sub-title" style={{ margin: 0 }}>Python 示例</h3><Copy text={py} label="复制代码" /></div>
          <Code>{py}</Code>
        </div>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- 外部接口
function EndpointDrawer({ ep, onClose, onSaved }) {
  const blank = { name: "", purpose: "", url: "", method: "POST", auth_type: "none", auth_header: "", secret_env: "", timeout_sec: 15, retries: 3, enabled: false, note: "" };
  const [f, setF] = useState(ep ? { ...blank, ...ep } : blank);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.type === "number" ? +e.target.value : e.target.value });
  const save = async () => {
    setBusy(true);
    const body = Object.fromEntries(Object.keys(blank).map((k) => [k, f[k]]));
    try { onSaved(ep ? await api.putEndpoint(ep.key, body) : await api.addEndpoint(body)); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Drawer title={ep ? `编辑 ${ep.name}` : "新增外部接口"} onClose={onClose}
      footer={<><Button onClick={onClose}>取消</Button><Button kind="primary" loading={busy} onClick={save}>保存</Button></>}>
      <div className="form">
        {err && <Notice tone="danger">{err}</Notice>}
        {ep?.builtin ? <Notice tone="info" title={ep.name}>{ep.purpose}</Notice> : <>
          <Field label="名称" required><input className="input" value={f.name} onChange={set("name")} /></Field>
          <Field label="用途"><input className="input" value={f.purpose} onChange={set("purpose")} /></Field>
        </>}
        <div className="form-row" style={{ gridTemplateColumns: "120px 1fr" }}>
          <Field label="方法"><select className="select" value={f.method} onChange={set("method")}><option>POST</option><option>PUT</option><option>GET</option></select></Field>
          <Field label="地址" hint="对方提供的完整地址，生产环境用 https"><input className="input" value={f.url} onChange={set("url")} placeholder="https://" /></Field>
        </div>
        <Field label="鉴权方式">
          <select className="select" value={f.auth_type} onChange={set("auth_type")}>
            <option value="none">不需要</option><option value="bearer">Authorization: Bearer 密钥</option><option value="header">自定义请求头</option>
          </select>
        </Field>
        {f.auth_type === "header" && <Field label="请求头名" required><input className="input" value={f.auth_header} onChange={set("auth_header")} placeholder="X-Api-Key" /></Field>}
        {f.auth_type !== "none" && <Field label="密钥所在的环境变量" required hint="密钥不存平台数据库：请运维在服务器上设置这个环境变量后重启服务">
          <input className="input num" value={f.secret_env} onChange={set("secret_env")} placeholder="HAIDING_PUSH_TOKEN" /></Field>}
        <div className="form-row">
          <Field label="超时（秒）"><input className="input" type="number" min={1} max={120} value={f.timeout_sec} onChange={set("timeout_sec")} /></Field>
          <Field label="失败重试次数" hint="间隔 1、2、4… 秒"><input className="input" type="number" min={0} max={10} value={f.retries} onChange={set("retries")} /></Field>
        </div>
        <Field label="备注"><input className="input" value={f.note} onChange={set("note")} /></Field>
        <label className="check"><input type="checkbox" checked={f.enabled} onChange={set("enabled")} />启用</label>
      </div>
    </Drawer>
  );
}

function EndpointsTab({ canManage }) {
  const toast = useToast();
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const [drawer, setDrawer] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [testing, setTesting] = useState("");
  const load = () => { setError(""); api.endpoints().then(setD).catch((e) => setError(e.message)); };
  useEffect(load, []);
  const test = async (e) => {
    setTesting(e.key);
    try { const r = await api.testEndpoint(e.key); toast(r.ok ? `连通正常（${r.status}）` : `连通失败：${r.message}`, r.ok ? undefined : "error"); }
    catch (x) { toast(x.message, "error"); } finally { setTesting(""); }
  };
  const authText = (e) => ({ none: "不需要", bearer: "Bearer", header: e.auth_header }[e.auth_type]);
  return (
    <section className="card">
      <header><h2>外部接口</h2><span className="hint">平台主动调用的其他系统；密钥放在服务器环境变量里</span>
        {canManage && <div className="actions"><Button onClick={() => setDrawer({})}>新增外部接口</Button></div>}</header>
      {error ? <LoadError error={error} onRetry={load} /> : !d ? <SkeletonRows rows={3} /> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>接口</th><th>状态</th><th>地址</th><th>鉴权</th><th className="num">超时 / 重试</th><th className="num">修改</th>{canManage && <th className="ops">操作</th>}</tr></thead>
          <tbody>{d.items.map((e) => (
            <tr key={e.key}>
              <td style={{ maxWidth: 280 }}><div className="cell-main">{e.name}</div><div className="cell-sub">{e.purpose}</div></td>
              <td><div className="stack" style={{ gap: 4 }}>{e.enabled ? <span className="tag success">启用</span> : <span className="tag">停用</span>}
                {e.wired ? <span className="tag primary plain">已接入流程</span> : e.builtin ? <span className="tag warning plain">预留</span> : null}</div></td>
              <td className="cell-sub mono" style={{ wordBreak: "break-all", maxWidth: 260 }}>{e.url ? `${e.method} ${e.url}` : "未配置"}</td>
              <td>{authText(e)}{e.secret.needed && <div className="cell-sub">{e.secret_env}：{e.secret.set ? <span className="check-mark">已设置</span> : <span className="field-error">服务器未设置</span>}</div>}</td>
              <td className="num">{e.timeout_sec}s / {e.retries} 次</td>
              <td className="num">{dt(e.updated_at)}<div className="cell-sub">{e.updated_by}</div></td>
              {canManage && <td className="ops nowrap">
                <Button kind="link" onClick={() => setDrawer(e)}>编辑</Button>
                <Button kind="link" loading={testing === e.key} disabled={!e.url} onClick={() => test(e)}>测试连接</Button>
                {!e.builtin && <Button kind="link" onClick={() => setConfirm(e)}>删除</Button>}
              </td>}
            </tr>))}</tbody>
        </table></div>)}
      <div className="card-body"><p className="hint" style={{ margin: 0 }}>「测试连接」会向该地址发送一条 {"{\"test\": true}"} 的请求（GET 不带请求体），对方需能识别并忽略测试请求。</p></div>
      {drawer && <EndpointDrawer ep={drawer.key ? drawer : null} onClose={() => setDrawer(null)} onSaved={() => { setDrawer(null); toast("已保存"); load(); }} />}
      {confirm && <Confirm title={`删除「${confirm.name}」`} confirmText="删除接口" desc="删除这条外部接口配置。" onClose={() => setConfirm(null)}
        onConfirm={async () => { await api.deleteEndpoint(confirm.key); toast("已删除"); load(); }} />}
    </section>
  );
}

// ---------------------------------------------------------------- MCP
function McpTab({ canManage }) {
  const toast = useToast();
  const [d, setD] = useState(null);
  const [f, setF] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => { setError(""); api.mcp().then((x) => { setD(x); setF({ enabled: x.enabled, tools: x.tools }); }).catch((e) => setError(e.message)); };
  useEffect(load, []);
  const dirty = d && f && (f.enabled !== d.enabled || [...f.tools].sort().join() !== [...d.tools].sort().join());
  const save = async () => {
    setBusy(true);
    try { const x = await api.putMcp(f); setD(x); toast("已保存，立即生效"); } catch (e) { toast(e.message, "error"); } finally { setBusy(false); }
  };
  const cfg = `{
  "mcpServers": {
    "fencang": {
      "type": "http",
      "url": "${ORIGIN}/mcp",
      "headers": { "Authorization": "Bearer <令牌>" }
    }
  }
}`;
  if (error) return <section className="card"><LoadError error={error} onRetry={load} /></section>;
  if (!d) return <section className="card"><SkeletonRows rows={5} /></section>;
  return (
    <div className="stack-lg">
      <section className="card">
        <header><h2>MCP 服务</h2><span className="hint">让 AI 助手等 MCP 客户端查询分仓数据</span>
          {canManage && <div className="actions"><Button kind="primary" disabled={!dirty} loading={busy} onClick={save}>保存设置</Button></div>}</header>
        <div className="card-body stack-lg">
          <fieldset className="plain" disabled={!canManage} style={{ border: 0, padding: 0, margin: 0 }}>
            <label className="check"><input type="checkbox" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} />
              开启 MCP 服务（关闭时所有令牌都无法调用）</label>
          </fieldset>
          <dl className="kv kv2 kv-wide">
            <div><dt>服务地址</dt><dd className="num">{ORIGIN}/mcp <Copy text={`${ORIGIN}/mcp`} /></dd></div>
            <div><dt>传输方式</dt><dd>Streamable HTTP（POST，JSON 响应）</dd></div>
            <div><dt>鉴权</dt><dd>Authorization: Bearer &lt;令牌&gt;</dd></div>
            <div><dt>协议版本</dt><dd className="num">{d.protocols.join("、")}</dd></div>
          </dl>
          <div className="table-wrap"><table className="table compact">
            <thead><tr><th style={{ width: 64 }}>开启</th><th>工具</th><th>说明</th><th>类型</th></tr></thead>
            <tbody>{d.catalog.map((t) => (
              <tr key={t.name}>
                <td><input type="checkbox" aria-label={`开启${t.title}`} disabled={!canManage} checked={f.tools.includes(t.name)}
                  onChange={(e) => setF({ ...f, tools: e.target.checked ? [...f.tools, t.name] : f.tools.filter((x) => x !== t.name) })} /></td>
                <td><div className="cell-main">{t.title}</div><div className="cell-sub mono">{t.name}</div></td>
                <td className="cell-sub">{t.description}</td>
                <td>{t.write ? <span className="tag warning">写操作</span> : <span className="tag">只读</span>}</td>
              </tr>))}</tbody>
          </table></div>
          {f.tools.includes("submit_allocation") && <Notice tone="warning">已开启写操作工具「提交分仓计算」：持有令牌的客户端可以发起计算（任务来源记为「接口」）。</Notice>}
        </div>
      </section>
      <ClientsCard kind="mcp" canManage={canManage} title="MCP 令牌" hint="每个使用方一个令牌，可限定工具和来源 IP" />
      <section className="card">
        <header><h2>接入说明</h2><span className="hint">MCP 客户端配置示例（把 &lt;令牌&gt; 换成上面生成的令牌）</span>
          <div className="actions"><Copy text={cfg} label="复制配置" /></div></header>
        <div className="card-body"><Code>{cfg}</Code></div>
      </section>
    </div>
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
        <Field label="方向"><select className="select" style={{ width: 120 }} value={f.direction} onChange={(e) => { setPage(1); setF({ ...f, direction: e.target.value }); }}>
          <option value="">全部</option><option>入站</option><option>出站</option><option>MCP</option></select></Field>
        <Field label="结果"><select className="select" style={{ width: 120 }} value={f.ok} onChange={(e) => { setPage(1); setF({ ...f, ok: e.target.value }); }}>
          <option value="">全部</option><option value="1">成功</option><option value="0">失败</option></select></Field>
        <Field label="搜索"><input className="input" style={{ width: 240 }} placeholder="调用方 / 接口 / 任务号" value={f.q}
          onChange={(e) => setF({ ...f, q: e.target.value })} onKeyDown={(e) => e.key === "Enter" && (setPage(1), load())} /></Field>
        <Button onClick={() => { setPage(1); load(); }}>查询</Button>
      </div>
      {error ? <LoadError error={error} onRetry={load} /> : !d ? <SkeletonRows rows={8} /> : d.items.length === 0 ? <Empty title="没有调用记录" /> : <>
        <div className="table-wrap"><table className="table compact">
          <thead><tr><th className="num">时间</th><th>方向</th><th>对象</th><th>动作</th><th>结果</th><th className="num">状态码</th><th className="num">耗时</th><th>来源 IP</th><th>关联</th></tr></thead>
          <tbody>{d.items.map((x) => (
            <tr key={x.id}>
              <td className="num nowrap">{dt(x.at)}</td><td>{x.direction}</td><td className="nowrap">{x.party}</td>
              <td className="cell-sub mono" style={{ maxWidth: 280, wordBreak: "break-all" }}>{x.action}</td>
              <td>{x.ok ? <span className="tag success">成功</span> : <span className="tag danger">失败</span>}
                {x.error && <div className="cell-sub field-error ellipsis" title={x.error}>{x.error}</div>}</td>
              <td className="num">{x.status || "—"}</td><td className="num">{num(x.ms)} ms</td>
              <td className="num cell-sub">{x.ip || "—"}</td><td className="num cell-sub">{x.ref || "—"}</td>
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
  const [ov, setOv] = useState(null);
  useEffect(() => { api.integrationOverview().then(setOv).catch(() => setOv(null)); }, [tab]);
  return (
    <div className="page">
      <div className="page-head"><div>
        <h1>对外服务</h1>
        <p>管理外部系统调用我们的接口、我们调用的外部接口，以及对外提供的 MCP 服务。所有调用都有日志。</p>
      </div></div>
      {!canManage && <Notice tone="info">你可以查看，不能修改。需要修改请联系管理员开通「管理接口与 MCP」权限。</Notice>}
      {ov && <div className="stats cols-4">
        <div className="stat"><span className="label">对外接口调用方</span><span className="value num">{ov.api_clients}<small>个启用</small></span>
          <span className="sub">近 24 小时调用 {num(ov.last24h["入站"].calls)} 次，失败 {num(ov.last24h["入站"].failed)}</span></div>
        <div className="stat"><span className="label">外部接口</span><span className="value num">{ov.endpoints.enabled}<small>/ {ov.endpoints.total} 启用</small></span>
          <span className="sub">近 24 小时调用 {num(ov.last24h["出站"].calls)} 次，失败 {num(ov.last24h["出站"].failed)}</span></div>
        <div className="stat"><span className="label">MCP 服务</span><span className="value">{ov.mcp.enabled ? <span className="tag success">已开启</span> : <span className="tag">未开启</span>}</span>
          <span className="sub">{ov.mcp.tools} 个工具 · {ov.mcp_clients} 个令牌 · 近 24 小时 {num(ov.last24h.MCP.calls)} 次</span></div>
        <div className="stat"><span className="label">待推送 / 推送失败</span><span className="value num">{num(ov.pending_push)}<small>次</small></span>
          <span className="sub">在「对外接口」里可重新推送</span></div>
      </div>}
      <div className="tabs" role="tablist">{TABS.map(([k, l]) => (
        <button key={k} role="tab" aria-selected={tab === k} onClick={() => { window.location.hash = `#/integration/${k}`; }}>{l}</button>))}</div>
      {tab === "api" && <div className="stack-lg">
        <ClientsCard kind="api" canManage={canManage} title="调用方" hint="每个外部系统一组 AppKey + 签名密钥" />
        <RequestsCard canManage={canManage} />
        <ApiDocs />
      </div>}
      {tab === "endpoints" && <EndpointsTab canManage={canManage} />}
      {tab === "mcp" && <McpTab canManage={canManage} />}
      {tab === "logs" && <LogsTab />}
    </div>
  );
}
