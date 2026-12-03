// 分仓规则：品类临时规则、起分量兜底、兜底固定比例、供应商直发、订单汇总仓列、生产周期。
import { useState } from "react";

import { api } from "../api.js";
import { useConfig } from "../context.js";
import { Button, Empty, Field, Modal, Notice, useToast } from "../components/ui.jsx";

const BIG = ["鞋", "服装", "配件", "器材", "推广品"];

function useForm(initial) {
  const [f, setF] = useState(initial);
  const [basis, setBasis] = useState("");
  const [errs, setErrs] = useState({});
  const [busy, setBusy] = useState(false);
  return { f, setF, basis, setBasis, errs, setErrs, busy, setBusy, set: (k) => (e) => setF({ ...f, [k]: e.target.value }) };
}

function BasisField({ form }) {
  return (
    <Field label="依据" required error={form.errs.basis}>
      <textarea className="textarea" value={form.basis} onChange={(e) => form.setBasis(e.target.value)} placeholder="业务通知的时间、发起人或文件编号" />
    </Field>
  );
}

async function submit(form, check, action) {
  const e = check(form.f);
  if (!form.basis.trim()) e.basis = "请填写依据";
  form.setErrs(e);
  if (Object.keys(e).length) return false;
  form.setBusy(true);
  try { await action(); return true; } catch (x) { form.setErrs({ form: x.message }); return false; } finally { form.setBusy(false); }
}

function MergeRuleModal({ rule, onClose }) {
  const { draft, run } = useConfig();
  const whs = draft.snapshot.warehouses.map((w) => w.name);
  const form = useForm(rule || { key: "", label: "", from_wh: "", to_wh: "", dalei: [], exclude_kids: true, enabled: true });
  const { f, setF } = form;
  const save = async () => {
    const key = rule?.key || `m${Date.now().toString(36)}`;
    const ok = await submit(form, (x) => {
      const e = {};
      if (!x.label.trim()) e.label = "请填写名称";
      if (!x.from_wh) e.from_wh = "请选择原仓";
      if (!x.to_wh) e.to_wh = "请选择承接仓";
      if (x.from_wh && x.from_wh === x.to_wh) e.to_wh = "承接仓不能与原仓相同";
      return e;
    }, () => run(() => api.putMergeRule(key, { ...f, key, dalei: f.dalei?.length ? f.dalei : null, basis: form.basis }), "已保存品类临时规则"));
    if (ok) onClose();
  };
  return (
    <Modal title={rule ? `编辑：${rule.label}` : "新建品类临时规则"} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button><Button kind="primary" loading={form.busy} onClick={save}>保存更改</Button></>}>
      <div className="form">
        <Notice tone="info">命中的品类不再分给原仓，原仓那份全部给承接仓，其他仓不变。原仓停止分货后，规则自动作用于它的继任仓。</Notice>
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        <Field label="名称" required error={form.errs.label}><input className="input" value={f.label} onChange={form.set("label")} placeholder="例如：成人配件/器材 奉贤并入嘉定" /></Field>
        <div className="form-row">
          <Field label="原仓" required error={form.errs.from_wh}><select className="select" value={f.from_wh} onChange={form.set("from_wh")}><option value="">请选择</option>{whs.map((n) => <option key={n}>{n}</option>)}</select></Field>
          <Field label="承接仓" required error={form.errs.to_wh}><select className="select" value={f.to_wh} onChange={form.set("to_wh")}><option value="">请选择</option>{whs.map((n) => <option key={n}>{n}</option>)}</select></Field>
        </div>
        <Field label="大类" hint="都不选表示全部大类">
          <div className="chips">{BIG.map((d) => {
            const on = (f.dalei || []).includes(d);
            return <button key={d} type="button" className="chip" aria-pressed={on} onClick={() => setF({ ...f, dalei: on ? f.dalei.filter((x) => x !== d) : [...(f.dalei || []), d] })}>{d}</button>;
          })}</div>
        </Field>
        <label className="check"><input type="checkbox" checked={f.exclude_kids} onChange={(e) => setF({ ...f, exclude_kids: e.target.checked })} />只作用于成人（童装照旧分仓）</label>
        <label className="check"><input type="checkbox" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} />启用</label>
        <BasisField form={form} />
      </div>
    </Modal>
  );
}

function SupplierModal({ rule, onClose }) {
  const { draft, run } = useConfig();
  const whs = draft.snapshot.warehouses.map((w) => w.name);
  const form = useForm(rule ? { ...rule, suppliers: rule.suppliers.join("、") } : { key: "", label: "", wh: "", suppliers: "", order_col: "", sccp_name: "", receive_code: "", note: "" });
  const { f } = form;
  const save = async () => {
    const key = rule?.key || `s${Date.now().toString(36)}`;
    const ok = await submit(form, (x) => {
      const e = {};
      if (!x.label.trim()) e.label = "请填写名称";
      if (!x.wh) e.wh = "请选择去向仓";
      if (!x.suppliers.trim()) e.suppliers = "请填写至少一个供应商名称";
      if (x.receive_code && !/^\d+$/.test(String(x.receive_code))) e.receive_code = "请填写数字仓码";
      return e;
    }, () => run(() => api.putSupplierRule(key, {
      ...f, key, suppliers: f.suppliers.split(/[、,，\n]/).map((s) => s.trim()).filter(Boolean),
      receive_code: f.receive_code ? Number(f.receive_code) : null, order_col: f.order_col || null, sccp_name: f.sccp_name || null, basis: form.basis,
    }), "已保存供应商直发规则"));
    if (ok) onClose();
  };
  return (
    <Modal title={rule ? `编辑：${rule.label}` : "新建供应商直发"} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button><Button kind="primary" loading={form.busy} onClick={save}>保存更改</Button></>}>
      <div className="form">
        <Notice tone="info">命中的批次不分仓，整批进去向仓。是否启用由每次计算时勾选决定。</Notice>
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        <Field label="名称" required error={form.errs.label}><input className="input" value={f.label} onChange={form.set("label")} /></Field>
        <Field label="供应商" required error={form.errs.suppliers} hint="多个用顿号分隔；包含匹配，写“广西李宁”可同时命中“广西李宁鞋厂”">
          <input className="input" value={f.suppliers} onChange={form.set("suppliers")} />
        </Field>
        <Field label="去向仓" required error={form.errs.wh}><select className="select" value={f.wh} onChange={form.set("wh")}><option value="">请选择</option>{whs.map((n) => <option key={n}>{n}</option>)}</select></Field>
        <div className="form-row">
          <Field label="订单汇总列（另记）" hint="不填则记到去向仓自己的列"><input className="input" value={f.order_col || ""} onChange={form.set("order_col")} /></Field>
          <Field label="SCCP 入仓地（另记）"><input className="input" value={f.sccp_name || ""} onChange={form.set("sccp_name")} /></Field>
        </div>
        <Field label="收货仓码（另记）" error={form.errs.receive_code}><input className="input" inputMode="numeric" value={f.receive_code || ""} onChange={form.set("receive_code")} /></Field>
        <BasisField form={form} />
      </div>
    </Modal>
  );
}

function QflFallbackCard() {
  const { draft, run } = useConfig();
  const snap = draft.snapshot;
  const whs = snap.warehouses.map((w) => w.name);
  const form = useForm({ ...snap.qfl_fallback, sub_min_share: snap.qfl_fallback.sub_min_share * 100 });
  const { f } = form;
  const dirty = f.main_wh !== snap.qfl_fallback.main_wh || f.sub_wh !== snap.qfl_fallback.sub_wh || Number(f.sub_min_share) / 100 !== snap.qfl_fallback.sub_min_share;
  const save = () => submit(form, (x) => {
    const e = {};
    if (x.main_wh === x.sub_wh) e.sub_wh = "副仓不能与主仓相同";
    const v = Number(x.sub_min_share);
    if (!(v >= 0 && v <= 100)) e.sub_min_share = "请填写 0~100 之间的数";
    return e;
  }, () => run(() => api.putQflFallback({ main_wh: f.main_wh, sub_wh: f.sub_wh, sub_min_share: Number(f.sub_min_share) / 100, basis: form.basis }), "已保存起分量兜底")).then((ok) => ok && form.setBasis(""));
  return (
    <section className="card">
      <header><h2>起分量兜底</h2><span className="hint">下单量不超过起分量时，只在主仓 / 副仓之间分</span></header>
      <div className="card-body form">
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        <div className="form-row">
          <Field label="主仓" hint="停止分货后自动改为其继任仓"><select className="select" value={f.main_wh} onChange={form.set("main_wh")}>{whs.map((n) => <option key={n}>{n}</option>)}</select></Field>
          <Field label="副仓" error={form.errs.sub_wh}><select className="select" value={f.sub_wh} onChange={form.set("sub_wh")}>{whs.map((n) => <option key={n}>{n}</option>)}</select></Field>
        </div>
        <Field label="副仓最低份额（%）" error={form.errs.sub_min_share} hint="副仓至少拿这么多（不低于模型给它的量），其余进主仓">
          <input className="input" style={{ width: 160 }} inputMode="decimal" value={f.sub_min_share} onChange={form.set("sub_min_share")} />
        </Field>
        {dirty && <BasisField form={form} />}
        <div><Button kind="primary" disabled={!dirty} loading={form.busy} onClick={save}>保存更改</Button></div>
      </div>
    </section>
  );
}

function FallbackFixedCard() {
  const { draft, run } = useConfig();
  const snap = draft.snapshot;
  const saved = (snap.ratio_fallback || {}).fixed || {};
  const init = Object.fromEntries(snap.warehouses.map((w) => [w.name, saved[w.name] ? String(+(saved[w.name] * 100).toFixed(2)) : ""]));
  const form = useForm(init);
  const { f } = form;
  const vals = Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v.trim() === "" ? 0 : Number(v)]));
  const total = Object.values(vals).reduce((a, b) => a + (Number.isFinite(b) ? b : 0), 0);
  const dirty = Object.keys(f).some((k) => f[k] !== init[k]);
  const save = () => submit(form, () => {
    const e = {};
    for (const [k, v] of Object.entries(vals)) if (!(v >= 0)) e[k] = "请填写 0 或正数";
    if (!Object.keys(e).length && total > 0 && Math.abs(total - 100) > 0.01) e.total = `合计 ${+total.toFixed(2)}%，应为 100%（或全部留空）`;
    return e;
  }, () => run(() => api.putRatioFallback({ fixed: Object.fromEntries(Object.entries(vals).filter(([, v]) => v > 0).map(([k, v]) => [k, v / 100])), basis: form.basis }),
    "已保存兜底固定比例")).then((ok) => ok && form.setBasis(""));
  return (
    <section className="card">
      <header><h2>兜底固定比例</h2><span className="hint">模型兜底的最后一级：SKU 和品类都没有近 12 个月销售时使用；全部留空 = 模型仓均分</span></header>
      <div className="card-body form">
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        <div className="share-row">{snap.warehouses.map((w) => (
          <Field key={w.name} label={`${w.name}（%）`} error={form.errs[w.name]}>
            <input className="input" inputMode="decimal" value={f[w.name]} onChange={form.set(w.name)} />
          </Field>))}</div>
        <p className={form.errs.total ? "field-error" : "hint"} role={form.errs.total ? "alert" : undefined} style={{ margin: 0 }}>{form.errs.total || `合计 ${+total.toFixed(2)}%`}</p>
        {dirty && <BasisField form={form} />}
        <div><Button kind="primary" disabled={!dirty} loading={form.busy} onClick={save}>保存更改</Button></div>
      </div>
    </section>
  );
}

function OrderColumnsCard() {
  const { draft, run } = useConfig();
  const snap = draft.snapshot;
  const form = useForm({ cols: snap.order_wh_columns, add: "" });
  const { f, setF } = form;
  const dirty = JSON.stringify(f.cols) !== JSON.stringify(snap.order_wh_columns);
  const owner = (c) => snap.warehouses.find((w) => w.order_col === c)?.name || snap.supplier_rules.find((r) => r.order_col === c)?.label;
  const move = (i, d) => { const a = [...f.cols]; [a[i], a[i + d]] = [a[i + d], a[i]]; setF({ ...f, cols: a }); };
  const save = () => submit(form, (x) => (x.cols.length ? {} : { cols: "至少保留一列" }),
    () => run(() => api.putOrderColumns({ columns: f.cols, basis: form.basis }), "已保存订单汇总仓列")).then((ok) => ok && form.setBasis(""));
  return (
    <section className="card">
      <header><h2>订单汇总仓列</h2><span className="hint">导出订单汇总时仓列的名称与顺序，需与海鼎模板一致</span></header>
      <div className="card-body form">
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        <ul className="order-list">{f.cols.map((c, i) => (
          <li key={c}>
            <span className="grow">{c}</span>
            <span className="hint">{owner(c) || "未被使用（导出时留空）"}</span>
            <Button kind="link" disabled={i === 0} onClick={() => move(i, -1)} aria-label={`上移 ${c}`}>上移</Button>
            <Button kind="link" disabled={i === f.cols.length - 1} onClick={() => move(i, 1)} aria-label={`下移 ${c}`}>下移</Button>
            <Button kind="link" className="btn link danger-text" onClick={() => setF({ ...f, cols: f.cols.filter((x) => x !== c) })}>移除</Button>
          </li>))}</ul>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <input className="input" value={f.add} onChange={form.set("add")} placeholder="新列名，例如新仓的订单列" aria-label="新列名" />
          <Button disabled={!f.add.trim() || f.cols.includes(f.add.trim())} onClick={() => setF({ cols: [...f.cols, f.add.trim()], add: "" })}>添加列</Button>
        </div>
        {dirty && <><Notice tone="warning">订单汇总的列是与海鼎约定的模板，改动前请确认海鼎已同步。</Notice><BasisField form={form} /></>}
        <div><Button kind="primary" disabled={!dirty} loading={form.busy} onClick={save}>保存更改</Button></div>
      </div>
    </section>
  );
}

function LeadCard() {
  const { draft, run } = useConfig();
  const p = draft.snapshot.params;
  const form = useForm({ lead: { ...p.lead_months }, def: p.default_lead });
  const { f, setF } = form;
  const dirty = JSON.stringify(f.lead) !== JSON.stringify(p.lead_months) || Number(f.def) !== p.default_lead;
  const save = () => submit(form, (x) => (Object.values(x.lead).every((v) => /^\d+$/.test(String(v)) && v <= 12) ? {} : { lead: "请填写 0~12 的整数月数" }),
    () => run(() => api.putLead({ lead_months: Object.fromEntries(Object.entries(f.lead).map(([k, v]) => [k, Number(v)])), default_lead: Number(f.def), basis: form.basis }), "已保存生产周期")).then((ok) => ok && form.setBasis(""));
  return (
    <section className="card">
      <header><h2>生产周期</h2><span className="hint">决定用哪个月的历史做分仓：下单时点 = 交货月 − 生产周期 − 1</span></header>
      <div className="card-body form">
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        {form.errs.lead && <span className="field-error">{form.errs.lead}</span>}
        <div className="row" style={{ gap: 16 }}>{Object.keys(f.lead).map((k) => (
          <Field key={k} label={`${k}（月）`}><input className="input" style={{ width: 96 }} inputMode="numeric" value={f.lead[k]} onChange={(e) => setF({ ...f, lead: { ...f.lead, [k]: e.target.value } })} /></Field>))}
          <Field label="其他大类（月）"><input className="input" style={{ width: 96 }} inputMode="numeric" value={f.def} onChange={(e) => setF({ ...f, def: e.target.value })} /></Field>
        </div>
        {dirty && <BasisField form={form} />}
        <div><Button kind="primary" disabled={!dirty} loading={form.busy} onClick={save}>保存更改</Button></div>
      </div>
    </section>
  );
}

export default function Rules() {
  const { draft, run } = useConfig();
  const toast = useToast();
  const snap = draft.snapshot;
  const [merge, setMerge] = useState(null);
  const [supplier, setSupplier] = useState(null);
  const del = async (label, fn) => {
    if (!window.confirm(`删除「${label}」？`)) return;
    try { await run(fn, `已删除「${label}」`); } catch (e) { toast(e.message, "error"); }
  };
  return (
    <div className="stack-lg">
      <div className="tab-head">
        <div><p>规则里写到的仓停止分货后，会自动改为它的继任仓；不想跟随时直接修改规则并写明依据。</p></div>
      </div>

      <section className="card">
        <header><h2>品类临时规则</h2><span className="hint">某些品类不再分给某仓</span>
          <div className="actions"><Button kind="primary" onClick={() => setMerge({ rule: null })}>新建规则</Button></div></header>
        {snap.merge_rules.length === 0 ? <Empty title="没有品类临时规则" /> : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>规则</th><th>原仓 → 承接仓</th><th>大类</th><th>范围</th><th className="ops">操作</th></tr></thead>
            <tbody>{snap.merge_rules.map((r) => (
              <tr key={r.key}>
                <td><div className="row"><span className="cell-main">{r.label}</span>{!r.enabled && <span className="tag">已停用</span>}</div><div className="cell-sub">{r.basis}</div></td>
                <td>{r.from_wh} → {r.to_wh}</td><td>{r.dalei?.length ? r.dalei.join("、") : "全部"}</td><td>{r.exclude_kids ? "仅成人" : "含童装"}</td>
                <td className="ops"><Button kind="link" onClick={() => setMerge({ rule: r })}>编辑</Button>
                  <Button kind="link" className="btn link danger-text" onClick={() => del(r.label, () => api.deleteMergeRule(r.key))}>删除</Button></td>
              </tr>))}</tbody>
          </table></div>)}
      </section>

      <div className="grid2">
        <QflFallbackCard />
        <LeadCard />
      </div>

      <section className="card">
        <header><h2>供应商直发</h2><span className="hint">命中的批次整批进指定仓，不分仓</span>
          <div className="actions"><Button onClick={() => setSupplier({ rule: null })}>新建规则</Button></div></header>
        {snap.supplier_rules.length === 0 ? <Empty title="没有供应商直发规则" /> : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>规则</th><th>供应商</th><th>去向仓</th><th>另记订单列 / 入仓地</th><th className="ops">操作</th></tr></thead>
            <tbody>{snap.supplier_rules.map((r) => (
              <tr key={r.key}>
                <td className="cell-main">{r.label}</td><td>{r.suppliers.join("、")}</td><td>{r.wh}</td>
                <td className="cell-sub">{[r.order_col, r.sccp_name, r.receive_code].filter(Boolean).join(" / ") || "—"}</td>
                <td className="ops"><Button kind="link" onClick={() => setSupplier({ rule: r })}>编辑</Button>
                  <Button kind="link" className="btn link danger-text" onClick={() => del(r.label, () => api.deleteSupplierRule(r.key))}>删除</Button></td>
              </tr>))}</tbody>
          </table></div>)}
      </section>

      <FallbackFixedCard />
      <OrderColumnsCard />
      {merge && <MergeRuleModal rule={merge.rule} onClose={() => setMerge(null)} />}
      {supplier && <SupplierModal rule={supplier.rule} onClose={() => setSupplier(null)} />}
    </div>
  );
}
