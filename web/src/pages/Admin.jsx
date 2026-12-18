// 系统管理（仅管理员）：账号、角色与菜单 / 操作权限。
import { useEffect, useState } from "react";

import { api, dt } from "../api.js";
import { Button, Drawer, Empty, Field, LoadError, Modal, Notice, Select, SkeletonRows, useToast } from "../components/ui.jsx";

function UserDrawer({ user, roles, onClose, onDone }) {
  const isNew = !user;
  const [f, setF] = useState(user ? { ...user, password: "" } : { username: "", display_name: "", role: roles.find((r) => !r.builtin)?.name || roles[0].name, active: true, password: "" });
  const [errs, setErrs] = useState({});
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const save = async () => {
    const e = {};
    if (!/^[A-Za-z0-9_.-]{2,32}$/.test(f.username)) e.username = "2~32 位字母、数字或 _ . -";
    if (!f.display_name.trim()) e.display_name = "请填写姓名，用于操作记录";
    if ((isNew || f.password) && !(f.password.length >= 8 && /\d/.test(f.password) && /[A-Za-z]/.test(f.password)))
      e.password = "至少 8 位，同时包含字母和数字";
    setErrs(e);
    if (Object.keys(e).length) return;
    setBusy(true);
    try {
      const body = { username: f.username, display_name: f.display_name.trim(), role: f.role, active: f.active, password: f.password };
      if (isNew) await api.createUser(body); else await api.updateUser(user.id, body);
      onDone(isNew ? `已新建账号 ${f.username}，请把初始密码告知本人，首次登录须修改` : `已保存 ${f.username}`);
    } catch (x) { setErrs({ form: x.message }); } finally { setBusy(false); }
  };
  return (
    <Drawer title={isNew ? "新建账号" : `编辑账号：${user.username}`} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button><Button kind="primary" loading={busy} onClick={save}>{isNew ? "新建账号" : "保存更改"}</Button></>}>
      <div className="form">
        {errs.form && <Notice tone="danger" title="保存失败">{errs.form}</Notice>}
        <div className="form-row">
          <Field label="账号" required error={errs.username} hint={isNew ? "登录用，创建后不能修改" : undefined}>
            <input className="input" value={f.username} onChange={set("username")} disabled={!isNew} autoComplete="off" />
          </Field>
          <Field label="姓名" required error={errs.display_name}><input className="input" value={f.display_name} onChange={set("display_name")} /></Field>
        </div>
        <Field label="角色" required hint="角色决定能看哪些菜单、能做哪些操作，在「角色权限」里配置">
          <Select value={f.role} onChange={(v) => setF({ ...f, role: v })} ariaLabel="角色" options={roles.map((r) => ({ value: r.name, label: r.name }))} />
        </Field>
        <Field label={isNew ? "初始密码" : "重置密码"} required={isNew} error={errs.password}
          hint={isNew ? "本人首次登录后必须修改" : "留空表示不修改；重置后本人下次登录须修改"}>
          <input className="input" type="password" value={f.password} onChange={set("password")} autoComplete="new-password" />
        </Field>
        <label className="check"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} />启用（停用后立即退出登录、无法再登录）</label>
      </div>
    </Drawer>
  );
}

function RoleModal({ role, meta, onClose, onDone }) {
  const isNew = !role;
  const [f, setF] = useState(role ? { ...role } : { name: "", menus: ["tasks"], perms: [], note: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const toggle = (k, v) => setF({ ...f, [k]: f[k].includes(v) ? f[k].filter((x) => x !== v) : [...f[k], v] });
  const save = async () => {
    if (!f.name.trim()) { setErr("请填写角色名称"); return; }
    setBusy(true);
    try {
      await api.putRole(f.name.trim(), { name: f.name.trim(), menus: f.menus, perms: f.perms, note: f.note });
      onDone(`已保存角色「${f.name}」，相关账号刷新页面后生效`);
    } catch (x) { setErr(x.message); } finally { setBusy(false); }
  };
  return (
    <Modal title={isNew ? "新建角色" : `编辑角色：${role.name}`} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button><Button kind="primary" loading={busy} onClick={save}>保存更改</Button></>}>
      <div className="form">
        {err && <Notice tone="danger" title="保存失败">{err}</Notice>}
        <Field label="角色名称" required><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} disabled={!isNew} /></Field>
        <Field label="可见菜单">
          <div className="stack">{Object.entries(meta.menus).map(([k, l]) => (
            <label key={k} className="check"><input type="checkbox" checked={f.menus.includes(k)} onChange={() => toggle("menus", k)} />{l}
              {k === "admin" && <span className="hint">（账号与权限管理，谨慎授予）</span>}</label>))}</div>
        </Field>
        <Field label="可做操作" hint="操作还需要对应菜单可见才生效">
          <div className="stack">{Object.entries(meta.perms).map(([k, l]) => (
            <label key={k} className="check"><input type="checkbox" checked={f.perms.includes(k)} onChange={() => toggle("perms", k)} />{l}</label>))}</div>
        </Field>
        <Field label="说明"><input className="input" value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
      </div>
    </Modal>
  );
}

export default function Admin({ me, sub }) {
  const toast = useToast();
  const tab = sub === "roles" ? "roles" : "users";
  const [users, setUsers] = useState(null);
  const [roles, setRoles] = useState(null);
  const [meta, setMeta] = useState(null);
  const [error, setError] = useState("");
  const [editUser, setEditUser] = useState(null);
  const [editRole, setEditRole] = useState(null);
  const load = async () => {
    setError("");
    try {
      const [u, r, m] = await Promise.all([api.users(), api.roles(), api.adminMeta()]);
      // 前端已下线的菜单（如大盘）不展示；等后端清理后再移除这里的过滤
      if (m?.menus) m.menus = Object.fromEntries(Object.entries(m.menus).filter(([k]) => k !== "dashboard"));
      // MCP 已下线，权限文案去掉 MCP；等后端 label 改了再移除
      if (m?.perms?.integration_manage) m.perms.integration_manage = "管理对外接口";
      setUsers(u); setRoles(r); setMeta(m);
    } catch (e) { setError(e.message); }
  };
  useEffect(() => { load(); }, []);
  const done = (text) => { setEditUser(null); setEditRole(null); toast(text); load(); };
  const delRole = async (r) => {
    if (!window.confirm(`删除角色「${r.name}」？`)) return;
    try { await api.deleteRole(r.name); done(`已删除角色「${r.name}」`); } catch (e) { toast(e.message, "error"); }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div><h1>系统管理</h1><p>管理平台账号，以及每个角色能看哪些菜单、能做哪些操作。</p></div>
        <div className="actions">{tab === "users"
          ? <Button kind="primary" disabled={!roles} onClick={() => setEditUser({ user: null })}>新建账号</Button>
          : <Button kind="primary" disabled={!meta} onClick={() => setEditRole({ role: null })}>新建角色</Button>}</div>
      </div>
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "users"} onClick={() => { window.location.hash = "#/admin/users"; }}>账号</button>
        <button role="tab" aria-selected={tab === "roles"} onClick={() => { window.location.hash = "#/admin/roles"; }}>角色权限</button>
      </div>
      <section className="card">
        {error ? <LoadError error={error} onRetry={load} /> : !users || !meta ? <SkeletonRows /> : tab === "users" ? (
          users.length === 0 ? <Empty title="还没有账号" /> :
          <div className="table-wrap"><table className="table">
            <thead><tr><th>账号</th><th>姓名</th><th>角色</th><th>状态</th><th className="num">最近登录</th><th className="num">创建时间</th><th className="ops">操作</th></tr></thead>
            <tbody>{users.map((u) => (
              <tr key={u.id}>
                <td className="cell-main">{u.username}{u.id === me.id && <span className="hint">（我）</span>}</td>
                <td>{u.display_name}</td><td>{u.role}</td>
                <td>{!u.active ? <span className="tag">已停用</span> : u.must_change ? <span className="tag warning">待改初始密码</span> : <span className="tag success">正常</span>}</td>
                <td className="num">{dt(u.last_login)}</td><td className="num">{dt(u.created_at)}</td>
                <td className="ops"><Button kind="link" onClick={() => setEditUser({ user: u })}>编辑</Button></td>
              </tr>))}</tbody>
          </table></div>
        ) : (
          <div className="table-wrap"><table className="table matrix">
            <thead><tr><th>角色</th><th className="num">账号数</th>
              {Object.values(meta.menus).map((l) => <th key={l}>{l}</th>)}
              {Object.values(meta.perms).map((l) => <th key={l} style={{ maxWidth: 96 }}>{l}</th>)}
              <th className="ops">操作</th></tr></thead>
            <tbody>{roles.map((r) => (
              <tr key={r.name}>
                <td><div className="cell-main">{r.name}</div><div className="cell-sub">{r.note}</div></td>
                <td className="num">{r.users}</td>
                {Object.keys(meta.menus).map((k) => <td key={k}>{r.menus.includes(k) ? <span className="check-mark" aria-label="有">✓</span> : <span className="muted" aria-label="无">—</span>}</td>)}
                {Object.keys(meta.perms).map((k) => <td key={k}>{r.perms.includes(k) ? <span className="check-mark" aria-label="有">✓</span> : <span className="muted" aria-label="无">—</span>}</td>)}
                <td className="ops">{r.builtin ? <span className="hint">内置，不可改</span> : <>
                  <Button kind="link" onClick={() => setEditRole({ role: r })}>编辑</Button>
                  <Button kind="link" className="btn link danger-text" disabled={r.users > 0} title={r.users > 0 ? "还有账号使用该角色" : undefined} onClick={() => delRole(r)}>删除</Button></>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </section>
      {editUser && <UserDrawer user={editUser.user} roles={roles} onClose={() => setEditUser(null)} onDone={done} />}
      {editRole && <RoleModal role={editRole.role} meta={meta} onClose={() => setEditRole(null)} onDone={done} />}
    </div>
  );
}
