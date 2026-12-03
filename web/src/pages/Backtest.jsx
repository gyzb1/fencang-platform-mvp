// 单独回测：对已有模型（初始模型 / 某次训练）选数据与月份跑月度回测；进度、记录与结果页（#/model/bt-<id>）。
import { useEffect, useRef, useState } from "react";

import { api, dt, num, pct } from "../api.js";
import { Icon } from "../components/icons.jsx";
import { Button, Field, LoadError, Modal, Notice, SkeletonRows, useToast } from "../components/ui.jsx";
import { BacktestReport } from "./BacktestReport.jsx";

const MONTH_RE = /^\d{4}-\d{2}$/;
const STATUS_TONE = { 运行中: "primary", 已完成: "success", 失败: "danger", 已取消: "" };

function secText(s) {
  if (s == null) return "—";
  return s >= 90 ? `约 ${Math.round(s / 60)} 分钟` : `约 ${Math.max(10, Math.round(s / 10) * 10)} 秒`;
}

export function BacktestModal({ modelKey, onClose, onStarted }) {
  const toast = useToast();
  const [p, setP] = useState(null);
  const [error, setError] = useState("");
  const [f, setF] = useState(null);
  const [chk, setChk] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.backtestPrepare(modelKey).then((x) => { setP(x); setF({ ...x.default, note: "", baseline: !!x.baseline?.ok }); }).catch((e) => setError(e.message));
  }, [modelKey]);
  useEffect(() => {
    if (!f?.source || !MONTH_RE.test(f.from || "") || !MONTH_RE.test(f.to || "")) { setChk(null); return undefined; }
    const t = setTimeout(() => api.backtestCheck({ model: modelKey, ...f }).then(setChk).catch((e) => setChk({ errors: [e.message], warnings: [] })), 300);
    return () => clearTimeout(t);
  }, [modelKey, f]);

  const src = p?.sources.find((s) => s.key === f?.source);
  const pick = (s) => {
    // 换数据时把月份收进新数据的范围
    const clip = (m) => (m < s.from ? s.from : m > s.to ? s.to : m);
    setF({ ...f, source: s.key, from: clip(f.from || s.from), to: clip(f.to || s.to) });
  };
  const errors = chk?.errors || [];
  const can = p && !p.busy && src?.ok && chk && errors.length === 0 && !busy;
  const start = async () => {
    setBusy(true);
    try {
      const r = await api.backtestStart({ model: modelKey, ...f });
      toast("已开始回测");
      onStarted(r.id);
      onClose();
    } catch (e) { setChk({ errors: [e.message], warnings: [] }); } finally { setBusy(false); }
  };
  return (
    <Modal wide title={p ? `执行回测 · ${p.model.version}` : "执行回测"} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button>
      <Button kind="primary" disabled={!can} loading={busy} onClick={start}>开始回测</Button>
    </>}>
      {error ? <Notice tone="danger" title="加载失败">{error}</Notice> : !p || !f ? <SkeletonRows rows={5} cols={1} /> : (
        <div className="stack-lg">
          <p className="hint" style={{ margin: 0 }}>假设每个月按该 SKU 的实际总销量下单，用这个模型拆仓，与实际销量、现有系统（近似）比较满足率。不影响线上计算。</p>
          {p.busy && <Notice tone="warning" title={`正在${p.busy}`}>同一时间只能跑一个训练或回测，等{p.busy}结束后再发起。</Notice>}
          <div className="form-section">
            <h3 className="sub-title" style={{ marginTop: 0 }}>数据</h3>
            <div className="choice-list" role="radiogroup" aria-label="回测数据">{p.sources.map((s) => (
              <label key={s.key} className={"choice" + (s.key === f.source ? " on" : "") + (s.ok ? "" : " disabled")}>
                <input type="radio" name="bt-source" disabled={!s.ok} checked={s.key === f.source} onChange={() => pick(s)} />
                <span className="grow"><span className="cell-main">{s.label}</span>
                  <span className="cell-sub">{s.ok ? `销量 ${s.from} ~ ${s.to}${s.note ? ` · ${s.note}` : ""}` : s.reason}</span></span>
              </label>))}</div>
          </div>
          <div className="form-section">
            <h3 className="sub-title" style={{ marginTop: 0 }}>回测月份</h3>
            <div className="form-row" style={{ maxWidth: 480 }}>
              <Field label="开始月" required><input className="input" type="month" aria-label="回测开始月" min={src?.from} max={src?.to}
                value={f.from || ""} onChange={(e) => setF({ ...f, from: e.target.value })} /></Field>
              <Field label="结束月" required><input className="input" type="month" aria-label="回测结束月" min={src?.from} max={src?.to}
                value={f.to || ""} onChange={(e) => setF({ ...f, to: e.target.value })} /></Field>
            </div>
            <p className="hint" style={{ margin: 0 }}>
              {src?.ok && `可选 ${src.from} ~ ${src.to}；`}模型目标期 {p.model.target_window || "—"}，建议选在它之后的月份；一次最多 {p.max_months} 个月。</p>
          </div>
          <div className="form-section">
            <h3 className="sub-title" style={{ marginTop: 0 }}>对比</h3>
            <p className="hint" style={{ margin: "0 0 8px" }}>始终与现有系统（按库存占比分货）对比。</p>
            {!p.baseline ? <p className="hint" style={{ margin: 0 }}>这就是当前生效模型，只与现有系统对比。</p> : (
              <label className={"choice" + (f.baseline ? " on" : "") + (p.baseline.ok ? "" : " disabled")}>
                <input type="checkbox" disabled={!p.baseline.ok} checked={f.baseline} onChange={(e) => setF({ ...f, baseline: e.target.checked })} />
                <span className="grow"><span className="cell-main">同时回测当前生效模型（{p.baseline.version}）作对照</span>
                  <span className="cell-sub">{p.baseline.ok ? "同一份数据、同样月份再跑一遍，三方对比；用时约翻倍" : p.baseline.reason}</span></span>
              </label>)}
          </div>
          <Field label="备注" hint="可选，例如回测目的">
            <input className="input" maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
          </Field>
          {errors.length > 0 && <Notice tone="danger" title="不能开始" items={errors} />}
          {chk?.warnings?.length > 0 && <Notice tone="warning" title="请注意" items={chk.warnings} />}
          {chk && !errors.length && <p className="hint" style={{ margin: 0 }}>预计用时 {secText(chk.est_seconds)}。开始后可以离开页面，回测在后台进行。</p>}
        </div>)}
    </Modal>
  );
}

function BacktestProgress({ b, canTrain, onCancel }) {
  const [log, setLog] = useState(null);
  const [now, setNow] = useState(Date.now());
  const pg = b.progress || {};
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (log === null) return undefined;
    const t = setInterval(() => api.backtestLog(b.id).then((r) => setLog(r.text)).catch(() => {}), 2000);
    return () => clearInterval(t);
  }, [b.id, log === null]);  // eslint-disable-line react-hooks/exhaustive-deps
  const rounds = pg.rounds || 1, n = pg.months || pg.total || 0, rnd = pg.round || 1;
  const total = (pg.total || 0) + rounds;                  // 每轮加载算一步
  const done = (pg.loaded ? rnd : rnd - 1) + (pg.done || 0);
  const ratio = pg.summarizing ? 0.98 : done / total;
  const sec = Math.max(0, Math.round((now - new Date(b.created_at)) / 1000));
  const inRound = (pg.done || 0) - (rnd - 1) * n;           // 本轮已完成的月数
  const who = rounds > 1 ? (rnd === 1 ? `本模型 · ` : `对照 ${b.options.baseline?.version} · `) : "";
  const phase = pg.summarizing ? "汇总结果…" : !pg.loaded ? `${who}加载模型与数据…` : `${who}正在计算 ${pg.current}（第 ${inRound + 1} / ${n} 个月）`;
  return (
    <section className="card">
      <header><h2>回测进行中</h2><span className="hint">{b.bt_no} · {b.options.source_label} · {b.options.from} ~ {b.options.to}{b.options.baseline && ` · 对照 ${b.options.baseline.version}`}</span>
        <div className="actions">
          <Button kind="link" onClick={() => (log === null ? api.backtestLog(b.id).then((r) => setLog(r.text)) : setLog(null))}>{log === null ? "查看日志" : "收起日志"}</Button>
          {canTrain && <Button onClick={onCancel}>取消回测</Button>}
        </div></header>
      <div className="card-body stack">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <span className="cell-main" aria-live="polite">{phase}</span>
          <span className="hint num">已用 {sec >= 60 ? `${Math.floor(sec / 60)} 分 ${sec % 60} 秒` : `${sec} 秒`}{rounds > 1 && ` · 第 ${rnd} / ${rounds} 轮`} · 已完成 {Math.min(inRound, n)} / {n} 个月</span>
        </div>
        <div className="progress" role="progressbar" aria-label="回测进度" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(ratio * 100)}>
          <span style={{ width: `${Math.max(3, ratio * 100)}%` }} /></div>
        <ol className="month-steps" aria-label={rounds > 1 ? `第 ${rnd} 轮的月份` : "月份"}>{Array.from({ length: n }, (_, i) => {
          const st = i < inRound || pg.summarizing ? "done" : i === inRound && pg.loaded ? "doing" : "";
          return <li key={i} className={st}>{monthAt(b.options.from, i)}{st === "done" ? " ✓" : ""}</li>;
        })}</ol>
        {log !== null && <pre className="log" style={{ maxHeight: 240 }}>{log || "（暂无输出）"}</pre>}
      </div>
    </section>
  );
}

function monthAt(from, i) {
  const [y, m] = from.split("-").map(Number);
  const k = y * 12 + (m - 1) + i;
  return `${Math.floor(k / 12)}-${String((k % 12) + 1).padStart(2, "0")}`;
}

// 模型页里的回测区：进行中的进度 + 回测记录；完成时通知页面刷新结果
export function BacktestSection({ modelKey, me, reloadKey, onFinished, onRunning, openOnFinish = true }) {
  const toast = useToast();
  const [rows, setRows] = useState(null);
  const [error, setError] = useState("");
  const wasRunning = useRef(false);
  const canTrain = me.perms.includes("model_train");
  const load = () => api.backtests(modelKey).then((x) => { setRows(x); setError(""); }).catch((e) => setError(e.message));
  useEffect(() => { load(); }, [modelKey, reloadKey]);  // eslint-disable-line react-hooks/exhaustive-deps
  const running = rows?.find((x) => x.status === "运行中");
  useEffect(() => { onRunning?.(!!running); }, [!!running]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (running) { wasRunning.current = true; const t = setTimeout(load, 2000); return () => clearTimeout(t); }
    if (wasRunning.current) {
      wasRunning.current = false;
      const last = rows?.[0];
      if (last?.status === "已完成") {
        toast(`回测 ${last.bt_no} 已完成`);
        if (openOnFinish) { window.location.hash = `#/model/bt-${last.id}`; return undefined; }   // 直接打开结果页
      }
      onFinished?.();
    }
    return undefined;
  }, [rows]);  // eslint-disable-line react-hooks/exhaustive-deps

  const cancel = async () => {
    if (!window.confirm(`取消回测 ${running.bt_no}？已算完的月份不会保留。`)) return;
    try { await api.backtestCancel(running.id); toast("已取消回测"); load(); } catch (e) { toast(e.message, "error"); }
  };
  const del = async (b) => {
    if (!window.confirm(`删除回测记录 ${b.bt_no}？结果和日志都会删除，不可恢复。`)) return;
    try { await api.backtestDelete(b.id); toast("已删除"); load(); onFinished?.(); } catch (e) { toast(e.message, "error"); }
  };
  const failed = rows?.[0]?.status === "失败" ? rows[0] : null;
  if (rows && rows.length === 0) return null;           // 没有记录时由页面给出「执行回测」的提示
  return <>
    {running && <BacktestProgress b={running} canTrain={canTrain} onCancel={cancel} />}
    {failed && <Notice tone="danger" title={`回测 ${failed.bt_no} 失败`}>{failed.error}<div className="hint">修正后重新执行回测；仍失败请把回测号发给管理员。</div></Notice>}
    <section className="card">
      <header><h2>回测记录</h2><span className="hint">这个模型单独执行过的回测；满足率只含现有系统可比的 SKU</span></header>
      {error ? <div className="card-body"><Notice tone="danger" title="加载失败">{error}</Notice></div>
        : !rows ? <div className="card-body"><SkeletonRows rows={3} /></div>
          : <div className="table-wrap"><table className="table">
              <thead><tr><th>回测</th><th>状态</th><th>数据</th><th>月份</th><th className="num">模型满足率</th><th className="num">生效模型</th><th className="num">现有系统</th><th className="num">发起</th><th className="ops">操作</th></tr></thead>
              <tbody>{rows.map((b) => (
                <tr key={b.id}>
                  <td>{b.status === "已完成" ? <a className="cell-main" href={`#/model/bt-${b.id}`}>{b.bt_no}</a> : <span className="cell-main">{b.bt_no}</span>}<div className="cell-sub ellipsis" title={b.note}>{b.note || "—"}</div></td>
                  <td><span className={`tag ${STATUS_TONE[b.status] ?? ""}`}>{b.status}</span>
                    {b.status === "失败" && <div className="cell-sub field-error ellipsis" title={b.error}>{b.error}</div>}</td>
                  <td className="cell-sub">{b.options.source_label}</td>
                  <td className="num nowrap">{b.options.from} ~ {b.options.to}</td>
                  <td className="num cell-main">{pct(b.overall?.model)}</td>
                  <td className="num">{b.overall?.baseline != null ? <>{pct(b.overall.baseline)}<div className="cell-sub">{b.options.baseline?.version}</div></> : "—"}</td>
                  <td className="num">{pct(b.overall?.current)}</td>
                  <td className="num">{dt(b.created_at)}<div className="cell-sub">{b.created_by}</div></td>
                  <td className="ops">
                    {b.status === "已完成" && <a className="btn link" href={`#/model/bt-${b.id}`}>查看结果</a>}
                    {b.status !== "运行中" && canTrain && <Button kind="link" className="btn link danger-text" onClick={() => del(b)}>删除</Button>}
                  </td>
                </tr>))}</tbody>
            </table></div>}
    </section>
  </>;
}

// 一次回测的结果页：评测指标 + 对比图
export function BacktestPage({ id }) {
  const [b, setB] = useState(null);
  const [error, setError] = useState("");
  const load = () => { setError(""); api.backtest(id).then(setB).catch((e) => setError(e.message)); };
  useEffect(load, [id]);  // eslint-disable-line react-hooks/exhaustive-deps
  const href = b ? (b.model.key === "initial" ? "#/model/initial" : `#/model/${b.model.key.split(":")[1]}`) : "#/model";
  const back = <a className="back" href={href}><Icon name="back" />{b ? b.model.version : "模型"}</a>;
  if (error) return <div className="page">{back}<section className="card"><LoadError error={error} onRetry={load} /></section></div>;
  if (!b) return <div className="page">{back}<section className="card"><SkeletonRows rows={8} /></section></div>;
  const rep = b.report;
  const sec = b.finished_at ? Math.round((new Date(b.finished_at) - new Date(b.created_at)) / 1000) : null;
  return (
    <div className="page">
      <div className="page-head"><div>{back}
        <div className="row"><h1>回测结果 · {b.bt_no}</h1><span className={`tag ${STATUS_TONE[b.status] ?? ""}`}>{b.status}</span></div>
        <p>{b.note || `${b.model.version} 在 ${b.options.from} ~ ${b.options.to} 的月度回测`}</p></div></div>
      <section className="card"><div className="card-body">
        <dl className="kv kv2 kv-wide">
          <div><dt>模型</dt><dd>{b.model.version}</dd></div>
          <div><dt>数据</dt><dd>{b.options.source_label}</dd></div>
          <div><dt>回测月份</dt><dd className="num">{b.options.from} ~ {b.options.to}</dd></div>
          <div><dt>对比</dt><dd>{b.options.baseline ? `当前生效模型（${b.options.baseline.version}）、现有系统` : "现有系统"}</dd></div>
          <div><dt>回测范围</dt><dd className="num">{rep?.test ? `${num(rep.test.skus)} 个 SKU、${num(rep.test.sku_months)} 个 SKU·月，实际销量 ${num(rep.test.units)} 件；可比 ${num(rep.test.comparable_sku_months)} 个 SKU·月` : "—"}</dd></div>
          <div><dt>发起</dt><dd>{dt(b.created_at)} · {b.created_by}{sec != null && <span className="hint">　用时 {sec >= 60 ? `${Math.floor(sec / 60)} 分 ${sec % 60} 秒` : `${sec} 秒`}</span>}</dd></div>
        </dl>
      </div></section>
      {b.status !== "已完成" ? <Notice tone={b.status === "失败" ? "danger" : "info"} title={`回测${b.status}`}>{b.error || "回测完成后这里显示结果。"}</Notice>
        : <BacktestReport bt={rep} modelLabel={b.model.version} baseLabel={b.options.baseline ? `生效模型 ${b.options.baseline.version}` : "生效模型"} />}
    </div>
  );
}
