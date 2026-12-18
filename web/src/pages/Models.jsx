// 模型：当前生效模型、训练记录；发起训练（按仓口径 + 时间窗口）、查看进度与回测结果、发布 / 回退；
// 对已有模型单独执行回测（Backtest.jsx）。
import { useEffect, useRef, useState } from "react";

import { api, dt, num, pct } from "../api.js";
import { Icon } from "../components/icons.jsx";
import { BasisModal, Button, Empty, Hint, LoadError, Modal, Notice, SkeletonRows, StatusTag, useToast } from "../components/ui.jsx";
import { BacktestModal, BacktestSection } from "./Backtest.jsx";
import { BacktestReport } from "./BacktestReport.jsx";
import TrainModal from "./TrainModal.jsx";

const RUN_TONE = { 运行中: "primary", 已完成: "success", 失败: "danger", 已取消: "" };
export function RunStatus({ r }) {
  return <span className="row" style={{ gap: 6 }}>
    <span className={`tag ${RUN_TONE[r.status] ?? ""}`}>{r.status}</span>
    {r.active && <span className="tag primary plain">生效中</span>}
  </span>;
}

// ---------------------------------------------------------------- 列表
function ActiveCard({ a, me, onRestore }) {
  const o = a.report?.backtest?.overall;
  return (
    <section className="card">
      <header><h2>当前生效模型</h2>
        <div className="actions">
          <a className="btn" href={a.kind === "bundle" ? `#/model/${a.run_id}` : "#/model/initial"}>查看模型信息</a>
          {a.kind === "bundle" && me.perms.includes("model_publish") && <Button onClick={onRestore}>回退到初始模型</Button>}
        </div>
      </header>
      <div className="card-body">
        <dl className="kv kv2">
          <div><dt>模型</dt><dd>{a.version}{!a.loaded && <span className="hint">（加载中）</span>}</dd></div>
          <div><dt>发布</dt><dd>{a.since ? `${dt(a.since)} · ${a.by}` : "上线时的初始模型（V4 训练）"}</dd></div>
          <div><dt>口径仓<Hint text="模型训练、回测、分货时按哪几个仓来算。" /></dt><dd>{(a.slots || []).join("、")}</dd></div>
          {a.report && <div><dt>训练数据</dt><dd className="num">{a.report.data_from} ~ {a.report.data_to}</dd></div>}
          {o && <div><dt>回测满足率<Hint text="货分得准不准的打分，满分 100%。越高越准：90% 以上算好，80% 以下要查。" /></dt><dd><b className="num">{pct(o.model)}</b><span className="hint">　现有系统 {pct(o.current)}</span></dd></div>}
        </dl>
      </div>
    </section>
  );
}

export default function Models({ me }) {
  const toast = useToast();
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const [training, setTraining] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const load = async () => {
    setError("");
    try { setD(await api.models()); } catch (e) { setError(e.message); }
  };
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!d?.running) return undefined;
    const t = setTimeout(load, 5000);
    return () => clearTimeout(t);
  }, [d]);  // eslint-disable-line react-hooks/exhaustive-deps

  const canTrain = me.perms.includes("model_train");
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>模型</h1>
          <p>训练新模型、用历史月份回测验证，确认效果后发布为线上生效模型；发布前不影响线上计算。</p>
        </div>
        {canTrain && <div className="actions"><Button kind="primary" disabled={d?.running || d?.backtest_running} title={d?.running ? "已有训练在进行" : d?.backtest_running ? "正在回测，回测结束后再训练" : undefined}
          onClick={() => setTraining(true)}><Icon name="model" />训练新模型</Button></div>}
      </div>

      {error ? <section className="card"><LoadError error={error} onRetry={load} /></section> : !d ? <section className="card"><SkeletonRows rows={6} /></section> : <>
        <ActiveCard a={d.active} me={me} onRestore={() => setRestoring(true)} />
        <section className="card">
          <header><h2>训练记录</h2><span className="hint">满足率<Hint text="货分得准不准的打分，满分 100%。越高越准：90% 以上算好，80% 以下要查。公式：1 − Σ|分配−实际| ÷ 实际 ÷ 2。" /></span></header>
          {d.runs.length === 0 ? <Empty title="还没有训练记录" desc={canTrain ? "点「训练新模型」发起第一次训练。复用现有数据缓存约 10 分钟。" : "有训练权限的同事发起训练后会显示在这里。"} /> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>训练</th><th>状态</th><th>口径仓<Hint text="模型训练、回测、分货时按哪几个仓来算。" /></th><th>时间范围（特征 → 目标，测试）</th>
                <th className="num">训练样本</th><th className="num">新模型</th><th className="num">对照模型<Hint text="用来对比的另一个模型，一般是当时的生效模型。" /></th><th className="num">现有系统<Hint text="老办法：按库存占比分货，不是模型。" /></th><th className="num">发起</th><th className="ops">操作</th></tr></thead>
              <tbody>{d.runs.map((r) => {
                const s = r.summary;
                const cur = r.progress.steps.find((x) => x.status === "进行中");
                return (
                  <tr key={r.id}>
                    <td><a href={`#/model/${r.id}`} className="cell-main">{r.run_no}</a><div className="cell-sub ellipsis" title={r.note}>{r.note || "—"}</div></td>
                    <td><RunStatus r={r} />{cur && <div className="cell-sub">{cur.label}…</div>}
                      {r.status === "失败" && <div className="cell-sub field-error ellipsis" title={r.error}>{r.error}</div>}</td>
                    <td className="cell-sub" style={{ maxWidth: 220 }}>{r.slots.join("、")}</td>
                    <td className="cell-sub nowrap">{r.window_text || "—"}</td>
                    <td className="num">{num(s?.samples)}</td>
                    <td className="num cell-main">{pct(s?.model)}</td>
                    <td className="num">{s?.baseline != null ? <>{pct(s.baseline)}<div className="cell-sub">{r.baseline}</div></> : "—"}</td>
                    <td className="num">{pct(s?.current)}</td>
                    <td className="num">{dt(r.created_at)}<div className="cell-sub">{r.created_by}</div></td>
                    <td className="ops"><a className="btn link" href={`#/model/${r.id}`}>详情</a></td>
                  </tr>);
              })}</tbody>
            </table></div>)}
        </section>
      </>}
      {training && <TrainModal onClose={() => setTraining(false)} onDone={(id) => { window.location.hash = `#/model/${id}`; }} />}
      {restoring && <BasisModal title="回退到初始模型" confirmText="回退到初始模型" danger
        desc="之后的新计算改用 V4 初始模型；正在计算的单不受影响。训练记录保留，可随时再发布回来。"
        onClose={() => setRestoring(false)} onConfirm={async (basis) => { await api.modelRestore(basis); toast("已回退到初始模型"); load(); }} />}
    </div>
  );
}

// ---------------------------------------------------------------- 详情
// 模型当时的信息：数据范围与时间窗口、数据量、特征与重要性
function rebuildText(o) {
  if (o.rebuild_steps) return o.rebuild_steps.length ? `重建 ${o.rebuild_steps.map((s) => STEP_NAME[s] || s).join("、")}` : "复用数据缓存";
  return o.need_rebuild ? "从原始数据重建" : "复用数据缓存";        // 旧记录
}
const STEP_NAME = { sales: "月度销量", size: "尺码分布", inventory: "库存", logistics: "物流与地区需求" };

// "YYYY-MM" / "YYYY-MM-DD" → 月份序号，供时间轴定位用
function ymToMonths(s) {
  if (!s) return null;
  const m = String(s).match(/(\d{4})-(\d{2})/);
  return m ? Number(m[1]) * 12 + Number(m[2]) : null;
}
// 计算特征期 → 目标期在一条时间轴上的相对位置（时间轴 = 特征期起点 ~ 目标期终点）
function windowAxis(fw, tw) {
  const s0 = ymToMonths((fw || "").split("~")[0]);
  const s1 = ymToMonths((fw || "").split("~")[1] || (fw || "").split("~")[0]);
  const t0 = ymToMonths((tw || "").split("~")[0]);
  const t1 = ymToMonths((tw || "").split("~")[1] || (tw || "").split("~")[0]);
  if (s0 == null || s1 == null || t0 == null || t1 == null || t1 <= s0) return null;
  const span = t1 - s0;
  return {
    fwWidth: Math.max(2, ((s1 - s0) / span) * 100),
    twLeft: ((t0 - s0) / span) * 100,
    twWidth: Math.max(2, ((t1 - t0) / span) * 100),
    axisFrom: (fw || "").split("~")[0].trim(),
    axisTo: ((tw || "").split("~")[1] || (tw || "").split("~")[0]).trim(),
  };
}
// 把样本规则长句拆成标签：去 SKU 后缀、按顿号/逗号切、去「且」前缀和括号注释
function splitSampleRule(rule) {
  if (!rule) return [];
  const s = String(rule).replace(/\s*(?:的)?\s*SKU\s*$/i, "").trim();
  return s.split(/[、，]/)
    .map((p) => p.replace(/^且/, "").replace(/[（(][^）)]*[）)]/g, "").trim())
    .filter(Boolean);
}

export function ModelInfo({ train, features, dataFrom, dataTo, test, dataFiles, derived }) {
  const fw = train.feature_window || (train.feature_year && `${train.feature_year}-01 ~ ${train.feature_year}-12`);
  const tw = train.target_window || (train.target_year && `${train.target_year}-01 ~ ${train.target_year}-12`);
  const maxImp = Math.max(...features.map((f) => f.importance || 0), 1e-9);
  const sorted = [...features].sort((a, b) => (b.importance || 0) - (a.importance || 0));
  const axis = windowAxis(fw, tw);
  const sampleTags = splitSampleRule(train.sample_rule);
  const hasAxis = !!axis;
  return (
    <section className="card">
      <header><h2>模型信息</h2></header>
      <div className="card-body stack-lg">
        <div>
          <h3 className="sub-title" style={{ marginTop: 0 }}>训练信息</h3>
          {hasAxis ? (
            <div className="train-tl">
              <div className="tl-axis" />
              <div className="tl-node" style={{ left: "0%", width: `${axis.fwWidth}%` }}>
                <span className="tl-name">特征期</span>
                <span className="tl-date">{fw}</span>
              </div>
              <svg className="tl-arrow" style={{ left: `${(axis.fwWidth + axis.twLeft) / 2}%` }} width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                <path d="M3 10 H14 M10 6 L14 10 L10 14" stroke="currentColor" strokeWidth="2.2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <div className="tl-node" style={{ left: `${axis.twLeft}%`, width: `${axis.twWidth}%` }}>
                <span className="tl-name">目标期</span>
                <span className="tl-date">{tw}</span>
              </div>
              <div className="tl-base">销量数据（底料）{dataFrom} ~ {dataTo}</div>
              <div className="tl-ticks"><span>{axis.axisFrom}</span><span>{axis.axisTo}</span></div>
            </div>
          ) : (
            <dl className="kv kv2 kv-wide">
              <div><dt>特征期</dt><dd className="num">{fw || "—"}</dd></div>
              <div><dt>目标期</dt><dd className="num">{tw || "—"}</dd></div>
              <div><dt>销量数据</dt><dd className="num">{dataFrom} ~ {dataTo}</dd></div>
            </dl>
          )}
          <div className="train-samples">
            <span className="tl-label">样本规则</span>
            {sampleTags.length ? sampleTags.map((t) => <span key={t} className="tl-chip">{t}</span>) : <span className="hint">{train.sample_rule || "—"}</span>}
          </div>
          {(derived || dataFiles) && (
            <dl className="kv kv2" style={{ marginTop: "var(--space-3)" }}>
              {derived && <div><dt>尺码分布</dt><dd className="num">SKU 级 {derived.size_sku}，品类级截至 {derived.size_until}</dd></div>}
              {derived && <div><dt>现有系统对照</dt><dd className="num">库存截至 {derived.current_system_cutoff}</dd></div>}
              {dataFiles && <div style={{ gridColumn: "1 / -1" }}><dt>数据文件</dt><dd className="cell-sub">
                销售明细 {dataFiles.sales.join("、")}；库存明细 {dataFiles.inventory.join("、") || "—"}（快照 {dataFiles.snapshot}）；顺丰运费 {dataFiles.freight.join("、")}</dd></div>}
            </dl>
          )}
        </div>
        <div>
          <h3 className="sub-title" style={{ marginTop: 0 }}>规模</h3>
          <div className="stats in-card">
            <div className="stat"><span className="label">训练数据量</span><span className="value num">{num(train.samples)}<small>个 SKU</small></span>
              <span className="sub">特征期 → 目标期的全部样本</span></div>
            <div className="stat"><span className="label">测试数据量（回测）</span>
              {test ? <><span className="value num">{num(test.sku_months)}<small>个 SKU·月</small></span>
                <span className="sub">{num(test.skus)} 个 SKU，实际销量 {num(test.units)} 件；可比 {num(test.comparable_sku_months)} 个 SKU·月</span></>
                : <><span className="value muted">—</span><span className="sub">还没有回测记录</span></>}</div>
          </div>
        </div>
        <div>
          <h3 className="sub-title" style={{ marginTop: 0 }}>特征与重要性</h3>
          <p className="hint" style={{ margin: "0 0 8px" }}>重要性来源：{train.importance_source || "—"}；按重要性从高到低</p>
          <div className="table-wrap"><table className="table compact">
            <thead><tr><th>特征</th><th>说明</th><th style={{ width: 200 }}>重要性</th></tr></thead>
            <tbody>{sorted.map((f) => (
              <tr key={f.code}>
                <td className="cell-main nowrap">{f.name}</td><td className="cell-sub">{f.desc}</td>
                <td>{f.importance == null ? "—" : <div className="bar-cell">
                  <div className="barlist-track"><span className="barlist-fill" style={{ width: `${(f.importance / maxImp) * 100}%` }} /></div>
                  <span className="num" style={{ textAlign: "right" }}>{(f.importance * 100).toFixed(1)}%</span></div>}</td>
              </tr>))}</tbody>
          </table></div>
        </div>
      </div>
    </section>
  );
}

// V4 初始模型：没有训练记录，信息取自 V4 产物；回测取最近一次单独回测，没有时取以它为对照的训练
export function InitialModel({ me }) {
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const [running, setRunning] = useState(false);
  const [started, setStarted] = useState(0);
  const [btRunning, setBtRunning] = useState(false);
  const [tab, setTab] = useState("report");   // report | info | records
  const load = () => { setError(""); api.modelInitial().then(setD).catch((e) => setError(e.message)); };
  useEffect(load, []);
  const back = <a className="back" href="#/model"><Icon name="back" />模型</a>;
  if (error) return <div className="page">{back}<section className="card"><LoadError error={error} onRetry={load} /></section></div>;
  if (!d) return <div className="page">{back}<section className="card"><SkeletonRows rows={8} /></section></div>;
  const bt = d.backtest;
  const canTrain = me.perms.includes("model_train");
  return (
    <div className="page">
      <div className="page-head"><div>{back}
        <div className="row"><h1>{d.version}</h1>{d.active && <span className="tag primary plain">生效中</span>}{d.train?.trained_at && <span className="hint">训练于 {d.train.trained_at}</span>}</div>
        <p>上线时的初始模型，由 V4 离线训练；口径仓 {d.slots.join("、")}</p></div>
        {canTrain && <div className="actions"><Button kind="primary" onClick={() => setRunning(true)}>执行回测</Button></div>}
      </div>
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "report"} onClick={() => setTab("report")}>回测效果</button>
        <button role="tab" aria-selected={tab === "info"} onClick={() => setTab("info")}>模型信息</button>
        <button role="tab" aria-selected={tab === "records"} onClick={() => setTab("records")}>回测记录</button>
      </div>
      {tab === "report" && (bt ? <>
        <p className="hint" style={{ margin: 0 }}>最近一次回测：{bt.from_backtest
          ? <>{bt.from_backtest} · {bt.source_label}</>
          : <>训练 <a href={`#/model/${bt.from_run_id}`}>{bt.from_run}</a> 用同一份数据回测了初始模型</>} · {bt.months?.replace(":", " ~ ")}</p>
        <BacktestReport bt={bt} modelLabel="初始模型" />
      </> : !btRunning && <Notice tone="info" title="还没有回测记录">{canTrain ? "点右上角「执行回测」，选数据和月份后开始，约 1~3 分钟。" : "有训练权限的同事执行回测后，结果显示在这里。"}</Notice>)}
      {tab === "info" && <ModelInfo train={d.train} features={d.features} dataFrom={d.data_from} dataTo={d.data_to} test={bt?.test} />}
      {tab === "records" && (bt || btRunning
        ? <BacktestSection modelKey="initial" me={me} reloadKey={started} onFinished={load} onRunning={setBtRunning} />
        : <Notice tone="info" title="还没有回测记录">{canTrain ? "点右上角「执行回测」，选数据和月份后开始，约 1~3 分钟。" : "有训练权限的同事执行回测后，结果显示在这里。"}</Notice>)}
      {running && <BacktestModal modelKey="initial" onClose={() => setRunning(false)} onStarted={() => { setStarted((x) => x + 1); setTab("records"); }} />}
    </div>
  );
}

function LogModal({ run, step, onClose }) {
  const [text, setText] = useState(null);
  useEffect(() => { api.modelLog(run.id, step?.step).then((r) => setText(r.text)).catch((e) => setText(e.message)); }, [run.id, step]);
  return (
    <Modal wide title={`运行日志 · ${step ? step.label : "全部"}`} onClose={onClose} footer={<Button onClick={onClose}>关闭</Button>}>
      {text == null ? <SkeletonRows rows={6} cols={1} /> : <pre className="log">{text || "（暂无输出）"}</pre>}
    </Modal>
  );
}

function elapsed(s) {
  if (s.elapsed_sec != null) return s.elapsed_sec >= 60 ? `${(s.elapsed_sec / 60).toFixed(1)} 分钟` : `${Math.round(s.elapsed_sec)} 秒`;
  if (s.started) return `已 ${Math.max(1, Math.round((Date.now() - new Date(s.started)) / 60000))} 分钟`;
  return "";
}

export function ModelDetail({ id, me }) {
  const toast = useToast();
  const [r, setR] = useState(null);
  const [error, setError] = useState("");
  const [log, setLog] = useState(undefined);
  const [confirm, setConfirm] = useState(null);
  const [btOpen, setBtOpen] = useState(false);
  const [btStarted, setBtStarted] = useState(0);
  const [tab, setTab] = useState("report");   // report | info | records
  const load = async () => {
    setError("");
    try { setR(await api.modelRun(id)); } catch (e) { setError(e.message); }
  };
  useEffect(() => { load(); }, [id]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (r?.status !== "运行中") return undefined;
    const t = setTimeout(load, 5000);
    return () => clearTimeout(t);
  }, [r]);  // eslint-disable-line react-hooks/exhaustive-deps

  const back = <a className="back" href="#/model"><Icon name="back" />模型</a>;
  if (error) return <div className="page">{back}<section className="card"><LoadError error={error} onRetry={load} /></section></div>;
  if (!r) return <div className="page">{back}<section className="card"><SkeletonRows rows={8} /></section></div>;
  const rep = r.report;
  const o = rep?.backtest?.overall;
  const hasBase = o?.baseline != null;
  const canTrain = me.perms.includes("model_train"), canPublish = me.perms.includes("model_publish");
  const o2 = r.options || {};
  return (
    <div className="page">
      <div className="page-head">
        <div>
          {back}
          <div className="row"><h1>{r.run_no}</h1><RunStatus r={r} />{rep?.train?.trained_at && <span className="hint">训练于 {rep.train.trained_at}</span>}</div>
          <p>{r.note || r.window_text}</p>
        </div>
        <div className="actions">
          {r.status === "运行中" && canTrain && <Button onClick={() => setConfirm("cancel")}>取消训练</Button>}
          {r.status !== "运行中" && !r.published_at && canTrain && <Button kind="link" onClick={() => setConfirm("delete")}>删除</Button>}
          {r.status === "已完成" && canTrain && <Button kind={r.active ? "primary" : undefined} onClick={() => setBtOpen(true)}>执行回测</Button>}
          {r.status === "已完成" && !r.active && canPublish && <Button kind="primary" onClick={() => setConfirm("publish")}>发布为生效模型</Button>}
        </div>
      </div>

      {r.status === "运行中" && <Notice tone="info" title="正在训练">页面每 5 秒自动刷新。离开页面不影响训练。</Notice>}
      {r.status === "失败" && <Notice tone="danger" title="训练失败">{r.error}<div className="hint">点下方失败步骤的「日志」查看原因；修复后重新发起训练。</div></Notice>}
      {r.active && <Notice tone="info">这是当前生效模型，{dt(r.published_at)} 由 {r.published_by} 发布。</Notice>}

      <div className="grid-2-1">
        <section className="card">
          <header><h2>训练设置</h2></header>
          <div className="card-body stack-lg">
            <dl className="kv kv2 kv-wide">
              <div><dt>发起</dt><dd>{dt(r.created_at)} · {r.created_by}</dd></div>
              <div><dt>完成</dt><dd>{dt(r.finished_at)}</dd></div>
              <div><dt>时间范围</dt><dd>{r.window_text || "—"}</dd></div>
              <div><dt>数据缓存</dt><dd>{rebuildText(o2)}{rep && `（销量 ${rep.data_from} ~ ${rep.data_to}）`}</dd></div>
              <div><dt>对照模型</dt><dd>{r.baseline || "不对照（口径不同）"}</dd></div>
              {r.published_at && <div><dt>发布</dt><dd>{dt(r.published_at)} · {r.published_by}</dd></div>}
            </dl>
            <div className="table-wrap"><table className="table compact">
              <thead><tr><th>仓</th><th>训练时状态</th><th>训练口径</th><th>说明</th></tr></thead>
              <tbody>{r.plan.map((p) => (
                <tr key={p.name}><td className="cell-main">{p.name}</td><td><StatusTag status={p.status} /></td>
                  <td className="nowrap">{p.mode === "并入" ? `并入 ${p.into}` : p.mode}</td><td className="cell-sub">{p.reason}</td></tr>))}</tbody>
            </table></div>
          </div>
        </section>
        <section className="card">
          <header><h2>进度</h2><div className="actions"><Button kind="link" onClick={() => setLog(null)}>全部日志</Button></div></header>
          <div className="card-body">
            <ul className="status-list">{r.progress.steps.length === 0 ? <li className="hint">准备中…</li> : r.progress.steps.map((s) => (
              <li key={s.step}>
                <span>{s.label}</span>
                <span className="row" style={{ gap: 8 }}>
                  <span className="hint num">{elapsed(s)}</span>
                  <span className={`tag ${{ 完成: "success", 失败: "danger", 进行中: "primary" }[s.status] || ""}`}>{s.status}</span>
                  {s.status !== "等待" && <Button kind="link" onClick={() => setLog(s)}>日志</Button>}
                </span>
              </li>))}</ul>
          </div>
        </section>
      </div>

      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "report"} onClick={() => setTab("report")}>回测效果</button>
        <button role="tab" aria-selected={tab === "info"} onClick={() => setTab("info")}>模型信息</button>
        <button role="tab" aria-selected={tab === "records"} onClick={() => setTab("records")}>回测记录</button>
      </div>
      {tab === "report" && (rep ? <>
        <h2 className="section-title">训练时的回测<span className="hint">　{rep.backtest_months?.replace(":", " ~ ")}，与{hasBase ? `当时的生效模型（${r.baseline}）、` : ""}现有系统对比</span></h2>
        <BacktestReport bt={rep.backtest} modelLabel="新模型" baseLabel={`生效模型 ${r.baseline || ""}`.trim()} slots={rep.slots} />
      </> : <Notice tone="info" title="训练完成后才有回测结果">{r.status === "运行中" ? "训练完成后会自动回测，结果显示在这里。" : "这次训练没有回测结果。"}</Notice>)}
      {tab === "info" && (rep?.features ? <ModelInfo train={rep.train} features={rep.features} dataFrom={rep.data_from} dataTo={rep.data_to}
        test={rep.test} dataFiles={rep.data_files} derived={rep.derived} /> : <Notice tone="info" title="训练完成后才有模型信息" />)}
      {tab === "records" && (r.status === "已完成"
        ? <BacktestSection modelKey={`run:${r.id}`} me={me} reloadKey={btStarted} />
        : <Notice tone="info" title="训练完成后才能执行回测" />)}

      {log !== undefined && <LogModal run={r} step={log} onClose={() => setLog(undefined)} />}
      {btOpen && <BacktestModal modelKey={`run:${r.id}`} onClose={() => setBtOpen(false)} onStarted={() => { setBtStarted((x) => x + 1); setTab("records"); }} />}
      {confirm === "publish" && <BasisModal title={`发布 ${r.run_no} 为生效模型`} confirmText="发布模型"
        desc="发布后新的计算立即改用这个模型（加载约 15 秒）；正在计算的单不受影响。可随时发布其他训练或回退到初始模型。"
        impact={o && <Notice tone={hasBase && o.model < o.baseline ? "warning" : "info"} title={hasBase && o.model < o.baseline ? "新模型回测满足率低于生效模型" : "回测结果"}>
          新模型 {pct(o.model)}{hasBase && `，生效模型 ${pct(o.baseline)}`}，现有系统 {pct(o.current)}。</Notice>}
        onClose={() => setConfirm(null)} onConfirm={async (basis) => { await api.modelPublish(r.id, basis); toast("已发布，新计算将使用该模型"); load(); }} />}
      {confirm === "cancel" && <BasisModal title="取消训练" confirmText="取消训练" danger desc="停止正在运行的步骤；已重建的数据缓存需要下次重新构建。"
        onClose={() => setConfirm(null)} onConfirm={async () => { await api.modelCancel(r.id); toast("已取消"); load(); }} />}
      {confirm === "delete" && <BasisModal title={`删除训练 ${r.run_no}`} confirmText="删除训练记录" danger desc="删除这次训练的记录、日志和产物包，不可恢复。"
        onClose={() => setConfirm(null)} onConfirm={async () => { await api.modelDelete(r.id); toast("已删除"); window.location.hash = "#/model"; }} />}
    </div>
  );
}
