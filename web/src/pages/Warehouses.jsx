// 仓库：仓库主数据、状态时间线 + 订单列清单。分仓的地基，一页讲完。
import { useEffect, useState } from "react";

import { api, today } from "../api.js";
import { useConfig } from "../context.js";
import { Button, Drawer, Field, Modal, Notice, Select, StatusTag, useToast } from "../components/ui.jsx";

const EMPTY = { name: "", model_code: "", receive_code: "", order_col: "", sccp_name: "", group: "",
  successor: "", backup: [], size_profile: "", history_codes: [], history_names: [] };

export function statusOn(snap, wh, on) {
  const rows = snap.status_changes.filter((s) => s.wh === wh && s.effective <= on).sort((a, b) => a.effective.localeCompare(b.effective));
  const initial = snap.warehouses.find((w) => w.name === wh)?.initial_status || "正常";
  return rows.length ? rows[rows.length - 1].status : initial;
}

export function WarehouseForm({ initial, isNew, onClose }) {
  const { draft, run, meta } = useConfig();
  const snap = draft.snapshot;
  const [f, setF] = useState({ ...EMPTY, ...initial, successor: initial?.successor || "", size_profile: initial?.size_profile || "" });
  const [basis, setBasis] = useState("");
  const [errs, setErrs] = useState({});
  const [busy, setBusy] = useState(false);
  const [addCol, setAddCol] = useState(true);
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
        add_to_columns: addCol,
      }), isNew ? (addCol ? `已新建仓库 ${f.name}，订单列已加入「订单列清单」` : `已新建仓库 ${f.name}，记得把它的订单列加入下方「订单列清单」`) : `已保存 ${f.name}`);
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
          <Field label="仓组" hint="发货地区按仓组配置；新组直接输入">
            <input className="input" list="wh-groups" value={f.group} onChange={set("group")} />
          </Field>
          <datalist id="wh-groups">{groups.map((g) => <option key={g} value={g} />)}</datalist>
        </div>
        <div className="form-row">
          <Field label="仓码" required error={errs.model_code} hint="销售 / 库存数据里的仓码">
            <input className="input" inputMode="numeric" value={f.model_code} onChange={set("model_code")} />
          </Field>
          <Field label="收货仓码" required error={errs.receive_code} hint="收货单上的仓码，和海鼎收货单对账用">
            <input className="input" inputMode="numeric" value={f.receive_code} onChange={set("receive_code")} />
          </Field>
        </div>
        <Field label="订单列" required error={errs.order_col} hint="导出订单表时本仓记到哪一列，例如“上海嘉定直营仓A31203A”">
          <input className="input" value={f.order_col} onChange={set("order_col")} />
          {isNew && <label className="check" style={{ marginTop: 8 }}>
            <input type="checkbox" checked={addCol} onChange={(e) => setAddCol(e.target.checked)} />
            同时加入「订单列清单」
          </label>}
        </Field>
        <Field label="SCCP 入仓地" required error={errs.sccp_name} hint="海鼎 SCCP 明细里的入仓地名称，需与模板一致">
          <input className="input" value={f.sccp_name} onChange={set("sccp_name")} />
        </Field>
        <div className="form-row">
          <Field label="继任仓" hint="本仓停止分货后，份额和引用本仓的规则都转给它">
            <Select value={f.successor} onChange={(v) => setF({ ...f, successor: v })} ariaLabel="继任仓" options={[{ value: "", label: "不设置" }, ...others.map((n) => ({ value: n, label: n }))]} />
          </Field>
          <Field label="尺码参考仓" hint="新仓没有尺码历史时借用">
            <Select value={f.size_profile} onChange={(v) => setF({ ...f, size_profile: v })} ariaLabel="尺码参考仓" options={[{ value: "", label: "不设置" }, ...others.map((n) => ({ value: n, label: n }))]} />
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

export function StatusDrawer({ wh, onClose }) {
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
      <div className="stack" style={{ gap: 16 }}>
        <section className="card flat">
          <header style={{ minHeight: 44 }}><h3 style={{ margin: 0, fontSize: 15 }}>状态时间线</h3></header>
          <div className="card-body">
            <p className="hint" style={{ margin: "0 0 12px" }}>第一条记录生效之前按初始状态「{w.initial_status || "正常"}」处理。只有爬坡、正常、迁出中三种状态参与分仓。</p>
            {rows.length === 0
              ? <p className="hint" style={{ margin: 0 }}>{(w.initial_status || "正常") === "筹备" ? "还没有状态记录——新建的仓处于筹备中、不参与分仓。添加「爬坡」并选开始承接的日期。" : "还没有状态记录，目前一直按「正常」参与分仓。"}</p>
              : <ul className="timeline">{rows.map((s) => (
                  <li key={s.id}>
                    <span className="date">{s.effective}</span>
                    <div><StatusTag status={s.status} /><div className="cell-sub">{s.basis}</div></div>
                    <Button kind="link" className="btn link danger-text" onClick={() => del(s)}>删除</Button>
                  </li>))}</ul>}
          </div>
        </section>

        <section className="card flat">
          <header style={{ minHeight: 44 }}><h3 style={{ margin: 0, fontSize: 15 }}>新增状态</h3></header>
          <div className="card-body form">
            {err.form && <Notice tone="danger" title="添加失败">{err.form}</Notice>}
            {["停止分货", "关闭"].includes(f.status) && !w.successor && <Notice tone="warning" title={`${wh} 还没有继任仓`}>
              停止分货后份额会按比例分给其余仓，引用它的规则会失效。建议先在仓库信息里设置继任仓。</Notice>}
            <div className="form-row">
              <Field label="状态" required>
                <Select width="100%" value={f.status} onChange={(v) => setF({ ...f, status: v })} ariaLabel="状态" options={meta.statuses.map((s) => ({ value: s, label: s }))} />
              </Field>
            <Field label="生效日" required error={err.effective}>
              <span className="tt" data-tip="交货日在此日期之后（含当天）的批次才按新状态分仓；要影响某批数据，生效日须早于它的交货日">
                <input type="date" className="input" value={f.effective} onChange={(e) => setF({ ...f, effective: e.target.value })}
                  onClick={(e) => { try { e.currentTarget.showPicker?.(); } catch {} }} />
              </span>
            </Field>
            </div>
            <Field label="依据" required error={err.basis}>
              <textarea className="textarea" style={{ minHeight: 56 }} value={f.basis} onChange={(e) => setF({ ...f, basis: e.target.value })} />
            </Field>
            <div className="row" style={{ justifyContent: "flex-end" }}><Button kind="primary" loading={busy} onClick={add}>添加状态</Button></div>
          </div>
        </section>

        <section className="card flat">
          <header style={{ minHeight: 44 }}><h3 style={{ margin: 0, fontSize: 15 }}>引用 {wh} 的配置</h3></header>
          <div className="card-body">
            <p className="hint" style={{ margin: "0 0 12px" }}>{wh} 停止分货后，标为「跟随继任仓」的引用自动改为 {w.successor || "继任仓（未设置）"}；不想跟随，请到对应规则里直接修改并写明依据。</p>
            {!refs ? <div className="skeleton" />
              : refs.length === 0 ? <p className="hint" style={{ margin: 0 }}>没有配置引用该仓。</p>
                : <table className="table compact">
                    <thead><tr><th style={{ width: "22%" }}>类别</th><th>配置</th><th style={{ width: "18%" }}>字段</th><th style={{ width: "22%" }} className="nowrap">停止分货后</th></tr></thead>
                    <tbody>{refs.map((r, i) => (
                      <tr key={i}><td>{r.kind}</td><td className="cell-main">{r.item}</td><td>{r.field}</td>
                        <td className="nowrap">{r.follow ? <span className="tag primary plain">跟随继任仓</span> : <span className="tag plain">不变</span>}</td></tr>))}</tbody>
                  </table>}
          </div>
        </section>
      </div>
    </Drawer>
  );
}

export function DeleteWarehouseModal({ name, onClose }) {
  const { draft, run } = useConfig();
  const toast = useToast();
  const [refs, setRefs] = useState(null);
  const [basis, setBasis] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.references(name).then(setRefs).catch(() => setRefs([])); }, [name, draft]);
  const fieldRefs = (refs || []).filter((r) => r.kind === "仓库");
  const release = async () => {
    setBusy(true);
    try { await run(() => api.releaseWarehouseRefs(name), "已解除字段引用"); setRefs([]); }
    catch (e) { toast(e.message, "error"); } finally { setBusy(false); }
  };
  const del = async () => {
    if (!basis.trim()) { setErr("请填写依据"); return; }
    setBusy(true);
    try { await run(() => api.deleteWarehouse(name, basis), `已删除 ${name}`); onClose(); }
    catch (e) { setErr(e.message); setBusy(false); }
  };
  const items = (refs || []).map((r) => `${r.kind}「${r.item}」的${r.field}`);
  return (
    <Modal title={`删除仓库 ${name}`} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button>
      <Button kind="danger" loading={busy} disabled={(refs || []).length > 0} onClick={del}>删除 {name}</Button>
    </>}>
      <div className="stack">
        {refs === null ? <div className="skeleton" /> : refs.length === 0 ? (
          <p style={{ margin: 0 }}>该仓没有被任何配置引用，删除后不可恢复。已经用过的仓建议改为「关闭」。</p>
        ) : (
          <Notice tone="warning" title={`${name} 还被 ${refs.length} 处引用，不能直接删除`} items={items}>
            {fieldRefs.length > 0 && <div style={{ marginTop: 8 }}>
              <Button kind="link" loading={busy} onClick={release}>一键解除 {fieldRefs.length} 处字段引用（继任 / 尺码参考 / 替补）</Button>
            </div>}
            {refs.length - fieldRefs.length > 0 && <p className="hint" style={{ margin: 0, marginTop: 8 }}>其余引用请到对应规则里修改后再删。</p>}
          </Notice>
        )}
        <Field label="依据" required error={err}>
          <textarea className="textarea" value={basis} onChange={(e) => setBasis(e.target.value)} placeholder="业务通知的时间、发起人或文件编号" />
        </Field>
      </div>
    </Modal>
  );
}

export function OrderColumnsCard() {
  const { draft, run } = useConfig();
  const snap = draft.snapshot;
  const [cols, setCols] = useState(snap.order_wh_columns);
  const [add, setAdd] = useState("");
  const [basis, setBasis] = useState("");
  const [errs, setErrs] = useState({});
  const [busy, setBusy] = useState(false);
  const [removed, setRemoved] = useState(null);
  const dirty = JSON.stringify(cols) !== JSON.stringify(snap.order_wh_columns);
  const owner = (c) => snap.warehouses.find((w) => w.order_col === c)?.name || snap.supplier_rules.find((r) => r.order_col === c)?.label;
  const missing = snap.warehouses.filter((w) => !snap.order_wh_columns.includes(w.order_col));
  const move = (i, d) => { const a = [...cols]; [a[i], a[i + d]] = [a[i + d], a[i]]; setCols(a); };
  const save = async () => {
    const e = {};
    if (!cols.length) e.cols = "至少保留一列";
    if (!basis.trim()) e.basis = "请填写依据";
    setErrs(e);
    if (Object.keys(e).length) return;
    setBusy(true);
    try {
      await run(() => api.putOrderColumns({ columns: cols, basis }), "已保存订单列清单");
      setBasis("");
    } catch (x) { setErrs({ form: x.message }); } finally { setBusy(false); }
  };
  return (
    <div className="form">
      {missing.length > 0 && <Notice tone="warning" title="以下仓库的订单列不在清单里"
          items={missing.map((w) => `${w.name}：${w.order_col}`)} />}
        {errs.form && <Notice tone="danger" title="保存失败">{errs.form}</Notice>}
        <ul className="order-list">{cols.map((c, i) => (
          <li key={c}>
            <span className="grow">{c}</span>
            <span className="hint">{owner(c) || "未被使用（导出时留空）"}</span>
            <Button kind="link" disabled={i === 0} onClick={() => move(i, -1)}>上移</Button>
            <Button kind="link" disabled={i === cols.length - 1} onClick={() => move(i, 1)}>下移</Button>
            <Button kind="link" className="btn link danger-text" onClick={() => { setCols(cols.filter((x) => x !== c)); setRemoved(c); }}>移除</Button>
          </li>))}</ul>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <input className="input" value={add} onChange={(e) => setAdd(e.target.value)} placeholder="新列名，例如新仓的订单列" aria-label="新列名" />
          <Button disabled={!add.trim() || cols.includes(add.trim())} onClick={() => { setCols([...cols, add.trim()]); setAdd(""); }}>添加列</Button>
        </div>
        {dirty && <><Notice tone="warning">订单汇总的列是与海鼎约定的模板，改动前请确认海鼎已同步。</Notice>
          <Field label="依据" required error={errs.basis}>
            <textarea className="textarea" value={basis} onChange={(e) => setBasis(e.target.value)} placeholder="业务通知的时间、发起人或文件编号" />
          </Field></>}
      <div className="row" style={{ justifyContent: "flex-end" }}><Button kind="primary" disabled={!dirty} loading={busy} onClick={save}>保存更改</Button></div>
      {removed && (
        <Modal title="已移除" onClose={() => setRemoved(null)} footer={<Button kind="primary" onClick={() => setRemoved(null)}>知道了</Button>}>
          <p style={{ margin: 0 }}>已从清单移除「{removed}」。点下方「保存更改」后才真正生效，没保存前刷新可还原。</p>
        </Modal>
      )}
    </div>
  );
}

// 调整分仓：仓库状态列表（谁爬坡、谁关闭）+ 新建仓库入口 + 设继任仓入口
export function WarehouseStatusCard() {
  const { draft, meta } = useConfig();
  const snap = draft.snapshot;
  const [editing, setEditing] = useState(null);
  const [statusOf, setStatusOf] = useState(null);
  const [deleting, setDeleting] = useState(null);
  const now = today();

  return (
    <>
      <section className="card">
        <header>
          <h2>仓库状态<span className="hint">　谁在发货、谁爬坡、谁关闭</span></h2>
          <div className="actions"><Button kind="primary" onClick={() => setEditing({ isNew: true, initial: EMPTY })}>新建仓库</Button></div>
        </header>
        <div className="table-wrap">
          <table className="table">
            <thead><tr>
              <th>仓库</th><th>仓组</th><th className="num">仓码</th><th className="num">收货仓码</th><th>继任仓</th><th>替补仓</th><th>尺码参考仓</th><th>订单列</th><th className="ops">操作</th>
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
                    {future > 0 && <div className="cell-sub">另有 {future} 条待生效</div>}
                  </td>
                  <td>{w.group || "—"}</td>
                  <td className="num">{w.model_code}</td>
                  <td className="num">{w.receive_code}</td>
                  <td>{w.successor || <span className="hint">未设置</span>}</td>
                  <td>{w.backup?.length ? w.backup.join("、") : "同组"}</td>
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
      {deleting && <DeleteWarehouseModal name={deleting} onClose={() => setDeleting(null)} />}
    </>
  );
}
