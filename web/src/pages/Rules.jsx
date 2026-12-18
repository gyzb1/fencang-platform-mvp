// 分仓规则：品类临时规则、起分量兜底、兜底固定比例、供应商直发、生产周期。
import { useState } from "react";

import { api } from "../api.js";
import { useConfig } from "../context.js";
import { Button, Empty, Field, Hint, Modal, Notice, Select, useToast } from "../components/ui.jsx";

const BIG = ["鞋", "服装", "配件", "器材", "推广品"];
const PARTICIPATING = ["爬坡", "正常", "迁出中"];
// 最终状态（所有状态变更生效后）：判断仓是否已停止分货/关闭
function finalStatus(snap, name) {
  const rows = (snap.status_changes || []).filter((s) => s.wh === name).sort((a, b) => a.effective.localeCompare(b.effective));
  const initial = snap.warehouses.find((w) => w.name === name)?.initial_status || "正常";
  return rows.length ? rows[rows.length - 1].status : initial;
}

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
          <Field label="原仓" required error={form.errs.from_wh}><Select value={f.from_wh} onChange={(v) => setF({ ...f, from_wh: v })} ariaLabel="原仓" options={[{ value: "", label: "请选择" }, ...whs.map((n) => ({ value: n, label: n }))]} /></Field>
          <Field label="承接仓" required error={form.errs.to_wh}><Select value={f.to_wh} onChange={(v) => setF({ ...f, to_wh: v })} ariaLabel="承接仓" options={[{ value: "", label: "请选择" }, ...whs.map((n) => ({ value: n, label: n }))]} /></Field>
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
        <Field label="去向仓" required error={form.errs.wh}><Select value={f.wh} onChange={(v) => form.setF({ ...f, wh: v })} ariaLabel="去向仓" options={[{ value: "", label: "请选择" }, ...whs.map((n) => ({ value: n, label: n }))]} /></Field>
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

export function QflFallbackCard() {
  const { draft, run } = useConfig();
  const snap = draft.snapshot;
  const whs = snap.warehouses.map((w) => w.name);
  const whOptions = whs.map((n) => {
    const st = finalStatus(snap, n);
    const inactive = !PARTICIPATING.includes(st);
    return { value: n, label: n + (inactive ? `（${st}）` : ""), disabled: inactive };
  });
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
      <header><h2>起分量兜底<Hint text="什么时候用：单量太小不起量，不套模型，只在主仓 / 副仓之间分" /></h2></header>
      <div className="card-body form">
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        <div className="form-row">
          <Field label="主仓"><Select value={f.main_wh} onChange={(v) => form.setF({ ...f, main_wh: v })} ariaLabel="主仓" options={whOptions} /></Field>
          <Field label="副仓" error={form.errs.sub_wh}><Select value={f.sub_wh} onChange={(v) => form.setF({ ...f, sub_wh: v })} ariaLabel="副仓" options={whOptions} /></Field>
        </div>
        <Field label="副仓最低份额（%）" error={form.errs.sub_min_share} hint="副仓至少拿这么多（不低于模型给它的量），其余进主仓">
          <input className="input" style={{ width: 200 }} inputMode="decimal" value={f.sub_min_share} onChange={form.set("sub_min_share")} />
        </Field>
        {dirty && <BasisField form={form} />}
        <div className="row" style={{ justifyContent: "flex-end" }}><Button kind="primary" disabled={!dirty} loading={form.busy} onClick={save}>保存更改</Button></div>
      </div>
    </section>
  );
}

export function FallbackFixedCard() {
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
      <header><h2>兜底固定比例<Hint text="什么时候用：新货既没模型、也没历史销售时，按这个固定比例分；全部留空 = 各仓均分" /></h2></header>
      <div className="card-body form">
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        <div className="share-row">{snap.warehouses.map((w) => {
          const st = finalStatus(snap, w.name);
          const paused = (snap.paused || []).find((p) => p.wh === w.name);
          const inactive = !PARTICIPATING.includes(st) || !!paused;
          const tip = paused
            ? "应急暂停中，此份额暂不生效，恢复分货后自动恢复"
            : `${st}不参与分仓，此份额失效${w.successor ? `，将转给继任仓 ${w.successor}` : "，按比例分给其余仓"}`;
          const input = <input className="input" inputMode="decimal" value={f[w.name]} onChange={form.set(w.name)} disabled={inactive} />;
          return (
            <Field key={w.name} error={form.errs[w.name]} label={`${w.name}（%）`}>
              {inactive ? <span className="tt" data-tip={tip}>{input}</span> : input}
            </Field>
          );
        })}</div>
        <p className={form.errs.total ? "field-error" : "hint"} role={form.errs.total ? "alert" : undefined} style={{ margin: 0 }}>{form.errs.total || `合计 ${+total.toFixed(2)}%`}</p>
        {dirty && <BasisField form={form} />}
        <div className="row" style={{ justifyContent: "flex-end" }}><Button kind="primary" disabled={!dirty} loading={form.busy} onClick={save}>保存更改</Button></div>
      </div>
    </section>
  );
}

export function LeadCard() {
  const { draft, run } = useConfig();
  const p = draft.snapshot.params;
  const form = useForm({ lead: { ...p.lead_months }, def: p.default_lead });
  const { f, setF } = form;
  const dirty = JSON.stringify(f.lead) !== JSON.stringify(p.lead_months) || Number(f.def) !== p.default_lead;
  const save = () => submit(form, (x) => (Object.values(x.lead).every((v) => /^\d+$/.test(String(v)) && v <= 12) ? {} : { lead: "请填写 0~12 的整数月数" }),
    () => run(() => api.putLead({ lead_months: Object.fromEntries(Object.entries(f.lead).map(([k, v]) => [k, Number(v)])), default_lead: Number(f.def), basis: form.basis }), "已保存生产周期")).then((ok) => ok && form.setBasis(""));
  return (
    <section className="card">
      <header><h2>生产周期<Hint text="什么时候用：各品类从下单到交货要几个月，决定用哪个月的历史分仓；一般不用动" /></h2></header>
      <div className="card-body form">
        {form.errs.form && <Notice tone="danger" title="保存失败">{form.errs.form}</Notice>}
        {form.errs.lead && <span className="field-error">{form.errs.lead}</span>}
        <div className="share-row">{Object.keys(f.lead).map((k) => (
          <Field key={k} label={`${k}（月）`}><input className="input" inputMode="numeric" value={f.lead[k]} onChange={(e) => setF({ ...f, lead: { ...f.lead, [k]: e.target.value } })} /></Field>))}
          <Field label="其他大类（月）"><input className="input" inputMode="numeric" value={f.def} onChange={(e) => setF({ ...f, def: e.target.value })} /></Field>
        </div>
        {dirty && <BasisField form={form} />}
        <div className="row" style={{ justifyContent: "flex-end" }}><Button kind="primary" disabled={!dirty} loading={form.busy} onClick={save}>保存更改</Button></div>
      </div>
    </section>
  );
}

// 调整分仓：品类临时规则（某类货改发到指定仓）
export function MergeRulesCard() {
  const { draft, run } = useConfig();
  const toast = useToast();
  const snap = draft.snapshot;
  const [merge, setMerge] = useState(null);
  const del = async (label, fn) => {
    if (!window.confirm(`删除「${label}」？`)) return;
    try { await run(fn, `已删除「${label}」`); } catch (e) { toast(e.message, "error"); }
  };
  return (
    <>
      <section className="card">
        <header><h2>品类临时规则<Hint text="什么时候用：某类货不想再发某仓，原仓那份改发承接仓" /></h2>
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
      {merge && <MergeRuleModal rule={merge.rule} onClose={() => setMerge(null)} />}
    </>
  );
}

// 基础设置：供应商直发（某供应商整批直达某仓）
export function SupplierRulesCard() {
  const { draft, run } = useConfig();
  const toast = useToast();
  const snap = draft.snapshot;
  const [supplier, setSupplier] = useState(null);
  const del = async (label, fn) => {
    if (!window.confirm(`删除「${label}」？`)) return;
    try { await run(fn, `已删除「${label}」`); } catch (e) { toast(e.message, "error"); }
  };
  return (
    <>
      <div className="row" style={{ justifyContent: "flex-end", marginBottom: 8 }}>
        <Button onClick={() => setSupplier({ rule: null })}>新建规则</Button>
      </div>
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
      {supplier && <SupplierModal rule={supplier.rule} onClose={() => setSupplier(null)} />}
    </>
  );
}

// 兜底规则与生产周期由 Base.jsx 直接用 QflFallbackCard / FallbackFixedCard / LeadCard 组合，不再需要 FallbackAndLeadCard。
