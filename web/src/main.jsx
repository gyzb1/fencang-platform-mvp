import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";

import "./styles/tokens.css";
import "./styles/app.css";
import { api, authEvents } from "./api.js";
import { Icon } from "./components/icons.jsx";
import { Button, Field, Modal, Notice, SkeletonRows, ToastHost, useToast } from "./components/ui.jsx";
import Admin from "./pages/Admin.jsx";
import Config from "./pages/Config.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import History from "./pages/History.jsx";
import Integration from "./pages/Integration.jsx";
import { BacktestPage } from "./pages/Backtest.jsx";
import Models, { InitialModel, ModelDetail } from "./pages/Models.jsx";
import TaskDetail from "./pages/TaskDetail.jsx";
import Tasks from "./pages/Tasks.jsx";

const MENUS = [
  { id: "dashboard", label: "大盘", icon: "dashboard" },
  { id: "tasks", label: "计算记录", icon: "tasks" },
  { id: "model", label: "模型", icon: "model" },
  { id: "config", label: "配置", icon: "config" },
  { id: "history", label: "发布记录", icon: "history" },
  { id: "integration", label: "对外服务", icon: "integration" },
  { id: "admin", label: "系统管理", icon: "admin" },
];

// #/页面/子页?参数
function useRoute() {
  const read = () => {
    const [path] = window.location.hash.replace(/^#\/?/, "").split("?");
    const [page, sub] = path.split("/");
    return { page: page || "", sub: sub || "" };
  };
  const [r, setR] = useState(read);
  useEffect(() => {
    const h = () => setR(read());
    window.addEventListener("hashchange", h);
    return () => window.removeEventListener("hashchange", h);
  }, []);
  return r;
}

function Login({ onDone }) {
  const [f, setF] = useState({ username: "", password: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    if (!f.username || !f.password) { setErr("请输入账号和密码"); return; }
    setBusy(true);
    try { onDone(await api.login(f.username.trim(), f.password)); } catch (x) { setErr(x.message); } finally { setBusy(false); }
  };
  return (
    <div className="login-wrap">
      <form className="login-card" onSubmit={submit}>
        <div><h1>智能分仓平台</h1><p className="hint" style={{ margin: "4px 0 0" }}>请使用管理员分配的账号登录</p></div>
        {err && <Notice tone="danger">{err}</Notice>}
        <Field label="账号"><input className="input" autoComplete="username" value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} autoFocus /></Field>
        <Field label="密码"><input className="input" type="password" autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field>
        <button type="submit" className="btn primary lg" disabled={busy}>{busy && <span className="spin" aria-hidden="true" />}登录</button>
        <p className="hint" style={{ margin: 0 }}>忘记密码请联系管理员重置。</p>
      </form>
    </div>
  );
}

function PasswordModal({ forced, onClose, onDone }) {
  const [f, setF] = useState({ old: "", next: "", again: "" });
  const [errs, setErrs] = useState({});
  const [busy, setBusy] = useState(false);
  const save = async () => {
    const e = {};
    if (!f.old) e.old = forced ? "请输入管理员给你的初始密码" : "请输入原密码";
    if (!(f.next.length >= 8 && /\d/.test(f.next) && /[A-Za-z]/.test(f.next))) e.next = "至少 8 位，同时包含字母和数字";
    if (f.again !== f.next) e.again = "两次输入的新密码不一致";
    setErrs(e);
    if (Object.keys(e).length) return;
    setBusy(true);
    try { await api.changePassword(f.old, f.next); onDone(); } catch (x) { setErrs({ form: x.message }); } finally { setBusy(false); }
  };
  return (
    <Modal title={forced ? "请先修改初始密码" : "修改密码"} onClose={forced ? () => {} : onClose} footer={<>
      {!forced && <Button onClick={onClose}>取消</Button>}
      <Button kind="primary" loading={busy} onClick={save}>保存新密码</Button></>}>
      <div className="form">
        {forced && <Notice tone="info">为了账号安全，首次登录或密码被重置后需要设置自己的密码。</Notice>}
        {errs.form && <Notice tone="danger">{errs.form}</Notice>}
        <Field label={forced ? "初始密码" : "原密码"} required error={errs.old}><input className="input" type="password" autoComplete="current-password" value={f.old} onChange={(e) => setF({ ...f, old: e.target.value })} /></Field>
        <Field label="新密码" required error={errs.next} hint="至少 8 位，同时包含字母和数字"><input className="input" type="password" autoComplete="new-password" value={f.next} onChange={(e) => setF({ ...f, next: e.target.value })} /></Field>
        <Field label="再次输入新密码" required error={errs.again}><input className="input" type="password" autoComplete="new-password" value={f.again} onChange={(e) => setF({ ...f, again: e.target.value })} onKeyDown={(e) => e.key === "Enter" && save()} /></Field>
      </div>
    </Modal>
  );
}

function UserMenu({ me, onPassword, onLogout }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    const h = (e) => { if (!ref.current?.contains(e.target)) setOpen(false); };
    const k = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", k);
    return () => { document.removeEventListener("mousedown", h); document.removeEventListener("keydown", k); };
  }, []);
  return (
    <div className="user-menu" ref={ref}>
      <button className="user-btn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="avatar" aria-hidden="true">{me.name.slice(0, 1)}</span><span>{me.name}</span>
      </button>
      {open && <div className="dropdown" role="menu">
        <div className="who"><div className="cell-main">{me.name}</div><div className="cell-sub">{me.username} · {me.role}</div></div>
        <button role="menuitem" onClick={() => { setOpen(false); onPassword(); }}><Icon name="key" />修改密码</button>
        <button role="menuitem" onClick={onLogout}><Icon name="logout" />退出登录</button>
      </div>}
    </div>
  );
}

function Shell({ me, setMe }) {
  const toast = useToast();
  const route = useRoute();
  const [pwd, setPwd] = useState(false);
  const menus = MENUS.filter((m) => me.menus.includes(m.id));
  const page = menus.some((m) => m.id === route.page) ? route.page : menus[0]?.id;
  useEffect(() => { document.querySelector(".content")?.scrollTo(0, 0); }, [route.page, route.sub]);

  const logout = async () => { try { await api.logout(); } catch { /* 会话已失效也直接退出 */ } setMe(null); };
  let content;
  if (me.must_change) content = null;   // 先改初始密码，页面数据接口在此之前都会拒绝
  else if (!page) content = <div className="page"><Notice tone="warning" title="你的账号还没有可用菜单">请联系管理员在「系统管理 → 角色权限」里为你的角色开通菜单。</Notice></div>;
  else if (route.page && route.page !== page) content = <div className="page"><Notice tone="warning" title="没有这个页面的权限">缺少「{MENUS.find((m) => m.id === route.page)?.label || route.page}」菜单权限，请联系管理员开通。</Notice></div>;
  else if (page === "dashboard") content = <Dashboard me={me} />;
  else if (page === "tasks") content = route.sub ? <TaskDetail id={route.sub} me={me} /> : <Tasks me={me} />;
  else if (page === "model") content = route.sub === "initial" ? <InitialModel me={me} />
    : route.sub.startsWith("bt-") ? <BacktestPage id={route.sub.slice(3)} me={me} /> : route.sub ? <ModelDetail id={route.sub} me={me} /> : <Models me={me} />;
  else if (page === "config") content = <Config me={me} sub={route.sub} />;
  else if (page === "history") content = <History />;
  else if (page === "integration") content = <Integration me={me} sub={route.sub} />;
  else if (page === "admin") content = <Admin me={me} sub={route.sub} />;

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">智能分仓平台</div>
        <UserMenu me={me} onPassword={() => setPwd(true)} onLogout={logout} />
      </header>
      <div className="body">
        <nav className="sidebar" aria-label="主菜单">
          {menus.map((m) => (
            <a key={m.id} className="menu" href={`#/${m.id}`} aria-current={m.id === page ? "page" : undefined} title={m.label}>
              <Icon name={m.icon} /><span>{m.label}</span>
            </a>))}
        </nav>
        <main className="content">{content}</main>
      </div>
      {(pwd || me.must_change) && <PasswordModal forced={me.must_change} onClose={() => setPwd(false)}
        onDone={() => { setPwd(false); setMe({ ...me, must_change: false }); toast("密码已修改"); }} />}
    </div>
  );
}

function App() {
  const [me, setMe] = useState(undefined);   // undefined = 检查中，null = 未登录
  const check = useCallback(() => api.me().then(setMe).catch(() => setMe(null)), []);
  useEffect(() => { check(); }, [check]);
  useEffect(() => {
    const h = () => setMe(null);
    authEvents.addEventListener("unauthorized", h);
    return () => authEvents.removeEventListener("unauthorized", h);
  }, []);
  if (me === undefined) return <div className="login-wrap"><div className="login-card"><SkeletonRows rows={3} cols={1} /></div></div>;
  if (me === null) return <Login onDone={setMe} />;
  return <Shell me={me} setMe={setMe} />;
}

document.body.classList.add("ds-b");   // B 端令牌挂在 body 上，弹层与 Toast 也能取到
createRoot(document.getElementById("root")).render(<ToastHost><App /></ToastHost>);
