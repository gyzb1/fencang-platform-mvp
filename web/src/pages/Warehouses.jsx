// 仓库：主数据、状态时间线、被哪些配置引用。
import { useEffect, useState } from "react";

import { api, today } from "../api.js";
import { useConfig } from "../context.js";
import { BasisModal, Button, Drawer, Empty, Field, Notice, StatusTag, useToast } from "../components/ui.jsx";

const EMPTY = { name: "", model_code: "", receive_code: "", order_col: "", sccp_name: "", group: "",
  successor: "", backup: [], size_profile: "", history_codes: [], history_names: [] };

export function statusOn(snap, wh, on) {
  const rows = snap.status_changes.filter((s) => s.wh === wh && s.effective <= on).sort((a, b) => a.effective.localeCompare(b.effective));
  const initial = snap.warehouses.find((w) => w.name === wh)?.initial_status || "正常";
  return rows.length ? rows[rows.length - 1].status : initial;
}

function WarehouseForm({ initial, isNew, onClose }) {
  const { draft, run, meta } = useConfig();
  const snap = draft.snapshot;
  const [f, setF] = useState({ ...EMPTY, ...initial, successor: initial?.successor || "", size_profile: initial?.size_profile || "" });
  const [basis, setBasis] = useState("");
  const [errs, setErrs] = useState({});
  const [busy, setBusy] = useState(false);
  const others = snap.warehouses.map((w) => w.name).filter((n) => n !== f.name);
  const groups = [...new Set(snap.warehouses.map((w) => w.group).filter(Boolean))];
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  const save = async () => {
    const e = {};
    if (!f.name.trim()) e.name = "请填写仓库短名，例如“吴江”";
    if (isNew && snap.warehouses.some((w) => w.name === f.name.trim())) e.name = "已有同名仓库";
    for (const k of ["model_code", "receive_code"]) if (!/^\d+$/.test(String(f[k]))) e[k] = "请填写数字仓码";
    if (!f.order_col.trim()) e.order_col = "请填写订单汇总里的仓列名，需与海鼎模板一致";
    if (!f.sccp_name.trim()) e.sccp_name = "请填写 SCCP 明细里的入仓地名称";
    if (!basis.trim()) e.basis = "请填写依据";
    setErrs(e);
    if (Object.keys(e).length) return;
    setBusy(true);
    try {
      await run(() => api.putWarehouse(isNew ? f.name.trim() : initial.name, {
        ...f, name: f.name.trim(), model_code: Number(f.model_code), receive_code: Number(f.receive_code),
        successor: f.successor || null, size_profile: f.size_profile || null, basis,
      }), isNew ? `已新建仓库 ${f.name}，记得把它的订单列加入「订单汇总仓列」` : `已保存 ${f.name}`);
      onClose();
    } catch (err) { setErrs({ form: err.message }); } finally { setBusy(false); }
  };

  return (
    <Drawer title={isNew ? "新建仓库" : `编辑仓库：${initial.name}`} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button>
      <Button kind="primary" loading={busy} onClick={save}>{isNew ? "新建仓库" : "保存更改"}</Button>
    </>}>
      <div className="form">
        <p className="hint" style={{ margin: 0 }}>带 * 为必填。保存后进入草稿，发布后生效。{isNew && "新建的仓处于「筹备」，不参与分仓；到「状态与引用」里添加「爬坡」后才开始承接。"}</p>
        {errs.form && <Notice tone="danger" title="保存失败">{errs.form}</Notice>}
        {meta.model_warehouses.includes(initial?.name) &&
          <Notice tone="info">{initial.name} 是当前模型的仓，不能删除。不再使用时，在状态里设为「停止分货」或「关闭」并配置继任仓。</Notice>}
        <div className="form-row">
          <Field label="仓库短名" required error={errs.name} hint={!isNew ? "名称是各项配置的引用键，不能修改" : "页面和规则里都用这个名字"}>
            <input className="input" value={f.name} onChange={set("name")} disabled={!isNew} />
          </Field>
          <Field label="仓组" hint="覆盖区域按仓组配置；新组直接输入">
            <input className="input" list="wh-groups" value={f.group} onChange={set("group")} />
          </Field>
          <datalist id="wh-groups">{groups.map((g) => <option key={g} value={g} />)}</datalist>
        </div>
        <div className="form-row">
          <Field label="仓码" required error={errs.model_code} hint="销售 / 库存数据里的仓码">
            <input className="input" inputMode="numeric" value={f.model_code} onChange={set("model_code")} />
          </Field>
          <Field label="收货仓码" required error={errs.receive_code}>
            <input className="input" inputMode="numeric" value={f.receive_code} onChange={set("receive_code")} />
          </Field>
        </div>
        <Field label="订单汇总仓列" required error={errs.order_col} hint="例如“上海嘉定直营仓A31203A”">
          <input className="input" value={f.order_col} onChange={set("order_col")} />
        </Field>
        <Field label="SCCP 入仓地" required error={errs.sccp_name}>
          <input className="input" value={f.sccp_name} onChange={set("sccp_name")} />
        </Field>
        <div className="form-row">
          <Field label="继任仓" hint="本仓停止分货后，份额和引用本仓的规则都转给它">
            <select className="select" value={f.successor} onChange={set("successor")}>
              <option value="">不设置</option>{others.map((n) => <option key={n}>{n}</option>)}
            </select>
          </Field>
          <Field label="尺码参考仓" hint="新仓没有尺码历史时借用">
            <select className="select" value={f.size_profile} onChange={set("size_profile")}>
              <option value="">不设置</option>{others.map((n) => <option key={n}>{n}</option>)}
            </select>
          </Field>
        </div>
        <Field label="替补仓" hint="应急暂停本仓时份额转给谁；都不选则用同组其他仓">
          <div className="chips">{others.map((n) => {
            const on = f.backup.includes(n);
            return <button key={n} type="button" className="chip" aria-pressed={on}
              onClick={() => setF({ ...f, backup: on ? f.backup.filter((x) => x !== n) : [...f.backup, n] })}>{n}</button>;
          })}</div>
        </Field>
        <Field label="修改依据" required error={errs.basis}>
          <textarea className="textarea" value={basis} onChange={(e) => setBasis(e.target.value)} placeholder="业务通知的时间、发起人或文件编号" />
        </Field>
      </div>
    </Drawer>
  );
}

function StatusDrawer({ wh, onClose }) {
  const { draft, run, meta } = useConfig();
  const toast = useToast();
  const snap = draft.snapshot;
  const w = snap.warehouses.find((x) => x.name === wh);
  const rows = snap.status_changes.filter((s) => s.wh === wh).sort((a, b) => a.effective.localeCompare(b.effective));
  const [f, setF] = useState({ status: "爬坡", effective: today(), basis: "" });
  const [err, setErr] = useState({});
  const [busy, setBusy] = useState(false);
  const [refs, setRefs] = useState(null);
  useEffect(() => { api.references(wh).then(setRefs).catch(() => setRefs([])); }, [wh, draft]);

  const add = async () => {
    const e = {};
    if (!f.effective) e.effective = "请选择生效日（按批次交货日判断）";
    if (!f.basis.trim()) e.basis = "请填写依据";
    setErr(e);
    if (e.effective || e.basis) return;
    setBusy(true);
    try {
      await run(() => api.addStatus({ wh, ...f }), `已添加：${wh} ${f.effective} 起「${f.status}」`);
      setF({ ...f, basis: "" });
    } catch (x) { setErr({ form: x.message }); } finally { setBusy(false); }
  };
  const del = async (s) => {
    if (!window.confirm(`删除 ${wh} ${s.effective} 起「${s.status}」这条状态记录？`)) return;
    try { await run(() => api.deleteStatus(s.id), "已删除状态记录"); } catch (x) { toast(x.message, "error"); }
  };

  return (
    <Drawer title={`${wh}：状态与引用`} onClose={onClose}>
      <div className="stack" style={{ gap: 24 }}>
        <section className="stack">
          <h3 style={{ margin: 0, fontSize: 16 }}>状态时间线</h3>
          <p className="hint" style={{ margin: 0 }}>第一条记录生效之前按初始状态「{w.initial_status || "正常"}」处理。只有爬坡、正常、迁出中三种状态参与分仓。</p>
          {rows.length === 0 ? <Empty title="还没有状态记录" desc={(w.initial_status || "正常") === "筹备" ? "新建的仓处于筹备中、不参与分仓。添加「爬坡」并选择开始承接的日期。" : "目前一直按「正常」参与分仓。"} /> : (
            <ul className="timeline">{rows.map((s) => (
              <li key={s.id}>
                <span className="date">{s.effective}</span>
                <div><StatusTag status={s.status} /><div className="cell-sub">{s.basis}</div></div>
                <Button kind="link" className="btn link danger-text" onClick={() => del(s)}>删除</Button>
              </li>))}</ul>)}
        </section>

        <section className="form card card-body">
          <h3 style={{ margin: 0, fontSize: 16 }}>新增状态</h3>
          {err.form && <Notice tone="danger" title="添加失败">{err.form}</Notice>}
          {["停止分货", "关闭"].includes(f.status) && !w.successor && <Notice tone="warning" title={`${wh} 还没有继任仓`}>
            停止分货后份额会按比例分给其余仓，引用它的规则会失效。建议先在仓库信息里设置继任仓。</Notice>}
          <div className="form-row">
            <Field label="状态" required>
              <select className="select" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
                {meta.statuses.map((s) => <option key={s}>{s}</option>)}
              </select>
            </Field>
            <Field label="生效日（交货日）" required error={err.effective}>
              <input type="date" className="input" value={f.effective} onChange={(e) => setF({ ...f, effective: e.target.value })} />
            </Field>
          </div>
          <Field label="依据" required error={err.basis}>
            <textarea className="textarea" value={f.basis} onChange={(e) => setF({ ...f, basis: e.target.value })} />
          </Field>
          <div><Button kind="primary" loading={busy} onClick={add}>添加状态</Button></div>
        </section>

        <section className="stack">
          <h3 style={{ margin: 0, fontSize: 16 }}>引用 {wh} 的配置</h3>
          <p className="hint" style={{ margin: 0 }}>{wh} 停止分货后，标为「跟随继任仓」的引用自动改为 {w.successor || "继任仓（未设置）"}；不想跟随，请到对应规则里直接修改并写明依据。</p>
          {!refs ? <div className="skeleton" /> : refs.length === 0 ? <Empty title="没有配置引用该仓" /> : (
            <table className="table compact">
              <thead><tr><th>类别</th><th>配置</th><th>字段</th><th>停止分货后</th></tr></thead>
              <tbody>{refs.map((r, i) => (
                <tr key={i}><td>{r.kind}</td><td className="cell-main">{r.item}</td><td>{r.field}</td>
                  <td>{r.follow ? <span className="tag primary plain">跟随继任仓</span> : <span className="tag plain">不变</span>}</td></tr>))}</tbody>
            </table>)}
        </section>
      </div>
    </Drawer>
  );
}

export default function Warehouses() {
  const { draft, run, meta } = useConfig();
  const toast = useToast();
  const snap = draft.snapshot;
  const [editing, setEditing] = useState(null);
  const [statusOf, setStatusOf] = useState(null);
  const [deleting, setDeleting] = useState(null);
  const now = today();
  const missingCols = snap.warehouses.filter((w) => !snap.order_wh_columns.includes(w.order_col));

  return (
    <div className="stack-lg">
      <div className="tab-head">
        <div>
          <p>仓库主数据、生命周期状态与继任关系。迁仓：先建承接仓，设置原仓的继任仓，再在「覆盖区域」里按区域转移。</p>
        </div>
        <div className="actions"><Button kind="primary" onClick={() => setEditing({ isNew: true, initial: EMPTY })}>新建仓库</Button></div>
      </div>
      {missingCols.length > 0 && <Notice tone="warning" title="以下仓库的订单列不在「订单汇总仓列」里"
        items={missingCols.map((w) => `${w.name}：${w.order_col}`)}>
        <span>到「分仓规则 → 订单汇总仓列」添加，否则参与分仓时无法导出。</span></Notice>}
      <section className="card">
        <div className="table-wrap">
          <table className="table">
            <thead><tr>
              <th>仓库</th><th>仓组</th><th className="num">仓码</th><th className="num">收货仓码</th>
              <th>继任仓</th><th>替补仓</th><th>尺码参考仓</th><th>订单汇总仓列</th><th className="ops">操作</th>
            </tr></thead>
            <tbody>{snap.warehouses.map((w) => {
              const st = statusOn(snap, w.name, now);
              const paused = snap.paused.some((p) => p.wh === w.name);
              const future = snap.status_changes.filter((s) => s.wh === w.name && s.effective > now).length;
              return (
                <tr key={w.name}>
                  <td>
                    <div className="row"><span className="cell-main">{w.name}</span><StatusTag status={st} paused={paused} />
                      {!meta.model_warehouses.includes(w.name) && <span className="tag plain">模型外</span>}</div>
                    {future > 0 && <div className="cell-sub">另有 {future} 条待生效的状态</div>}
                  </td>
                  <td>{w.group || "—"}</td>
                  <td className="num">{w.model_code}</td><td className="num">{w.receive_code}</td>
                  <td>{w.successor || "—"}</td><td>{w.backup?.length ? w.backup.join("、") : "同组"}</td>
                  <td>{w.size_profile || "—"}</td>
                  <td className="cell-sub">{w.order_col}</td>
                  <td className="ops">
                    <Button kind="link" onClick={() => setStatusOf(w.name)}>状态与引用</Button>
                    <Button kind="link" onClick={() => setEditing({ isNew: false, initial: w })}>编辑</Button>
                    {!meta.model_warehouses.includes(w.name) &&
                      <Button kind="link" className="btn link danger-text" onClick={() => setDeleting(w.name)}>删除</Button>}
                  </td>
                </tr>);
            })}</tbody>
          </table>
        </div>
      </section>
      {editing && <WarehouseForm {...editing} onClose={() => setEditing(null)} />}
      {statusOf && <StatusDrawer wh={statusOf} onClose={() => setStatusOf(null)} />}
      {deleting && <BasisModal title={`删除仓库 ${deleting}`} danger confirmText={`删除 ${deleting}`}
        desc="只能删除没有被任何配置引用、也没有状态记录的仓库。已经用过的仓请改为「关闭」。"
        onClose={() => setDeleting(null)}
        onConfirm={(basis) => run(() => api.deleteWarehouse(deleting, basis), `已删除 ${deleting}`).catch((e) => { toast(e.message, "error"); throw e; })} />}
    </div>
  );
}
