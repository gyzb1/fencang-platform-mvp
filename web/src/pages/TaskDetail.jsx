// 计算详情：任务信息、各仓分配、逐批明细、与现有系统的差异、提示与自检。
import { useEffect, useMemo, useState } from "react";

import { api, dt, num, pct } from "../api.js";
import { BarList, PairBars } from "../components/charts.jsx";
import { Icon } from "../components/icons.jsx";
import { Empty, LoadError, Notice, SkeletonRows } from "../components/ui.jsx";
import { TaskStatus } from "./Tasks.jsx";

function Info({ t }) {
  const o = t.options || {};
  const items = [
    ["来源", t.source], ["文件", t.filename], ["订单", t.order_nos.join("、") || "—"], ["操作人", t.created_by],
    ["提交时间", dt(t.created_at)], ["完成时间", dt(t.finished_at)],
    ["配置版本", /^\d+$/.test(t.config_version) ? `版本 ${t.config_version}` : t.config_version], ["模型", t.model_version || "—"],
    ["供应商直发", (o.supplier_force_keys || []).length ? o.supplier_force_keys.join("、") : "未启用"],
    ["扣减库存", o.use_inventory ? "是" : "否"],
  ];
  return (
    <dl className="kv kv2">{items.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
  );
}

function ResultTab({ t }) {
  const r = t.result;
  const whs = r.summary.map((x) => x["仓"]);
  const [q, setQ] = useState("");
  const rows = (r.sku_summary || []).filter((b) => !q || `${b.SKU}${b["订单编号"]}${b["大类"]}${b["中类"]}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="stack-lg">
      <div className="grid-2-1">
        <section className="card">
          <header><h2>各仓分配件数</h2></header>
          <div className="card-body"><BarList items={r.summary.map((x) => ({ name: x["仓"], value: x["合计"] }))} /></div>
        </section>
        <section className="card">
          <header><h2>大类</h2></header>
          <div className="card-body"><BarList items={Object.entries(t.stats.dalei || {}).map(([k, v]) => ({ name: k, value: v }))} /></div>
        </section>
      </div>
      <section className="card">
        <header><h2>逐批明细</h2><span className="hint">一批 = 订单 × 款 × 交期</span>
          <div className="actions"><input className="input" style={{ width: 220, height: 32 }} placeholder="搜索 SKU / 订单 / 品类" value={q} onChange={(e) => setQ(e.target.value)} aria-label="搜索批次" /></div>
        </header>
        <div className="table-wrap" style={{ maxHeight: 560 }}><table className="table compact">
          <thead><tr><th>SKU</th><th>订单</th><th className="num">交期</th><th>品类</th><th>新老</th><th>说明</th>
            {whs.map((w) => <th key={w} className="wh-col">{w}</th>)}<th className="wh-col">合计</th></tr></thead>
          <tbody>{rows.map((b, i) => {
            const tot = whs.reduce((a, w) => a + (b[w] || 0), 0);
            return (
              <tr key={i}>
                <td className="cell-main nowrap">{b.SKU}</td><td className="nowrap">{b["订单编号"]}</td>
                <td className="num">{b["确认交期"]}</td><td className="nowrap">{b["大类"]} / {b["中类"]}</td>
                <td>{b["新老"]}</td>
                <td className="cell-sub">{[b["比例来源"] && `兜底比例（${b["比例来源"]}）`, b["强制入仓"] && `直发 ${b["强制入仓"]}`, b["仓合并"] && `合并 ${b["仓合并"]}`].filter(Boolean).join("；") || ""}</td>
                {whs.map((w) => <td key={w} className={`wh-col num${b[w] ? "" : " muted"}`}>{b[w] ? num(b[w]) : "0"}</td>)}
                <td className="wh-col num cell-main">{num(tot)}</td>
              </tr>);
          })}</tbody>
        </table></div>
      </section>
    </div>
  );
}

function CompareTab({ id }) {
  const [c, setC] = useState(null);
  const [error, setError] = useState("");
  const [onlyDiff, setOnlyDiff] = useState(true);
  const load = () => { setError(""); api.taskCompare(id).then(setC).catch((e) => setError(e.message)); };
  useEffect(load, [id]);
  if (error) return <section className="card"><LoadError error={error} onRetry={load} /></section>;
  if (!c) return <section className="card"><SkeletonRows rows={6} /></section>;
  const whs = c.warehouses;
  const batches = onlyDiff ? c.batches.filter((b) => b["差异件数"] > 0) : c.batches;
  return (
    <div className="stack-lg">
      <Notice tone="info">{c.note}</Notice>
      <div className="stats">
        <div className="stat"><span className="label">可比较件数</span><span className="value num">{num(c.comparable_units)}</span>
          <span className="sub">占本单 {pct(c.total_units ? c.comparable_units / c.total_units : null)}</span></div>
        <div className="stat"><span className="label">分到不同仓的件数</span><span className="value num">{num(c.moved_units)}</span>
          <span className="sub">占可比较件数 {pct(c.moved_rate)}</span></div>
        <div className="stat"><span className="label">新款（无法比较）</span><span className="value num">{num(c.skipped_new_units)}</span>
          <span className="sub">2025 年没有库存记录</span></div>
        <div className="stat"><span className="label">供应商直发（不比较）</span><span className="value num">{num(c.skipped_forced_units)}</span></div>
      </div>
      <section className="card">
        <header><h2>各仓件数：模型 vs 原分法</h2><span className="hint">只含可比较的批次</span></header>
        <div className="card-body">
          <PairBars rows={whs.map((w) => ({ name: w, a: c.model[w], b: c.current[w] }))} labels={["模型", "原分法（按库存占比）"]} />
        </div>
      </section>
      <section className="card">
        <header><h2>逐批差异</h2><span className="hint">按差异件数从大到小</span>
          <div className="actions"><label className="check"><input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} />只看有差异的批次</label></div>
        </header>
        {batches.length === 0 ? <Empty title="没有差异" /> : (
          <div className="table-wrap" style={{ maxHeight: 560 }}><table className="table compact">
            <thead><tr><th>SKU</th><th className="num">交期</th><th>大类</th><th className="num">件数</th><th className="num">差异件数</th>
              {whs.map((w) => <th key={w} className="wh-col" title="模型 / 原分法">{w}<div className="cell-sub">模型 / 原分法</div></th>)}</tr></thead>
            <tbody>{batches.map((b, i) => (
              <tr key={i}>
                <td className="cell-main nowrap">{b.SKU}</td><td className="num">{b["确认交期"]}</td><td>{b["大类"]}</td>
                <td className="num">{num(b["件数"])}</td><td className="num cell-main">{num(b["差异件数"])}</td>
                {whs.map((w) => {
                  const a = b["模型"][w], x = b["现有系统"][w];
                  return <td key={w} className={`cmp-cell${a !== x ? " diff" : ""}`}>{num(a)} <span className="b">/ {num(x)}</span></td>;
                })}
              </tr>))}</tbody>
          </table></div>)}
      </section>
    </div>
  );
}

function ChecksTab({ t }) {
  const ck = t.result.checks || {};
  const items = [["款合计守恒", ck.sku_match], ["收货去向守恒", ck.wh_match], ["尺码守恒", ck.size_match]];
  return (
    <div className="stack-lg">
      <section className="card">
        <header><h2>守恒自检</h2><span className="hint">订单汇总与 SCCP 明细逐项核对</span></header>
        <div className="card-body"><ul className="status-list">{items.map(([k, v]) => (
          <li key={k}><span>{k}</span>{v === false ? <span className="tag danger">不一致</span> : <span className="tag success">一致</span>}</li>))}</ul></div>
      </section>
      <section className="card">
        <header><h2>计算提示</h2><span className="hint">{(t.result.warnings || []).length} 条</span></header>
        {(t.result.warnings || []).length === 0 ? <Empty title="没有提示" /> :
          <div className="card-body"><ul className="stack" style={{ margin: 0, paddingLeft: 18 }}>{t.result.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></div>}
      </section>
    </div>
  );
}

export default function TaskDetail({ id, me }) {
  const [t, setT] = useState(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState("result");
  const load = async () => {
    setError("");
    try { setT(await api.task(id)); } catch (e) { setError(e.message); }
  };
  useEffect(() => { load(); }, [id]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (t?.status !== "计算中") return undefined;
    const x = setTimeout(load, 2000);
    return () => clearTimeout(x);
  }, [t]);  // eslint-disable-line react-hooks/exhaustive-deps
  const tabs = useMemo(() => [["result", "分仓结果"], ...(me.perms.includes("task_compare") ? [["compare", "模型 vs 原分法"]] : []), ["checks", "提示与自检"]], [me]);

  const back = <a className="back" href="#/tasks"><Icon name="back" />计算记录</a>;
  if (error) return <div className="page">{back}<section className="card"><LoadError error={error} onRetry={load} /></section></div>;
  if (!t) return <div className="page">{back}<section className="card"><SkeletonRows rows={8} /></section></div>;
  const s = t.stats || {};
  return (
    <div className="page">
      <div className="page-head">
        <div>
          {back}
          <div className="row"><h1>{t.task_no}</h1><TaskStatus status={t.status} /></div>
          <p>{t.order_nos.join("、") || t.filename}</p>
        </div>
        {t.status === "已完成" && <div className="actions"><a className="btn primary" href={api.downloadUrl(t.id)}><Icon name="download" />下载结果</a></div>}
      </div>

      {t.status === "计算中" && <Notice tone="info" title="正在计算">页面每 2 秒自动刷新。第一单需要加载模型，约 30 秒。</Notice>}
      {t.status === "失败" && <Notice tone="danger" title="计算失败">{t.error}<div className="hint">检查上传表格式后重新上传；仍失败请把任务号发给管理员。</div></Notice>}

      <section className="card">
        <header><h2>任务信息</h2></header>
        <div className="card-body"><Info t={t} /></div>
      </section>

      {t.status === "已完成" && (s.ratio_fallback_batches > 0 || s.degraded_batches > 0) &&
        <Notice tone="warning" title="部分批次没有用模型比例">
          {[s.ratio_fallback_batches > 0 && `${num(s.ratio_fallback_batches)} 个批次在「切换为兜底比例」期间计算，用的是近 12 个月销售占比`,
            s.degraded_batches > 0 && `${num(s.degraded_batches)} 个批次模型出错，已自动降级为兜底比例，原因见「提示与自检」`].filter(Boolean).join("；")}。
          规则（迁仓、覆盖变更、应急暂停、起分量）照常生效；模型恢复后可重新上传计算。
        </Notice>}

      {t.status === "已完成" && <>
        <div className="stats">
          <div className="stat"><span className="label">分仓件数</span><span className="value num">{num(s.units)}</span><span className="sub">{num(s.batches)} 个批次</span></div>
          <div className="stat"><span className="label">SKU</span><span className="value num">{num(s.skus)}</span><span className="sub">新款 {num(s.new_skus)} · 老款 {num(s.old_skus)}</span></div>
          <div className="stat"><span className="label">交期</span>
            <span className="value num">{s.delivery_from === s.delivery_to ? s.delivery_from?.slice(5) : `${s.delivery_from?.slice(5)} ~ ${s.delivery_to?.slice(5)}`}</span>
            <span className="sub">{s.delivery_from?.slice(0, 4)} 年</span></div>
          <div className="stat"><span className="label">起分量兜底</span><span className="value num">{num(s.fallback_batches)}</span><span className="sub">个批次未达起分量</span></div>
          <div className="stat"><span className="label">守恒自检</span><span className="value">{s.checks_ok ? <span className="tag success">全部一致</span> : <span className="tag danger">有不一致</span>}</span>
            <span className="sub">{s.warnings} 条计算提示</span></div>
        </div>
        <div className="tabs" role="tablist">{tabs.map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>))}</div>
        {tab === "result" && <ResultTab t={t} />}
        {tab === "compare" && <CompareTab id={t.id} />}
        {tab === "checks" && <ChecksTab t={t} />}
      </>}
    </div>
  );
}
