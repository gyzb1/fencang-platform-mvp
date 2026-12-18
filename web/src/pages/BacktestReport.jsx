// 回测报表：评测指标 + 与对照（现有系统；有时还有当前生效模型）的对比，以图为主、表格兜底。
// 训练详情、初始模型页、单独回测结果页共用。数据见 service/models/metrics.py。
import { useState } from "react";

import { num, pct, wan } from "../api.js";
import { GroupBars, GroupColumns, LineChart, PieChart } from "../components/charts.jsx";
import { Hint, Notice } from "../components/ui.jsx";

// 回测报表配色（跟随实体，不随排名）：本模型 = 主色蓝（主角）、生效模型 = 青（对照）、现有系统 = 灰（参照，弱化）
const C = { model: "var(--series-1)", baseline: "#0d9488", current: "#94a3b8" };
const seriesOf = (modelLabel, baseLabel) => ({
  model: { key: "model", label: modelLabel, color: C.model, marker: "circle" },
  baseline: { key: "baseline", label: baseLabel, color: C.baseline, marker: "diamond", dash: "6 3" },
  current: { key: "current", label: "现有系统", color: C.current, marker: "square", dash: "2 3" },
});

const axisPct = (v) => `${Math.round(v * 100)}%`;
const signedPct = (v) => (v == null ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v * 100).toFixed(1)}%`);
const yuan = (v) => (v == null ? "—" : `¥${wan(v)}`);
const pts = (a, b) => (a == null || b == null ? null : (a - b) * 100);

// 差值（百分点）；颜色之外再给 +/− 号
export function Delta({ a, b, unit = "个点" }) {
  const d = pts(a, b);
  if (d == null) return <span className="muted">—</span>;
  const cls = Math.abs(d) < 0.05 ? "" : d > 0 ? "delta up" : "delta down";
  return <span className={`num ${cls}`}>{d > 0 ? "+" : d < 0 ? "−" : "±"}{Math.abs(d).toFixed(1)} {unit}</span>;
}

// 少 / 多多少（件、元）：越少越好
function Less({ a, b, fmt = wan, unit = "" }) {
  if (a == null || b == null) return <span className="muted">—</span>;
  const d = b - a;
  const share = b ? Math.abs(d / b) : 0;
  if (Math.abs(d) < 1) return <span className="num">持平</span>;
  return <span className={`num delta ${d > 0 ? "up" : "down"}`}>{d > 0 ? "少" : "多"} {fmt(Math.abs(d))}{unit}（{d > 0 ? "−" : "+"}{(share * 100).toFixed(1)}%）</span>;
}

function TipDelta({ x, keys, S }) {
  return <>{keys.filter((k) => x[k] != null && k !== "model").map((k) => (
    <div className="tip-row" key={k}><i /><span>{S.model.label} − {S[k].label}</span><b><Delta a={x.model} b={x[k]} /></b></div>))}</>;
}

function Card({ title, hint, children, actions }) {
  return (
    <section className="card">
      <header><h2>{title}</h2>{hint && <span className="hint">{hint}</span>}{actions && <div className="actions">{actions}</div>}</header>
      <div className="card-body">{children}</div>
    </section>
  );
}

/**
 * bt        报表：{overall, by_month, by_wh, by_dalei, cost?, sku?, baseline_error?}
 * modelLabel 被评测的模型（「本模型」「新模型」）；baseLabel 对照模型（当前生效模型）的名字
 * extraStat 额外的一个指标卡（如回测来源）；slots 口径仓（含并入仓说明）
 */
export function BacktestReport({ bt, modelLabel = "本模型", baseLabel = "生效模型", extraStat, slots }) {
  const [tab, setTab] = useState("month");   // 满足率维度：month | wh | dalei
  const S = seriesOf(modelLabel, baseLabel);
  const o = bt.overall;
  const hasBase = o.baseline != null;
  const keys = hasBase ? ["model", "baseline", "current"] : ["model", "current"];
  const series = keys.map((k) => S[k]);
  const months = bt.by_month || [];
  const winMonths = months.filter((x) => x.model != null && x.current != null && x.model > x.current).length;
  const costRows = (bt.cost || []).filter((x) => x.key !== "合计");
  const costTotal = (bt.cost || []).find((x) => x.key === "合计");
  const sku = bt.sku;
  const hasAlloc = (bt.by_wh || []).some((x) => x.model_alloc != null);
  const better = o.model > o.current && (!hasBase || o.model >= o.baseline);

  const devRows = (bt.by_wh || []).map((x) => ({
    name: x.key, raw: x,
    values: Object.fromEntries(keys.map((k) => [k, x[`${k}_alloc`] != null && x.actual ? x[`${k}_alloc`] / x.actual - 1 : null])),
  }));

  return <>
    <Notice tone={better ? "success" : "warning"} title={better ? `${modelLabel}回测效果更好` : `${modelLabel}没有全面胜出，请看下方分项`}>
      本仓满足率 <b className="num">{pct(o.model)}</b>，比现有系统 <Delta a={o.model} b={o.current} />
      {hasBase && <>，比{baseLabel} <Delta a={o.model} b={o.baseline} /></>}
      {months.length > 0 && <>；{months.length} 个月里有 <b className="num">{winMonths}</b> 个月好于现有系统</>}。
      {bt.baseline_error && <div className="hint">{bt.baseline_error}</div>}
    </Notice>

    <div className="stats cols-4">
      <div className="stat"><span className="label">本仓满足率<Hint text="货分得准不准的打分，满分 100%。越高越准：90% 以上算好，80% 以下要查。" /></span><span className="value num">{pct(o.model)}</span>
        <span className="sub kpi-sub"><span>现有系统 {pct(o.current)}，<Delta a={o.model} b={o.current} /></span>
          {hasBase && <span>{baseLabel} {pct(o.baseline)}，<Delta a={o.model} b={o.baseline} /></span>}</span></div>
      <div className="stat"><span className="label">错配件数<Hint text="分错仓、需要跨仓发货或调拨的件数，越少越好。计算：Σ|分配 − 实际| ÷ 2。" /></span>
        {o.model_abs != null ? <><span className="value num">{wan(Math.round(o.model_abs / 2))}<small>件</small></span>
          <span className="sub kpi-sub"><span>比现有系统 <Less a={o.model_abs / 2} b={o.current_abs / 2} unit=" 件" /></span></span></>
          : <><span className="value muted">—</span><span className="sub">这条记录没有该指标</span></>}</div>
      <div className="stat"><span className="label">跨仓运费（估算）<Hint text="缺货件数 × 各仓跨仓溢价（元/件）估出来的运费，越少越好。" /></span>
        {costTotal ? <><span className="value num">{yuan(costTotal.model)}</span>
          <span className="sub kpi-sub"><span>比现有系统 <Less a={costTotal.model} b={costTotal.current} fmt={yuan} /></span></span></>
          : <><span className="value muted">—</span><span className="sub">这条记录没有运费估算</span></>}</div>
      {extraStat || <div className="stat"><span className="label">SKU 胜率<Hint text="逐个 SKU·月比，本模型比现有系统更准的比例。越高说明改善越普遍，不只靠几个大单品。" /></span>
        {sku ? <><span className="value num">{pct(sku.vs_current.win_share)}</span>
          <span className="sub kpi-sub"><span>现有系统更准 {pct(sku.vs_current.lose_share)}，其余持平</span></span></>
          : <><span className="value muted">—</span><span className="sub">这条记录没有 SKU 级明细</span></>}</div>}
    </div>

    <Card title="满足率" hint="越高越好；悬停看与现有系统的差值">
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "month"} onClick={() => setTab("month")}>按月</button>
        <button role="tab" aria-selected={tab === "wh"} onClick={() => setTab("wh")}>按仓</button>
        <button role="tab" aria-selected={tab === "dalei"} onClick={() => setTab("dalei")}>按大类</button>
      </div>
      {tab === "month" && <LineChart labels={months.map((x) => x.key)} ariaLabel="月度满足率折线图"
        series={series.map((s) => ({ ...s, values: months.map((x) => x[s.key]) }))} format={axisPct} tipFormat={(v) => pct(v)}
        tipExtra={(i) => <TipDelta x={months[i]} keys={keys} S={S} />} />}
      {tab === "wh" && <GroupColumns ariaLabel="各仓满足率柱状图"
        data={(bt.by_wh || []).map((x) => ({ label: x.key, values: Object.fromEntries(keys.map((k) => [k, x[k]])), raw: x }))}
        series={series} format={(v) => pct(v)} tipFormat={(v) => pct(v)}
        tipExtra={(d) => <TipDelta x={d.raw} keys={keys} S={S} />} />}
      {tab === "dalei" && <GroupColumns ariaLabel="按大类满足率柱状图"
        data={(bt.by_dalei || []).map((x) => ({ label: x.key, values: Object.fromEntries(keys.map((k) => [k, x[k]])), raw: x }))}
        series={series} format={(v) => pct(v)} tipFormat={(v) => pct(v)}
        tipExtra={(d) => <TipDelta x={d.raw} keys={keys} S={S} />} />}
    </Card>

    <div className="grid-2">
      {sku && <Card title={<span>SKU 层面<Hint text={`逐 SKU·月比，看改善是否普遍，而不只靠几个大单品（共 ${num(sku.sku_months)} 个 SKU·月）`} /></span>}>
        <div className="card-fill">
          <PieChart showLegend={false} size={184}
            parts={[
              { key: "win", label: `${modelLabel}更准`, value: sku.vs_current.win, color: S.model.color },
              { key: "tie", label: "持平", value: sku.vs_current.tie, color: "var(--color-text-secondary)" },
              { key: "lose", label: "现有系统更准", value: sku.vs_current.lose, color: S.current.color }]} />
        </div>
        <div className="chart-legend">
          <span><i className="sw" style={{ background: S.model.color }} />{modelLabel}更准</span>
          <span><i className="sw" style={{ background: "var(--color-text-secondary)" }} />持平</span>
          <span><i className="sw" style={{ background: S.current.color }} />现有系统更准</span>
        </div>
      </Card>}
      <Card title={<span>各仓分货量偏差<Hint text="预测的分货量比实际多还是少。条在中线左边 = 分少了（缺货），右边 = 分多了（积压），越靠中线越准。" /></span>}>
        <div className="card-fill">
          {hasAlloc ? <GroupBars showLegend={false} rows={devRows} series={series} format={signedPct} diverging
            divergingLabels={{ left: "缺货（分少了）", right: "积压（分多了）" }}
            tipExtra={(r) => <><div className="tip-row"><i /><span>实际销量</span><b>{num(r.raw.actual)}</b></div>
              <div className="hint">偏差 = (分配 − 实际) ÷ 实际</div></>} />
            : <p className="hint">这条记录没有各仓分配总量，重新执行回测后显示。</p>}
        </div>
        {hasAlloc && <div className="chart-legend">
          {series.map((s) => <span key={s.key}><i className="sw" style={{ background: s.color }} />{s.label}</span>)}
        </div>}
      </Card>
    </div>

    <Card title="月度跨仓运费（估算）" hint="越低越好；缺货件数 × 该仓跨仓溢价（元 / 件）">
      {costRows.length ? <GroupColumns ariaLabel="月度跨仓运费分组柱状图"
        data={costRows.map((x) => ({ label: x.key, values: Object.fromEntries(keys.map((k) => [k, x[k]])), raw: x }))}
        series={series.filter((s) => costRows.some((x) => x[s.key] != null))} format={(v) => wan(v)} tipFormat={yuan}
        tipExtra={(d) => <div className="tip-row"><i /><span>比现有系统</span><b><Less a={d.raw.model} b={d.raw.current} fmt={yuan} /></b></div>} />
        : <p className="hint">这条记录没有运费估算，重新执行回测后显示。</p>}
    </Card>

    <Card title="指标口径">
      <table className="table">
        <thead>
          <tr><th>指标</th><th>口径</th></tr>
        </thead>
        <tbody>
          <tr><td>本仓满足率</td><td>1 − Σ|分配 − 实际| ÷ Σ实际 ÷ 2</td></tr>
          <tr><td>错配件数</td><td>Σ|分配 − 实际| ÷ 2</td></tr>
          <tr><td>跨仓运费（估算）</td><td>各仓缺货件数 × 该仓跨仓溢价（按顺丰运费明细估算，仅计缺货一侧）</td></tr>
          <tr><td>SKU 胜率</td><td>本模型更准的 SKU·月 ÷ 总 SKU·月</td></tr>
          <tr><td>现有系统基准</td><td>按 2025 年底库存占比近似，非真实分仓记录</td></tr>
          <tr><td>评估前提</td><td>假设每月按实际销量下单，仅含 2025 年有库存记录的可比 SKU</td></tr>
        </tbody>
      </table>
      {slots?.some((x) => x.merged.length) && <p className="hint" style={{ margin: "8px 0 0" }}>
        口径仓里含并入的仓：{slots.filter((x) => x.merged.length).map((x) => `${x.name}（含${x.merged.join("、")}）`).join("；")}。分货时由配置规则拆给实际发货的仓。</p>}
    </Card>
  </>;
}
