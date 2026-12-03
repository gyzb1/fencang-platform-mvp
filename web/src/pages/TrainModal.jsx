// 训练新模型：分步弹窗（数据文件 → 时间范围 → 训练仓口径 → 确认）。
// 数据文件来自原始数据目录的扫描结果；每次改动都交给服务端校验（覆盖、重叠、泄漏、要重建哪些数据）。
import { Fragment, useEffect, useRef, useState } from "react";

import { api, dt, num } from "../api.js";
import { Button, Field, LoadError, Modal, Notice, SkeletonRows, StatusTag, useToast } from "../components/ui.jsx";

const STEPS = [["files", "数据文件"], ["windows", "时间范围"], ["plan", "训练仓口径"], ["confirm", "确认"]];
const GROUPS = [
  ["sales", "销售明细", "训练的特征期、目标期和回测的实际销量都取自这里；同一个月只能出现在一个文件里"],
  ["inventory", "库存明细", "训练样本要求有库存记录；现有系统对照只用测试期开始前的库存；另选一个文件作为线上扣库存用的快照"],
  ["freight", "顺丰运费", "地区需求与跨仓溢价"],
];

const ym = (s) => { const [y, m] = s.split("-").map(Number); return y * 12 + m; };
const label = (v) => { const y = Math.floor((v - 1) / 12); return `${y}-${String(v - y * 12).padStart(2, "0")}`; };
const gb = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`);
const okMonth = (s) => /^\d{4}-(0[1-9]|1[0-2])$/.test(s || "");

function body(f) {
  const v = f.windows.validation;
  return { plan: f.plan, files: f.files, rebuild_data: f.rebuild_data, note: f.note,
    windows: { ...f.windows, validation: v.mode === "time" ? { mode: "time", from: v.from, to: v.to } : { mode: "random", share: v.share } } };
}

function Issues({ x }) {
  if (!x) return null;
  return <>
    {x.errors.length > 0 && <Notice tone="danger" title="需要先修改" items={x.errors} />}
    {x.warnings.length > 0 && <Notice tone="warning" title="请确认" items={x.warnings} />}
  </>;
}

// ---------------------------------------------------------------- 1. 数据文件
function ScanBar({ ds, onScan }) {
  const s = ds.scan;
  const last = ds.files.map((x) => x.scanned_at).filter(Boolean).sort().at(-1);
  return (
    <div className="scanbar">
      <div className="grow">
        {s.running ? <>
          <div>正在扫描 <b>{s.current || "…"}</b>（第 {Math.min(s.files_done + 1, s.files_total)} / {s.files_total} 个）</div>
          <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={s.bytes_total ? Math.round((s.bytes_done / s.bytes_total) * 100) : 0}>
            <span style={{ width: `${s.bytes_total ? (s.bytes_done / s.bytes_total) * 100 : 0}%` }} /></div>
        </> : <>
          <div>原始数据目录 <span className="mono">{ds.raw_dir}</span></div>
          <div className="hint">
            {ds.files.length} 个文件{last && `，最近扫描 ${dt(last)}`}
            {ds.unscanned.length > 0 && `；${ds.unscanned.length} 个新文件或有变动的文件还没扫描`}
            {s.error && <span className="field-error">；上次扫描出错：{s.error}</span>}
          </div>
        </>}
      </div>
      <Button onClick={() => onScan(false)} loading={s.running} disabled={s.running}>扫描新文件</Button>
      <Button kind="link" onClick={() => onScan(true)} disabled={s.running}>全部重新扫描</Button>
    </div>
  );
}

function FileStatus({ x }) {
  if (!x.scanned) return <span className="tag warn-soft">未扫描</span>;
  return <span className="row" style={{ gap: 4 }}>
    {!x.format_ok && <span className="tag danger">列数不对（{x.columns}）</span>}
    {x.months && !x.last_complete && <span className="tag warn-soft" title="最后一天离月底超过 1 天">末月只到 {x.last_date?.slice(5)}</span>}
    {x.gaps?.length > 0 && <span className="tag warn-soft" title={x.gaps.join("、")}>中间缺 {x.gaps.length} 个月</span>}
    {x.format_ok && x.last_complete && !x.gaps?.length && <span className="hint">—</span>}
  </span>;
}

function FilesStep({ ds, f, setF, onScan, onSuggest, issues }) {
  const sel = f.files;
  const toggle = (kind, name, on) => {
    const list = on ? [...sel[kind], name] : sel[kind].filter((n) => n !== name);
    const files = { ...sel, [kind]: list };
    if (kind === "inventory" && !on && sel.snapshot === name) files.snapshot = "";
    if (kind === "inventory" && on && !sel.snapshot) files.snapshot = name;
    setF({ ...f, files });
  };
  const chosen = new Set([...sel.sales, ...sel.inventory, ...sel.freight]);
  const fresh = ds.files.filter((x) => x.scanned && x.format_ok && x.kind !== "other" && !chosen.has(x.name));
  const others = ds.files.filter((x) => x.kind === "other");
  return (
    <div className="stack-lg">
      <p className="hint" style={{ margin: 0 }}>
        新数据直接放进原始数据目录，文件名带「销售明细」「库存明细」「sf_fee」即可识别（例如 <span className="mono">11月_dw_temp.调拨_销售明细数据.data</span>），
        点「扫描新文件」后就能在这里选用。扫描只读每行开头的日期，约 1 GB/秒；没变过的文件不会重扫。
      </p>
      <ScanBar ds={ds} onScan={onScan} />
      {fresh.length > 0 && ds.suggest && (
        <Notice tone="info" title={`有 ${fresh.length} 个文件还没选用`}>
          {fresh.map((x) => `${x.name}（${x.first === x.last ? x.first : `${x.first} ~ ${x.last}`}）`).join("、")}
          <div style={{ marginTop: 8 }}><Button onClick={onSuggest}>按最新数据排布</Button>
            <span className="hint">　选上全部文件，测试期取最近 3 个整月，目标期、特征期往前各 12 个月</span></div>
        </Notice>)}
      {GROUPS.map(([kind, title, desc]) => {
        const rows = ds.files.filter((x) => x.kind === kind).sort((a, b) => (a.first || "9999").localeCompare(b.first || "9999"));
        return (
          <section key={kind} className="file-group">
            <h3>{title}<span className="hint">{desc}</span></h3>
            {rows.length === 0 ? <p className="hint" style={{ margin: 0 }}>原始数据目录里没有{title}文件。</p> : (
              <div className="table-wrap"><table className="table compact">
                <thead><tr><th className="pick"><span className="sr-only">选用</span></th><th>文件</th><th>覆盖月份</th>
                  <th className="num">行数</th><th className="num">大小</th><th>状态</th>{kind === "inventory" && <th>库存快照</th>}</tr></thead>
                <tbody>{rows.map((x) => (
                  <tr key={x.name}>
                    <td className="pick"><input type="checkbox" aria-label={`选用 ${x.name}`} checked={sel[kind].includes(x.name)}
                      disabled={!x.scanned && !sel[kind].includes(x.name)} onChange={(e) => toggle(kind, x.name, e.target.checked)} /></td>
                    <td><div className="cell-main mono">{x.name}</div><div className="cell-sub">修改于 {dt(x.modified)}</div></td>
                    <td className="num nowrap">{x.months ? (x.first === x.last ? x.first : `${x.first} ~ ${x.last}`) : "—"}
                      {x.months && <div className="cell-sub">{Object.keys(x.months).length} 个月</div>}</td>
                    <td className="num">{x.rows != null ? num(x.rows) : "—"}</td>
                    <td className="num nowrap">{gb(x.size)}</td>
                    <td><FileStatus x={x} /></td>
                    {kind === "inventory" && <td><label className="check"><input type="radio" name="snapshot" checked={sel.snapshot === x.name}
                      disabled={!sel.inventory.includes(x.name)} onChange={() => setF({ ...f, files: { ...sel, snapshot: x.name } })} />
                      {x.last_date ? `截至 ${x.last_date}` : "快照"}</label></td>}
                  </tr>))}</tbody>
              </table></div>)}
          </section>);
      })}
      {others.length > 0 && <details className="hint"><summary>其他文件 {others.length} 个（训练不用）</summary>
        <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{others.map((x) => <li key={x.name} className="mono">{x.name}</li>)}</ul></details>}
      <Issues x={issues} />
    </div>
  );
}

// ---------------------------------------------------------------- 2. 时间范围
function Timeline({ f, info }) {
  const w = f.windows;
  const cov = info?.coverage || {};
  const periods = [["特征期", "s1", ym(w.feature_to) - 11, ym(w.feature_to)], ["目标期", "s2", ym(w.target_from), ym(w.target_to)]];
  if (w.validation.mode === "time" && okMonth(w.validation.from) && okMonth(w.validation.to)) periods.push(["验证期", "s3", ym(w.validation.from), ym(w.validation.to)]);
  periods.push(["测试期", "s4", ym(w.test_from), ym(w.test_to)]);
  const ms = Object.keys(cov).map(ym);
  const all = [...ms, ...periods.flatMap((p) => [p[2], p[3]])].filter((x) => Number.isFinite(x));
  if (!all.length) return null;
  const a = Math.min(...all), b = Math.max(...all), n = b - a + 1;
  const years = [];
  for (let v = a; v <= b; v++) if (v === a || (v - 1) % 12 === 0) years.push(v);
  const col = (v) => v - a + 2;
  return (
    <div className="tl" role="img" aria-label={`数据覆盖与时间范围：${periods.map((p) => `${p[0]} ${label(p[2])} 至 ${label(p[3])}`).join("，")}`}>
      <div className="tl-grid" style={{ "--n": n }}>
        <span className="tl-label" style={{ gridRow: 1 }} />
        {years.map((v, i) => {
          const end = i + 1 < years.length ? years[i + 1] : b + 1;
          return <span key={v} className="tl-year" style={{ gridColumn: `${col(v)} / ${col(end)}` }}>{Math.floor((v - 1) / 12)}</span>;
        })}
        <span className="tl-label" style={{ gridRow: 2 }}>销售数据</span>
        {Array.from({ length: n }, (_, i) => {
          const m = label(a + i), c = cov[m];
          return <span key={m} className={`tl-cell ${c ? (c.complete ? "full" : "part") : "none"}`} style={{ gridRow: 2, gridColumn: col(a + i) }}
            title={c ? `${m}：${num(c.rows)} 行${c.complete ? "" : "（不是整月）"}` : `${m}：没有数据`} />;
        })}
        {periods.map(([name, cls, p, q], i) => <Fragment key={name}>
          <span className="tl-label" style={{ gridRow: 3 + i }}>{name}</span>
          {q >= p && <span className={`tl-bar ${cls}`} style={{ gridRow: 3 + i, gridColumn: `${col(p)} / ${col(q) + 1}` }}
            title={`${name}：${label(p)} ~ ${label(q)}`}>{q - p + 1} 个月</span>}
        </Fragment>)}
      </div>
      <div className="tl-legend">
        <span><i className="tl-cell full" style={{ display: "inline-block", margin: 0 }} />整月数据</span>
        <span><i className="tl-cell part" style={{ display: "inline-block", margin: 0 }} />不是整月</span>
        <span><i className="tl-cell none" style={{ display: "inline-block", margin: 0 }} />没有数据</span>
        <span>悬停格子可看每月行数</span>
      </div>
    </div>
  );
}

function MonthInput({ value, onChange, label: l }) {
  return <input className="input" type="month" aria-label={l} value={value || ""} onChange={(e) => onChange(e.target.value)} />;
}

function WindowsStep({ f, setF, ck, onSuggest, canSuggest, issues }) {
  const w = f.windows, v = w.validation, info = ck?.info;
  const setW = (patch) => setF({ ...f, windows: { ...w, ...patch } });
  const setV = (patch) => setW({ validation: { ...v, ...patch } });
  return (
    <div className="stack-lg">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <p className="hint" style={{ margin: 0 }}>灰色格子是已选销售明细覆盖的月份；各时间段都要落在有数据的月份里。</p>
        {canSuggest && <Button onClick={onSuggest}>按最新数据排布</Button>}
      </div>
      <Timeline f={f} info={info} />
      <div className="period-grid">
        <div className="period" style={{ "--c": "var(--series-1)" }}>
          <h4>特征期</h4>
          <Field label="结束月" required hint={`${info?.feature || "—"}，固定 12 个月：线上也是用最近 12 个月的销量做特征`}>
            <MonthInput label="特征期结束月" value={w.feature_to} onChange={(x) => setW({ feature_to: x })} />
          </Field>
        </div>
        <div className="period" style={{ "--c": "var(--series-2)" }}>
          <h4>目标期（训练）</h4>
          <div className="form-row">
            <Field label="开始月" required><MonthInput label="目标期开始月" value={w.target_from} onChange={(x) => setW({ target_from: x })} /></Field>
            <Field label="结束月" required><MonthInput label="目标期结束月" value={w.target_to} onChange={(x) => setW({ target_to: x })} /></Field>
          </div>
          <p className="hint" style={{ margin: "4px 0 0" }}>模型学习这段时间的各仓销量占比；建议紧接特征期、取 12 个月。</p>
        </div>
        <div className="period" style={{ "--c": "var(--series-3)" }}>
          <h4>验证</h4>
          <div className="radio-row" role="radiogroup" aria-label="验证方式">
            <label className="check"><input type="radio" name="vmode" checked={v.mode === "random"} onChange={() => setV({ mode: "random" })} />按 SKU 随机留出</label>
            <label className="check"><input type="radio" name="vmode" checked={v.mode === "time"} onChange={() => setV({ mode: "time", from: v.from || w.test_from, to: v.to || w.test_to })} />时间外验证</label>
          </div>
          {v.mode === "random" ? (
            <Field label="留出比例" hint="这部分 SKU 不参与验证用模型的训练，只用来算误差；正式模型仍用全部样本训练">
              <div className="row" style={{ gap: 8 }}>
                <input className="input" type="number" min={5} max={50} step={5} style={{ width: 96 }} aria-label="留出比例（%）"
                  value={Math.round(v.share * 100)} onChange={(e) => setV({ share: (+e.target.value || 0) / 100 })} /><span>%</span>
              </div>
            </Field>) : <>
            <div className="form-row">
              <Field label="验证期开始月" required><MonthInput label="验证期开始月" value={v.from} onChange={(x) => setV({ from: x })} /></Field>
              <Field label="验证期结束月" required><MonthInput label="验证期结束月" value={v.to} onChange={(x) => setV({ to: x })} /></Field>
            </div>
            <p className="hint" style={{ margin: "4px 0 0" }}>用 {info?.validation_feature || "验证期之前 12 个月"} 做特征，让正式模型预测验证期的各仓占比；验证期不能与目标期重叠。</p>
          </>}
        </div>
        <div className="period" style={{ "--c": "var(--series-4)" }}>
          <h4>测试期（月度回测）</h4>
          <div className="form-row">
            <Field label="开始月" required><MonthInput label="测试期开始月" value={w.test_from} onChange={(x) => setW({ test_from: x })} /></Field>
            <Field label="结束月" required><MonthInput label="测试期结束月" value={w.test_to} onChange={(x) => setW({ test_to: x })} /></Field>
          </div>
          <p className="hint" style={{ margin: "4px 0 0" }}>新模型、生效模型、现有系统在这些月份上按实际销量比满足率；建议放在目标期之后。</p>
        </div>
      </div>
      {info && <dl className="kv kv2 kv-wide kv-derived">
        <div><dt>SKU 尺码分布</dt><dd className="num">{info.size_sku}（= 目标期）</dd></div>
        <div><dt>品类尺码分布</dt><dd className="num">截至 {info.size_until}</dd></div>
        <div><dt>现有系统对照</dt><dd>用 {info.current_system_cutoff} 及以前的库存（测试期开始前，防泄漏）</dd></div>
        <div><dt>库存快照</dt><dd className="num">{info.snapshot_date || "—"}</dd></div>
      </dl>}
      <Issues x={issues} />
    </div>
  );
}

// ---------------------------------------------------------------- 3. 训练仓口径
function PlanStep({ prep, f, setF, issues }) {
  const setRow = (name, patch) => setF({ ...f, plan: f.plan.map((r) => (r.name === name ? { ...r, ...patch } : r)) });
  return (
    <div className="stack-lg">
      <p className="hint" style={{ margin: 0 }}>模型按「口径仓」出比例，分货时再由配置里的继任仓、覆盖变更规则拆给实际发货的仓。迁仓或承接区域的新仓，销量并入它承接的老仓一起训练。</p>
      <div className="table-wrap"><table className="table compact">
        <thead><tr><th>仓</th><th>今天状态</th><th style={{ width: 240 }}>训练口径</th><th>说明</th></tr></thead>
        <tbody>{prep.plan.map((d) => {
          const r = f.plan.find((x) => x.name === d.name);
          const targets = f.plan.filter((x) => x.name !== d.name && x.mode !== "不参与").map((x) => x.name);
          return (
            <tr key={d.name}>
              <td className="cell-main nowrap">{d.name}</td>
              <td><StatusTag status={d.status} /></td>
              <td>
                <div className="row" style={{ gap: 8, flexWrap: "nowrap" }}>
                  <select className="select" style={{ width: 96 }} aria-label={`${d.name}训练口径`} value={r.mode}
                    onChange={(e) => setRow(d.name, { mode: e.target.value, into: e.target.value === "并入" ? (r.into || targets[0]) : null })}>
                    {prep.modes.map((m) => <option key={m} value={m} disabled={m === "独立" && !d.slot}>{m}{m === "独立" && !d.slot ? "（新仓暂不支持）" : ""}</option>)}
                  </select>
                  {r.mode === "并入" && <select className="select" style={{ width: 120 }} aria-label={`${d.name}并入哪个仓`} value={r.into || ""}
                    onChange={(e) => setRow(d.name, { into: e.target.value })}>
                    {targets.map((t) => <option key={t} value={t}>并入 {t}</option>)}
                  </select>}
                </div>
              </td>
              <td className="cell-sub">{r.mode === d.mode && r.into === d.into ? d.reason : "已手动调整"}</td>
            </tr>);
        })}</tbody>
      </table></div>
      <Issues x={issues} />
    </div>
  );
}

// ---------------------------------------------------------------- 4. 确认
function ConfirmStep({ prep, ds, f, setF, ck }) {
  const info = ck?.info;
  const by = Object.fromEntries(ds.files.map((x) => [x.name, x]));
  const span = (names) => {
    const xs = names.map((n) => by[n]).filter((x) => x?.first);
    if (!xs.length) return "";
    const a = xs.map((x) => x.first).sort()[0], b = xs.map((x) => x.last).sort().at(-1);
    return `（${a} ~ ${b}）`;
  };
  const v = f.windows.validation;
  const errs = ck ? STEPS.slice(0, 3).flatMap(([k, l]) => (ck.issues?.[k]?.errors || []).map((e) => `${l}：${e}`)) : [];
  const warns = ck ? STEPS.slice(0, 3).flatMap(([k, l]) => (ck.issues?.[k]?.warnings || []).map((e) => `${l}：${e}`)) : [];
  return (
    <div className="stack-lg">
      <dl className="kv kv2 kv-wide">
        <div><dt>销售明细</dt><dd>{f.files.sales.length} 个文件{span(f.files.sales)}</dd></div>
        <div><dt>库存明细</dt><dd>{f.files.inventory.length} 个文件{span(f.files.inventory)}，快照截至 {info?.snapshot_date || "—"}</dd></div>
        <div><dt>顺丰运费</dt><dd>{f.files.freight.length} 个文件{span(f.files.freight)}</dd></div>
        <div><dt>口径仓</dt><dd>{ck?.slots?.join("、") || "—"}</dd></div>
        <div><dt>特征期</dt><dd className="num">{info?.feature || "—"}</dd></div>
        <div><dt>目标期</dt><dd className="num">{info?.target || "—"}</dd></div>
        <div><dt>验证</dt><dd>{v.mode === "time" ? `时间外验证 ${info?.validation || ""}` : `按 SKU 随机留出 ${Math.round(v.share * 100)}%`}</dd></div>
        <div><dt>测试期</dt><dd className="num">{info?.test || "—"}</dd></div>
        <div><dt>回测对照</dt><dd>{ck?.baseline ? `${ck.baseline}（同一份数据）` : "不与生效模型对照（口径不同）"}；现有系统</dd></div>
      </dl>
      <section className="form-section">
        <h3>数据缓存</h3>
        {ck?.rebuild?.length ? <ul className="hint" style={{ margin: 0, paddingLeft: 18 }}>
          {ck.rebuild.map((x) => <li key={x.step}>重建「{x.label}」：{x.reason}</li>)}</ul>
          : <p className="hint" style={{ margin: 0 }}>文件和时间范围都和现有数据缓存一致，直接复用，不读原始数据。</p>}
        <label className="check"><input type="checkbox" checked={f.rebuild_data} onChange={(e) => setF({ ...f, rebuild_data: e.target.checked })} />
          全部从原始数据重新构建（约 30–40 分钟；数据内容有疑问时用）</label>
      </section>
      <Field label="备注" hint="例如：加入 11 月数据重训；奉贤迁吴江后重训">
        <input className="input" maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </Field>
      {prep.running && <Notice tone="warning" title="已有训练在进行">同一时间只能跑一个训练，请等它结束后再发起。</Notice>}
      {ds.scan.running && <Notice tone="warning" title="正在扫描数据文件">扫描结束后才能发起训练。</Notice>}
      {errs.length > 0 && <Notice tone="danger" title="需要先修改" items={errs} />}
      {warns.length > 0 && <Notice tone="warning" title="请确认" items={warns} />}
      {ck && !errs.length && <Notice tone="info" title={`预计用时约 ${ck.est_minutes} 分钟`}>
        {ck.rebuild?.length ? "先重建上面列出的数据，再训练、打包、回测。" : "训练、打包、回测。"}训练不影响线上计算，确认效果后再发布。</Notice>}
    </div>
  );
}

// ---------------------------------------------------------------- 弹窗
export default function TrainModal({ onClose, onDone }) {
  const toast = useToast();
  const [prep, setPrep] = useState(null);
  const [ds, setDs] = useState(null);
  const [error, setError] = useState("");
  const [f, setF] = useState(null);
  const [ck, setCk] = useState(null);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [scanTick, setScanTick] = useState(0);
  const seq = useRef(0);
  const bodyRef = useRef(null);

  const loadDs = () => api.modelDatasets().then((d) => { setDs(d); return d; });
  useEffect(() => {
    Promise.all([api.modelPrepare(), loadDs()]).then(([p, d]) => {
      setPrep(p);
      const df = p.defaults;
      setF({ plan: p.plan.map((r) => ({ name: r.name, mode: r.mode, into: r.into })), files: df.files,
        windows: { ...df.windows, validation: { share: 0.2, ...df.windows.validation } }, rebuild_data: false, note: "" });
      if (d.unscanned.length && !d.scan.running) api.modelScan(false).then(loadDs);
    }).catch((e) => setError(e.message));
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  // 扫描进行中每 1.5 秒刷新进度；扫描结束后重新校验
  useEffect(() => {
    if (!ds?.scan.running) return undefined;
    const t = setTimeout(() => loadDs().then((d) => { if (!d.scan.running) setScanTick((x) => x + 1); }), 1500);
    return () => clearTimeout(t);
  }, [ds]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!f) return undefined;
    const n = ++seq.current;
    const t = setTimeout(() => api.modelCheck(body(f)).then((r) => n === seq.current && setCk(r))
      .catch((e) => n === seq.current && setCk({ issues: { files: { errors: [], warnings: [] }, windows: { errors: [e.message], warnings: [] }, plan: { errors: [], warnings: [] } }, errors: [e.message], warnings: [] })), 300);
    return () => clearTimeout(t);
  }, [f, scanTick]);
  useEffect(() => { bodyRef.current?.closest(".ov-body")?.scrollTo(0, 0); }, [step]);

  const scan = async (force) => {
    try { await api.modelScan(force); await loadDs(); } catch (e) { toast(e.message, "error"); }
  };
  const applySuggest = () => {
    if (!ds?.suggest) return;
    setF({ ...f, files: ds.suggest.files, windows: { ...ds.suggest.windows, validation: { ...f.windows.validation, ...ds.suggest.windows.validation } } });
    toast("已按最新数据选好文件和时间范围，请核对");
  };
  const submit = async () => {
    setBusy(true);
    try {
      const r = await api.modelStart(body(f));
      toast("已开始训练，可在详情页查看进度");
      onDone(r.id);
    } catch (e) { toast(e.message, "error"); } finally { setBusy(false); }
  };

  const errCount = (k) => ck?.issues?.[k]?.errors?.length || 0;
  const blocked = !ck || (ck.errors?.length ?? 1) > 0 || prep?.running || ds?.scan.running;
  const last = step === STEPS.length - 1;
  const stepper = (
    <ol className="stepper">{STEPS.map(([k, l], i) => (
      <li key={k}><button type="button" aria-current={i === step ? "step" : undefined} onClick={() => setStep(i)}>
        <span className="no">{i + 1}</span><span>{l}</span>
        {k !== "confirm" && errCount(k) > 0 && <span className="problem">{errCount(k)} 个问题</span>}
      </button></li>))}</ol>);
  return (
    <Modal size="xl" title="训练新模型" onClose={onClose} head={prep && f && ds ? stepper : null} footer={<>
      <Button onClick={onClose}>取消</Button>
      {step > 0 && <Button onClick={() => setStep(step - 1)}>上一步</Button>}
      {!last ? <Button kind="primary" onClick={() => setStep(step + 1)}>下一步：{STEPS[step + 1][1]}</Button>
        : <Button kind="primary" loading={busy} disabled={blocked} onClick={submit}>开始训练</Button>}
    </>}>
      <div ref={bodyRef}>
        {error ? <LoadError error={error} /> : !prep || !f || !ds ? <SkeletonRows rows={8} cols={4} /> : <>
          {step === 0 && <FilesStep ds={ds} f={f} setF={setF} onScan={scan} onSuggest={applySuggest} issues={ck?.issues?.files} />}
          {step === 1 && <WindowsStep f={f} setF={setF} ck={ck} onSuggest={applySuggest} canSuggest={!!ds.suggest} issues={ck?.issues?.windows} />}
          {step === 2 && <PlanStep prep={prep} f={f} setF={setF} issues={ck?.issues?.plan} />}
          {step === 3 && <ConfirmStep prep={prep} ds={ds} f={f} setF={setF} ck={ck} />}
        </>}
      </div>
    </Modal>
  );
}
