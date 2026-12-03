// 覆盖区域：覆盖变更（迁仓 / 新开仓 / 区域改判都用它）+ 现行区域 → 仓组 覆盖表。
import { useEffect, useMemo, useState } from "react";

import { api, pct, today } from "../api.js";
import { useConfig } from "../context.js";
import { BasisModal, Button, Drawer, Empty, Field, Modal, Notice, useToast } from "../components/ui.jsx";

const sideText = (s) => (s.type === "group" ? `${s.name}（仓组）` : s.name);
const regionText = (rs) => rs.map((r) => r.province + (r.city || "")).join("、");

function SidePicker({ label, value, onChange, snap, error }) {
  const groups = [...new Set(snap.warehouses.map((w) => w.group).filter(Boolean))];
  return (
    <Field label={label} required error={error}>
      <div className="row" style={{ flexWrap: "nowrap" }}>
        <div className="seg" role="group" aria-label={`${label}类型`}>
          <button type="button" aria-pressed={value.type === "wh"} onClick={() => onChange({ type: "wh", name: "" })}>仓</button>
          <button type="button" aria-pressed={value.type === "group"} onClick={() => onChange({ type: "group", name: "" })}>仓组</button>
        </div>
        <select className="select" value={value.name} onChange={(e) => onChange({ ...value, name: e.target.value })} aria-label={label}>
          <option value="">请选择</option>
          {(value.type === "wh" ? snap.warehouses.map((w) => w.name) : groups).map((n) => <option key={n}>{n}</option>)}
        </select>
      </div>
    </Field>
  );
}

function ChangeForm({ initial, onClose }) {
  const { draft, meta, run } = useConfig();
  const snap = draft.snapshot;
  const isNew = !initial;
  const [f, setF] = useState(initial ? {
    label: initial.label, regions: initial.regions, from: initial.from, to: initial.to, effective: initial.effective,
    share_mode: initial.share_mode, manual_share: initial.manual_share || {},
  } : { label: "", regions: [], from: { type: "wh", name: "" }, to: { type: "wh", name: "" }, effective: today(), share_mode: "auto", manual_share: {} });
  const [basis, setBasis] = useState("");
  const [cityText, setCityText] = useState("");
  const [est, setEst] = useState(null);
  const [errs, setErrs] = useState({});
  const [busy, setBusy] = useState(false);

  // 省 → 现行覆盖的仓组，帮助业务确认原发货方
  const coverOf = useMemo(() => Object.fromEntries(snap.coverage.filter((c) => !c.city).map((c) => [c.province, c.group])), [snap]);
  const ready = f.regions.length && f.from.name && f.to.name && f.effective;
  useEffect(() => {
    if (!ready) { setEst(null); return; }
    const t = setTimeout(() => api.estimateCoverage({ ...f, label: f.label || "预估", basis: "-" }).then(setEst).catch((e) => setEst({ error: e.message })), 300);
    return () => clearTimeout(t);
  }, [JSON.stringify(f)]);  // eslint-disable-line react-hooks/exhaustive-deps

  const toggleProvince = (p) => {
    const has = f.regions.some((r) => r.province === p && !r.city);
    setF({ ...f, regions: has ? f.regions.filter((r) => !(r.province === p && !r.city)) : [...f.regions, { province: p, city: null }] });
  };
  const addCity = () => {
    const m = cityText.trim().match(/^(.+?(?:省|自治区|市))(.+市|.+州|.+盟|.+地区)$/);
    if (!m) { setErrs({ ...errs, city: "格式：省 + 市，例如“山东省临沂市”" }); return; }
    setF({ ...f, regions: [...f.regions, { province: m[1], city: m[2] }], share_mode: "manual" });
    setCityText(""); setErrs({ ...errs, city: "" });
  };
  const fromWhs = f.from.type === "group" ? snap.warehouses.filter((w) => w.group === f.from.name).map((w) => w.name) : (f.from.name ? [f.from.name] : []);

  const save = async () => {
    const e = {};
    if (!f.label.trim()) e.label = "请填写名称，例如“江苏 奉贤→吴江”";
    if (!f.regions.length) e.regions = "请至少选择一个区域";
    if (!f.from.name) e.from = "请选择原发货方";
    if (!f.to.name) e.to = "请选择承接方";
    if (f.from.type === f.to.type && f.from.name && f.from.name === f.to.name) e.to = "承接方不能与原发货方相同";
    if (!f.effective) e.effective = "请选择生效日";
    if (f.share_mode === "manual" && fromWhs.some((w) => !(f.manual_share[w] > 0 && f.manual_share[w] <= 1))) e.share = "请为每个原发货仓填写 0~100% 之间的份额";
    if (!basis.trim()) e.basis = "请填写依据";
    setErrs(e);
    if (Object.values(e).some(Boolean)) return;
    setBusy(true);
    try {
      const body = { ...f, label: f.label.trim(), basis };
      await run(() => (isNew ? api.addCoverage(body) : api.putCoverage(initial.id, body)), isNew ? `已新建覆盖变更「${body.label}」` : "已保存覆盖变更");
      onClose();
    } catch (x) { setErrs({ form: x.message }); } finally { setBusy(false); }
  };

  return (
    <Drawer title={isNew ? "新建覆盖变更" : `编辑覆盖变更：${initial.label}`} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button>
      <Button kind="primary" loading={busy} onClick={save}>{isNew ? "新建覆盖变更" : "保存更改"}</Button>
    </>}>
      <div className="form">
        <Notice tone="info">从生效日（交货日）起，所选区域原由「原发货方」发的那部分份额，改由「承接方」承接。
          承接比例按基期 {meta.lane_window?.join(" ~ ")} 的实际发货自动计算。</Notice>
        {errs.form && <Notice tone="danger" title="保存失败">{errs.form}</Notice>}
        <Field label="名称" required error={errs.label}>
          <input className="input" value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} placeholder="例如：江苏 奉贤→吴江" />
        </Field>
        <Field label="区域（整省）" required error={errs.regions} hint="点击选择；括号里是该省现行覆盖的仓组">
          <div className="chips">{meta.provinces.map((p) => (
            <button key={p} type="button" className="chip" aria-pressed={f.regions.some((r) => r.province === p && !r.city)}
              onClick={() => toggleProvince(p)}>{p}{coverOf[p] ? `（${coverOf[p]}）` : ""}</button>))}</div>
        </Field>
        <Field label="区域（到市）" error={errs.city} hint="基期只有省级发货数据，选了市级区域需手工填写承接份额">
          <div className="row" style={{ flexWrap: "nowrap" }}>
            <input className="input" value={cityText} onChange={(e) => setCityText(e.target.value)} placeholder="山东省临沂市" onKeyDown={(e) => e.key === "Enter" && addCity()} />
            <Button onClick={addCity}>添加</Button>
          </div>
          {f.regions.some((r) => r.city) && <div className="chips">{f.regions.filter((r) => r.city).map((r) => (
            <button key={r.province + r.city} type="button" className="chip" aria-pressed="true" title="点击移除"
              onClick={() => setF({ ...f, regions: f.regions.filter((x) => x !== r) })}>{r.province}{r.city} ×</button>))}</div>}
        </Field>
        <div className="form-row">
          <SidePicker label="原发货方" value={f.from} onChange={(v) => setF({ ...f, from: v })} snap={snap} error={errs.from} />
          <SidePicker label="承接方" value={f.to} onChange={(v) => setF({ ...f, to: v })} snap={snap} error={errs.to} />
        </div>
        <Field label="生效日（交货日）" required error={errs.effective}>
          <input type="date" className="input" style={{ width: 200 }} value={f.effective} onChange={(e) => setF({ ...f, effective: e.target.value })} />
        </Field>
        <Field label="承接比例" error={errs.share}>
          <div className="seg" role="group" aria-label="承接比例来源">
            <button type="button" aria-pressed={f.share_mode === "auto"} onClick={() => setF({ ...f, share_mode: "auto" })}>按基期发货自动计算</button>
            <button type="button" aria-pressed={f.share_mode === "manual"} onClick={() => setF({ ...f, share_mode: "manual" })}>手工填写</button>
          </div>
          {f.share_mode === "manual" ? (
            <div className="stack">{fromWhs.map((w) => (
              <div key={w} className="row"><span style={{ width: 80 }}>{w}</span>
                <input className="input" style={{ width: 120 }} inputMode="decimal" aria-label={`${w} 转出份额（%）`}
                  value={f.manual_share[w] != null ? +(f.manual_share[w] * 100).toFixed(4) : ""}
                  onChange={(e) => setF({ ...f, manual_share: { ...f.manual_share, [w]: Number(e.target.value) / 100 } })} />
                <span className="hint">% 的 {w} 份额转出</span></div>))}</div>
          ) : !ready ? <span className="hint">选好区域、原发货方和承接方后自动计算</span>
            : !est ? <div className="skeleton" style={{ width: 240 }} />
              : est.error ? <span className="field-error">{est.error}</span>
                : <table className="table compact"><thead><tr><th>原发货仓</th><th className="num">转出份额</th><th>说明</th></tr></thead>
                  <tbody>{Object.entries(est).map(([w, v]) => (
                    <tr key={w}><td>{w}</td><td className="num">{pct(v.share)}</td><td className="cell-sub">{v.note || `基期 ${w} 发往所选区域的件数占比`}</td></tr>))}</tbody></table>}
        </Field>
        <Field label="依据" required error={errs.basis}>
          <textarea className="textarea" value={basis} onChange={(e) => setBasis(e.target.value)} placeholder="业务通知的时间、发起人或文件编号" />
        </Field>
      </div>
    </Drawer>
  );
}

function CoverageRowModal({ row, onClose }) {
  const { draft, run } = useConfig();
  const groups = [...new Set(draft.snapshot.warehouses.map((w) => w.group).filter(Boolean))];
  const [f, setF] = useState(row || { area_code: "", name: "", province: "", city: "", group: "", note: "" });
  const [basis, setBasis] = useState("");
  const [errs, setErrs] = useState({});
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const save = async () => {
    const e = {};
    if (!f.province?.trim()) e.province = "请填写省份全称，例如“江苏省”";
    if (!f.group) e.group = "请选择仓组";
    if (!basis.trim()) e.basis = "请填写依据";
    setErrs(e);
    if (Object.keys(e).length) return;
    setBusy(true);
    try {
      await run(() => api.putCoverageRow(row ? row.id : "new", { ...f, city: f.city || null, basis }), "已保存覆盖区域");
      onClose();
    } catch (x) { setErrs({ form: x.message }); } finally { setBusy(false); }
  };
  return (
    <Modal title={row ? "编辑覆盖区域" : "新增覆盖区域"} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button><Button kind="primary" loading={busy} onClick={save}>保存更改</Button></>}>
      <div className="form">
        <Notice tone="info">这里是现行的「区域 → 仓组」覆盖表，用于展示和对照。改变某区域的分货请新建覆盖变更，它会带生效日并自动计算份额。</Notice>
        {errs.form && <Notice tone="danger" title="保存失败">{errs.form}</Notice>}
        <div className="form-row">
          <Field label="省" required error={errs.province}><input className="input" value={f.province || ""} onChange={set("province")} /></Field>
          <Field label="市" hint="为空表示整省"><input className="input" value={f.city || ""} onChange={set("city")} /></Field>
        </div>
        <Field label="仓组" required error={errs.group}>
          <select className="select" value={f.group || ""} onChange={set("group")}><option value="">请选择</option>{groups.map((g) => <option key={g}>{g}</option>)}</select>
        </Field>
        <Field label="备注"><input className="input" value={f.note || ""} onChange={set("note")} /></Field>
        <Field label="依据" required error={errs.basis}><textarea className="textarea" value={basis} onChange={(e) => setBasis(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}

export default function Coverage() {
  const { draft, run } = useConfig();
  const toast = useToast();
  const snap = draft.snapshot;
  const [tab, setTab] = useState("changes");
  const [form, setForm] = useState(null);
  const [absorbing, setAbsorbing] = useState(null);
  const [rowEdit, setRowEdit] = useState(null);
  const now = today();
  const changes = [...snap.coverage_changes].sort((a, b) => a.effective.localeCompare(b.effective));
  const groups = [...new Set(snap.warehouses.map((w) => w.group).filter(Boolean))];

  const del = async (c) => {
    if (!window.confirm(`删除覆盖变更「${c.label}」？`)) return;
    try { await run(() => api.deleteCoverage(c.id), "已删除覆盖变更"); } catch (e) { toast(e.message, "error"); }
  };
  const delRow = async (r) => {
    if (!window.confirm(`删除覆盖区域「${r.province}${r.city || ""}」？`)) return;
    try { await run(() => api.deleteCoverageRow(r.id), "已删除覆盖区域"); } catch (e) { toast(e.message, "error"); }
  };

  return (
    <div className="stack-lg">
      <div className="tab-head">
        <div>
          <p>迁仓、新开仓、区域改判都用覆盖变更：指定区域从某天起由哪个仓承接，承接份额按基期发货自动计算。</p>
        </div>
        <div className="actions">
          {tab === "changes" ? <Button kind="primary" onClick={() => setForm({ initial: null })}>新建覆盖变更</Button>
            : <Button kind="primary" onClick={() => setRowEdit({ row: null })}>新增覆盖区域</Button>}
        </div>
      </div>
      <div className="seg" role="tablist" style={{ width: "fit-content" }}>
        <button role="tab" aria-pressed={tab === "changes"} aria-selected={tab === "changes"} onClick={() => setTab("changes")}>覆盖变更（{changes.length}）</button>
        <button role="tab" aria-pressed={tab === "map"} aria-selected={tab === "map"} onClick={() => setTab("map")}>现行覆盖表（{snap.coverage.length}）</button>
      </div>

      {tab === "changes" ? (
        <section className="card">
          {changes.length === 0 ? <Empty title="还没有覆盖变更" desc="迁仓或新开仓时，在这里指定哪些区域改由新仓承接。"
            action={<Button kind="primary" onClick={() => setForm({ initial: null })}>新建覆盖变更</Button>} /> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>覆盖变更</th><th>区域</th><th>原发货方 → 承接方</th><th className="num">生效日</th><th className="num">承接份额</th><th className="ops">操作</th></tr></thead>
              <tbody>{changes.map((c) => {
                const state = c.absorbed ? ["已并入模型", ""] : c.effective <= now ? ["生效中", "success"] : ["待生效", "primary"];
                return (
                  <tr key={c.id}>
                    <td><div className="row"><span className="cell-main">{c.label}</span><span className={`tag ${state[1]}`}>{state[0]}</span></div>
                      <div className="cell-sub">{c.basis}</div></td>
                    <td>{regionText(c.regions)}</td>
                    <td>{sideText(c.from)} → {sideText(c.to)}</td>
                    <td className="num">{c.effective}</td>
                    <td className="num">{Object.entries(c.computed || {}).map(([w, v]) => <div key={w}>{w} {pct(v.share)}{v.note ? " ⚠" : ""}</div>)}</td>
                    <td className="ops">
                      <Button kind="link" onClick={() => setForm({ initial: c })}>编辑</Button>
                      <Button kind="link" onClick={() => setAbsorbing(c)}>{c.absorbed ? "取消并入" : "标记已并入模型"}</Button>
                      <Button kind="link" className="btn link danger-text" onClick={() => del(c)}>删除</Button>
                    </td>
                  </tr>);
              })}</tbody>
            </table></div>)}
          <p className="hint card-body" style={{ margin: 0 }}>
            「已并入模型」：模型用变更后的销量重新训练后，变更已体现在模型比例里，不再重复施用。发布新模型时由管理员确认。
          </p>
        </section>
      ) : (
        <section className="card">
          <div className="table-wrap"><table className="table compact">
            <thead><tr><th>省</th><th>市</th><th>仓组</th><th>组内仓库</th><th>备注</th><th className="ops">操作</th></tr></thead>
            <tbody>{[...snap.coverage].sort((a, b) => (a.group + a.province).localeCompare(b.group + b.province)).map((r) => (
              <tr key={r.id}>
                <td className="cell-main">{r.province}</td><td>{r.city || "整省"}</td><td>{r.group}</td>
                <td>{snap.warehouses.filter((w) => w.group === r.group).map((w) => w.name).join("、") || <span className="tag danger plain">无仓</span>}</td>
                <td className="cell-sub">{r.note || ""}</td>
                <td className="ops"><Button kind="link" onClick={() => setRowEdit({ row: r })}>编辑</Button>
                  <Button kind="link" className="btn link danger-text" onClick={() => delRow(r)}>删除</Button></td>
              </tr>))}</tbody>
          </table></div>
          <p className="hint card-body" style={{ margin: 0 }}>仓组：{groups.map((g) => `${g}（${snap.warehouses.filter((w) => w.group === g).map((w) => w.name).join("、")}）`).join("；")}</p>
        </section>
      )}

      {form && <ChangeForm initial={form.initial} onClose={() => setForm(null)} />}
      {rowEdit && <CoverageRowModal row={rowEdit.row} onClose={() => setRowEdit(null)} />}
      {absorbing && <BasisModal title={absorbing.absorbed ? "取消「已并入模型」" : "标记为已并入模型"}
        confirmText={absorbing.absorbed ? "取消并入" : "标记已并入"}
        desc={absorbing.absorbed ? `「${absorbing.label}」将重新施用到分仓比例上。` : `「${absorbing.label}」将不再施用：请确认当前模型已用变更后的销量重新训练。`}
        onClose={() => setAbsorbing(null)}
        onConfirm={(basis) => run(() => api.absorbCoverage(absorbing.id, { absorbed: !absorbing.absorbed, basis }), "已更新")} />}
    </div>
  );
}
