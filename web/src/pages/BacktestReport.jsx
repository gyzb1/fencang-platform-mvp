// 回测报表：评测指标 + 与对照（现有系统；有时还有当前生效模型）的对比，以图为主、表格兜底。
// 训练详情、初始模型页、单独回测结果页共用。数据见 service/models/metrics.py。
import { useState } from "react";

import { num, pct, wan } from "../api.js";
import { GroupBars, GroupColumns, LineChart, SplitBar } from "../components/charts.jsx";
import { Notice } from "../components/ui.jsx";

// 颜色跟随实体，不随排名：本模型 = series-1、现有系统 = series-2、生效模型 = series-3；另配线型 / 标记形状
const seriesOf = (modelLabel, baseLabel) => ({
  model: { key: "model", label: modelLabel, color: "var(--series-1)", marker: "circle" },
  baseline: { key: "baseline", label: baseLabel, color: "var(--series-3)", marker: "diamond", dash: "6 3" },
  current: { key: "current", label: "现有系统", color: "var(--series-2)", marker: "square", dash: "2 3" },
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

function CompareTable({ rows, keyLabel, hasBase, S }) {
  return (
    <div className="table-wrap"><table className="table compact">
      <thead><tr><th>{keyLabel}</th><th className="num">实际销量</th><th className="num">{S.model.label}</th>
        {hasBase && <><th className="num">{S.baseline.label}</th><th className="num">差值</th></>}
        <th className="num">现有系统</th><th className="num">差值</th>
        <th className="num">错配件数（{S.model.label}）</th><th className="num">错配件数（现有）</th></tr></thead>
      <tbody>{rows.map((x) => (
        <tr key={x.key}>
          <td className="cell-main nowrap">{x.key}</td><td className="num">{num(x.actual)}</td>
          <td className="num cell-main">{pct(x.model)}</td>
          {hasBase && <><td className="num">{pct(x.baseline)}</td><td className="num"><Delta a={x.model} b={x.baseline} /></td></>}
          <td className="num">{pct(x.current)}</td><td className="num"><Delta a={x.model} b={x.current} /></td>
          <td className="num">{x.model_abs != null ? num(Math.round(x.model_abs / 2)) : "—"}</td>
          <td className="num">{x.current_abs != null ? num(Math.round(x.current_abs / 2)) : "—"}</td>
        </tr>))}</tbody>
    </table></div>
  );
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
  const [tab, setTab] = useState("wh");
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

  const rowsOf = (list) => list.map((x) => ({ name: x.key, values: Object.fromEntries(keys.map((k) => [k, x[k]])), raw: x }));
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
      <div className="stat"><span className="label">本仓满足率</span><span className="value num">{pct(o.model)}</span>
        <span className="sub kpi-sub"><span>现有系统 {pct(o.current)}，<Delta a={o.model} b={o.current} /></span>
          {hasBase && <span>{baseLabel} {pct(o.baseline)}，<Delta a={o.model} b={o.baseline} /></span>}</span></div>
      <div className="stat"><span className="label">错配件数</span>
        {o.model_abs != null ? <><span className="value num">{wan(Math.round(o.model_abs / 2))}<small>件</small></span>
          <span className="sub kpi-sub"><span>分错仓、需跨仓发货或调拨的件数</span><span>比现有系统 <Less a={o.model_abs / 2} b={o.current_abs / 2} unit=" 件" /></span></span></>
          : <><span className="value muted">—</span><span className="sub">这条记录没有该指标</span></>}</div>
      <div className="stat"><span className="label">跨仓运费（估算）</span>
        {costTotal ? <><span className="value num">{yuan(costTotal.model)}</span>
          <span className="sub kpi-sub"><span>缺货件数 × 各仓跨仓溢价</span><span>比现有系统 <Less a={costTotal.model} b={costTotal.current} fmt={yuan} /></span></span></>
          : <><span className="value muted">—</span><span className="sub">这条记录没有运费估算</span></>}</div>
      {extraStat || <div className="stat"><span className="label">SKU 胜率</span>
        {sku ? <><span className="value num">{pct(sku.vs_current.win_share)}</span>
          <span className="sub kpi-sub"><span>{num(sku.sku_months)} 个 SKU·月里{modelLabel}更准的占比</span>
            <span>现有系统更准 {pct(sku.vs_current.lose_share)}，其余持平</span></span></>
          : <><span className="value muted">—</span><span className="sub">这条记录没有 SKU 级明细</span></>}</div>}
    </div>

    <Card title="月度满足率" hint={`越高越好；${months.length} 个月里 ${winMonths} 个月${modelLabel}好于现有系统`}>
      <LineChart labels={months.map((x) => x.key)} ariaLabel="月度满足率折线图"
        series={series.map((s) => ({ ...s, values: months.map((x) => x[s.key]) }))} format={axisPct} tipFormat={(v) => pct(v)}
        tipExtra={(i) => <TipDelta x={months[i]} keys={keys} S={S} />} />
    </Card>

    <div className="grid-2">
      <Card title="各仓满足率" hint="越高越好；悬停看差值">
        <GroupBars rows={rowsOf(bt.by_wh || [])} series={series} format={(v) => pct(v)} tipExtra={(r) => <TipDelta x={r.raw} keys={keys} S={S} />} />
      </Card>
      <Card title="各仓总量偏差" hint="右 = 分多（积压），左 = 分少（缺货），越靠近中线越好">
        {hasAlloc ? <GroupBars rows={devRows} series={series} format={signedPct} diverging
          tipExtra={(r) => <><div className="tip-row"><i /><span>实际销量</span><b>{num(r.raw.actual)}</b></div>
            <div className="hint">偏差 = (分配 − 实际) ÷ 实际</div></>} />
          : <p className="hint">这条记录没有各仓分配总量，重新执行回测后显示。</p>}
      </Card>
    </div>

    <div className="grid-2">
      <Card title="按大类满足率" hint="越高越好">
        <GroupBars rows={rowsOf(bt.by_dalei || [])} series={series} format={(v) => pct(v)} tipExtra={(r) => <TipDelta x={r.raw} keys={keys} S={S} />} />
      </Card>
      <Card title="月度跨仓运费（估算）" hint="越低越好；缺货件数 × 该仓跨仓溢价（元 / 件）">
        {costRows.length ? <GroupColumns ariaLabel="月度跨仓运费分组柱状图"
          data={costRows.map((x) => ({ label: x.key, values: Object.fromEntries(keys.map((k) => [k, x[k]])), raw: x }))}
          series={series.filter((s) => costRows.some((x) => x[s.key] != null))} format={(v) => wan(v)} tipFormat={yuan}
          tipExtra={(d) => <div className="tip-row"><i /><span>比现有系统</span><b><Less a={d.raw.model} b={d.raw.current} fmt={yuan} /></b></div>} />
          : <p className="hint">这条记录没有运费估算，重新执行回测后显示。</p>}
      </Card>
    </div>

    {sku && <Card title="SKU 层面" hint={`逐 SKU·月比较绝对差异（${num(sku.sku_months)} 个 SKU·月）；看改善是否普遍，而不只来自几个大单品`}>
      <div className="stack-lg">
        <div>
          <h3 className="sub-title" style={{ marginTop: 0 }}>{modelLabel} vs 现有系统</h3>
          <SplitBar label={`${modelLabel}与现有系统逐 SKU 比较`} parts={[
            { key: "win", label: `${modelLabel}更准`, value: sku.vs_current.win, color: S.model.color },
            { key: "tie", label: "持平", value: sku.vs_current.tie, color: "var(--color-border)" },
            { key: "lose", label: "现有系统更准", value: sku.vs_current.lose, color: S.current.color }]} />
        </div>
        {sku.vs_baseline && <div>
          <h3 className="sub-title" style={{ marginTop: 0 }}>{modelLabel} vs {baseLabel}</h3>
          <SplitBar label={`${modelLabel}与${baseLabel}逐 SKU 比较`} parts={[
            { key: "win", label: `${modelLabel}更准`, value: sku.vs_baseline.win, color: S.model.color },
            { key: "tie", label: "持平", value: sku.vs_baseline.tie, color: "var(--color-border)" },
            { key: "lose", label: `${baseLabel}更准`, value: sku.vs_baseline.lose, color: S.baseline.color }]} />
        </div>}
        <GroupBars labelWidth={140} series={series} format={(v) => pct(v)} rows={[
          { name: "SKU 平均满足率", full: "SKU 平均满足率（每个 SKU·月 等权）", values: { model: sku.model_mean, baseline: sku.baseline_mean, current: sku.current_mean } },
          { name: "按销量加权满足率", full: "按销量加权满足率（= 本仓满足率）", values: { model: o.model, baseline: o.baseline, current: o.current } }]} />
        <p className="hint" style={{ margin: 0 }}>{modelLabel}更准的 SKU·月 占实际销量的 {pct(sku.vs_current.win_units_share)}。等权平均把小 SKU 和大单品同等看待，两者都高说明改善不只来自大单品。</p>
      </div>
    </Card>}

    <Card title="明细数据" hint="与上方图表同一份数据；差值单位为百分点，错配件数 = Σ|分配 − 实际| ÷ 2">
      <div className="stack-lg">
        <div className="tabs" role="tablist">{[["wh", "按仓"], ["month", "按月"], ["dalei", "按大类"]].map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>))}</div>
        {tab === "wh" && <CompareTable rows={bt.by_wh} keyLabel="口径仓" hasBase={hasBase} S={S} />}
        {tab === "month" && <CompareTable rows={bt.by_month} keyLabel="月份" hasBase={hasBase} S={S} />}
        {tab === "dalei" && <CompareTable rows={bt.by_dalei} keyLabel="大类" hasBase={hasBase} S={S} />}
        {slots?.some((x) => x.merged.length) && <p className="hint" style={{ margin: 0 }}>
          口径仓里含并入的仓：{slots.filter((x) => x.merged.length).map((x) => `${x.name}（含${x.merged.join("、")}）`).join("；")}。分货时由配置规则拆给实际发货的仓。</p>}
        <details className="hint">
          <summary>指标口径</summary>
          <ul style={{ margin: "8px 0 0", paddingLeft: 20 }}>
            <li>假设每个月按该 SKU 的实际总销量下单，用模型拆仓，再与各仓实际销量比较；只含现有系统可比的 SKU（2025 年有库存记录）。</li>
            <li>本仓满足率 = 1 − Σ|分配 − 实际| ÷ Σ实际 ÷ 2：分到的货里正好落在卖出它的仓的比例。</li>
            <li>错配件数 = Σ|分配 − 实际| ÷ 2：分错仓、需要跨仓发货或调拨的件数。</li>
            <li>跨仓运费（估算）= 各仓缺货件数 × 该仓跨仓溢价（顺丰运费明细估算，元 / 件），只计缺货一侧。</li>
            <li>现有系统按 2025 年底的库存占比近似，不是它真实的分仓记录。</li>
          </ul>
        </details>
      </div>
    </Card>
  </>;
}
