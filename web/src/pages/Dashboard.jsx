// 大盘：系统运行情况 + 模型计算量。看板维度沿用 V4 计算工具的数据看板：
// 交付节奏（交期 × 仓 / 新老款）、品类 × 仓、结构分布（大类 / 中类 / 颜色 / 性别 / 品牌 / 系列 / 工厂）、采购金额、供应商。
import { useEffect, useMemo, useState } from "react";

import { api, dt, num, pct, wan } from "../api.js";
import { BarList, ColumnChart, SegGroup, StackedColumns } from "../components/charts.jsx";
import { Empty, LoadError, SkeletonRows, StatusTag } from "../components/ui.jsx";
import { TaskStatus } from "./Tasks.jsx";

const DIMS = ["大类", "中类", "颜色", "性别", "品牌", "系列", "工厂"];
const money = (v) => (v == null ? "—" : v >= 1e8 ? `${(v / 1e8).toFixed(2)} 亿` : v >= 1e4 ? `${(v / 1e4).toFixed(1)} 万` : num(Math.round(v)));
const share = (a, b) => (b ? `${((a / b) * 100).toFixed(0)}%` : "—");

function Stat({ label, value, unit, sub }) {
  return (
    <div className="stat">
      <span className="label">{label}</span>
      <span className="value">{value}{unit && <small>{unit}</small>}</span>
      {sub && <span className="sub">{sub}</span>}
    </div>
  );
}

// 日粒度 → 所选粒度（月 = 前 7 位）
function rollup(map, gran) {
  const out = {};
  for (const [k, v] of Object.entries(map || {})) {
    const b = gran === "month" ? k.slice(0, 7) : k;
    const cell = (out[b] = out[b] || {});
    for (const [ik, iv] of Object.entries(v)) cell[ik] = (cell[ik] || 0) + iv;
  }
  return Object.entries(out).sort((a, b) => (a[0] < b[0] ? -1 : 1));
}

function DeliveryCard({ board, whSeries }) {
  const [view, setView] = useState("wh");
  const [gran, setGran] = useState("day");
  const [mode, setMode] = useState("chart");
  const series = view === "wh" ? whSeries
    : [{ key: "老款", label: "老款", color: "var(--series-1)" }, { key: "新款", label: "新款", color: "var(--series-2)" }];
  const rows = rollup(view === "wh" ? board.deliver : board.newold, gran);
  const data = rows.map(([k, v]) => ({ label: gran === "month" ? k : k.slice(5), full: k, values: v }));
  return (
    <section className="card">
      <header><h2>交付节奏</h2><span className="hint">按订单「确认交期」汇总的分配件数</span>
        <div className="actions">
          <SegGroup label="拆分方式" value={view} onChange={setView} options={[["wh", "按仓"], ["newold", "新款 / 老款"]]} />
          <SegGroup label="时间粒度" value={gran} onChange={setGran} options={[["day", "交期日"], ["month", "交货月"]]} />
          <SegGroup label="展示方式" value={mode} onChange={setMode} options={[["chart", "图"], ["table", "表"]]} />
        </div>
      </header>
      <div className="card-body">
        {data.length === 0 ? <p className="hint">暂无交期数据</p> : mode === "chart"
          ? <StackedColumns data={data} series={series} format={wan} />
          : (
            <div className="table-wrap" style={{ maxHeight: 360 }}><table className="table compact">
              <thead><tr><th>{gran === "month" ? "交货月" : "交期日"}</th>{series.map((s) => <th key={s.key} className="num">{s.label}</th>)}<th className="num">合计</th></tr></thead>
              <tbody>{data.map((d) => {
                const t = series.reduce((a, s) => a + (d.values[s.key] || 0), 0);
                return <tr key={d.full}><td className="num">{d.full}</td>
                  {series.map((s) => <td key={s.key} className="num">{num(d.values[s.key] || 0)}</td>)}
                  <td className="num cell-main">{num(t)}</td></tr>;
              })}</tbody>
            </table></div>)}
      </div>
    </section>
  );
}

function CategoryCard({ board, whSeries }) {
  const total = board.by_cat.reduce((a, c) => a + c.units, 0);
  return (
    <section className="card">
      <header><h2>品类 × 仓</h2><span className="hint">各大类的分配件数，以及落到各仓的件数与占比</span></header>
      {board.by_cat.length === 0 ? <Empty title="暂无品类数据" /> : (
        <div className="table-wrap"><table className="table compact">
          <thead><tr><th>大类</th><th className="num">件数</th><th className="num">占全部</th><th style={{ width: 200 }}>各仓构成</th>
            {whSeries.map((w) => <th key={w.key} className="num">{w.label}</th>)}</tr></thead>
          <tbody>{board.by_cat.map((c) => (
            <tr key={c.name}>
              <td className="cell-main nowrap">{c.name}</td>
              <td className="num cell-main">{num(c.units)}</td>
              <td className="num">{share(c.units, total)}</td>
              <td><div className="share-bar" aria-hidden="true">{whSeries.map((w) => (c.wh[w.key] ? <span key={w.key} title={`${w.label} ${num(c.wh[w.key])} 件`} style={{ flexGrow: c.wh[w.key], background: w.color }} /> : null))}</div></td>
              {whSeries.map((w) => <td key={w.key} className="num">{num(c.wh[w.key] || 0)}<span className="pct-sub">{share(c.wh[w.key] || 0, c.units)}</span></td>)}
            </tr>))}</tbody>
        </table></div>)}
    </section>
  );
}

function MoneyCard({ m }) {
  return (
    <section className="card">
      <header><h2>采购金额</h2><span className="hint">订单汇总口径；单价、吊牌价、折扣按件数加权</span></header>
      <div className="card-body stack-lg">
        <div className="stats in-card cols-6">
          <Stat label="采购成本额" value={money(m.cost)} unit="元" />
          <Stat label="需求吊牌额" value={money(m.tag)} unit="元" />
          <Stat label="成本 / 吊牌" value={pct(m.cost_rate)} sub="实际成本率" />
          <Stat label="加权采购单价" value={m.avg_price == null ? "—" : m.avg_price.toFixed(2)} unit="元/件" />
          <Stat label="加权吊牌价" value={m.avg_tag == null ? "—" : m.avg_tag.toFixed(2)} unit="元/件" />
          <Stat label="加权采购折扣" value={m.avg_discount == null ? "—" : `${(m.avg_discount * 10).toFixed(1)} 折`}
            sub={m.discount_coverage != null && m.discount_coverage < 1 ? `只含填了折扣的 ${pct(m.discount_coverage, 0)} 件数` : undefined} />
        </div>
        <div>
          <h3 className="sub-title" style={{ marginTop: 0 }}>吊牌价档位（件数）</h3>
          <BarList items={m.bands.map((b) => ({ name: b.name, value: b.units }))} format={wan} />
        </div>
      </div>
    </section>
  );
}

function SupplierCard({ list, whSeries }) {
  const [all, setAll] = useState(false);
  const total = list.reduce((a, s) => a + s.units, 0);
  const rows = all ? list : list.slice(0, 10);
  return (
    <section className="card">
      <header><h2>供应商</h2><span className="hint">按订单表「工厂」汇总，共 {list.length} 家</span></header>
      {list.length === 0 ? <Empty title="暂无供应商数据" desc="上传表需含「工厂」列。" /> : <>
        <div className="table-wrap"><table className="table compact">
          <thead><tr><th>供应商</th><th className="num">件数</th><th className="num">占比</th><th className="num">采购成本额</th>
            <th className="num">吊牌额</th><th className="num">SKU</th><th className="num">批次</th><th>主要去向</th></tr></thead>
          <tbody>{rows.map((s) => {
            const t = Object.values(s.wh).reduce((a, b) => a + b, 0);
            const top = whSeries.filter((w) => s.wh[w.key]).sort((a, b) => s.wh[b.key] - s.wh[a.key]).slice(0, 2);
            return (
              <tr key={s.name}>
                <td className="cell-main ellipsis" title={s.name}>{s.name}</td>
                <td className="num cell-main">{num(s.units)}</td><td className="num">{share(s.units, total)}</td>
                <td className="num">{money(s.cost)}</td><td className="num">{money(s.tag)}</td>
                <td className="num">{num(s.skus)}</td><td className="num">{num(s.batches)}</td>
                <td className="cell-sub nowrap">{top.map((w) => `${w.label} ${share(s.wh[w.key], t)}`).join("、") || "—"}</td>
              </tr>);
          })}</tbody>
        </table></div>
        {list.length > 10 && <div className="pager"><button type="button" className="btn link" onClick={() => setAll(!all)}>{all ? "只看前 10 家" : `展开全部 ${list.length} 家`}</button></div>}
      </>}
    </section>
  );
}

export default function Dashboard({ me }) {
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const [calcGran, setCalcGran] = useState("month");
  const [dim, setDim] = useState("大类");
  const load = async () => {
    setError("");
    try { setD(await api.dashboard()); } catch (e) { setError(e.message); }
  };
  useEffect(() => { load(); }, []);

  // 仓的颜色按配置顺序固定（跟随仓，不跟随件数排名）；配置里没有、历史数据里有的仓排在后面
  const whSeries = useMemo(() => {
    if (!d) return [];
    const names = [...d.system.warehouses.map((w) => w.name)];
    d.by_warehouse.forEach((w) => !names.includes(w.name) && names.push(w.name));
    return names.map((n, i) => ({ key: n, label: n, color: `var(--series-${Math.min(i + 1, 7)})` }))
      .filter((w) => d.by_warehouse.some((x) => x.name === w.key));
  }, [d]);

  if (error) return <div className="page"><section className="card"><LoadError error={error} onRetry={load} /></section></div>;
  if (!d) return <div className="page"><section className="card"><SkeletonRows rows={6} /></section></div>;
  const t = d.totals, s = d.system, b = d.board;
  const calc = calcGran === "month"
    ? d.monthly.map((m) => ({ label: m.month.slice(2).replace("-", "/"), value: m.units, tasks: m.tasks }))
    : d.daily.map((x) => ({ label: x.date.slice(5), value: x.units, tasks: x.tasks, full: x.date }));
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>大盘</h1>
          <p>系统运行情况与模型计算量，统计全部已完成的计算（含导入的 V4 工具历史记录）。</p>
        </div>
        {me.menus.includes("tasks") && <div className="actions"><a className="btn" href="#/tasks">查看计算记录</a></div>}
      </div>

      <div className="stats cols-4">
        <Stat label="计算次数" value={num(t.tasks)} unit="次" sub={`完成 ${num(t.done)} · 失败 ${num(t.failed)}${t.running ? ` · 计算中 ${t.running}` : ""}`} />
        <Stat label="分仓件数" value={wan(t.units)} unit="件" sub={`${num(t.batches)} 个批次 · SCCP ${num(t.sccp_rows)} 行`} />
        <Stat label="SKU" value={num(t.skus)} unit="个" sub={`${num(t.styles)} 个款 · 新款 ${num(t.new_skus)} 个`} />
        <Stat label="订单" value={num(t.orders)} unit="单" sub={t.avg_units != null ? `平均 ${num(Math.round(t.avg_units))} 件/次` : undefined} />
        <Stat label="品类（中类）" value={num(t.categories)} unit="个" />
        <Stat label="覆盖交期" value={num(t.deliver_days)} unit="天" sub={`${t.deliver_months} 个交货月`} />
        <Stat label="守恒校验通过" value={t.done ? pct(t.checks_ok / t.done, 0) : "—"} sub={`${num(t.checks_ok)} / ${num(t.done)} 次`} />
        <Stat label="涉及仓库" value={num(d.by_warehouse.length)} unit="个" sub={`当前配置 ${s.warehouses.length} 个仓`} />
      </div>

      <div className="grid-2-1">
        <section className="card">
          <header><h2>计算件数</h2><span className="hint">按计算日期</span>
            <div className="actions"><SegGroup label="时间粒度" value={calcGran} onChange={setCalcGran} options={[["day", "日"], ["month", "月"]]} /></div>
          </header>
          <div className="card-body">
            <ColumnChart data={calc} format={wan} tip={(m) => <>{m.full || m.label}<br />件数 {num(m.value)}<br />计算 {m.tasks} 次</>} />
          </div>
        </section>
        <section className="card">
          <header><h2>系统运行情况</h2></header>
          <div className="card-body">
            <ul className="status-list">
              <li><span className="k">生效配置</span><span>版本 {s.config_version}<span className="hint">　{dt(s.config_published_at)}</span></span></li>
              <li><span className="k">计算引擎</span>{s.engine_ready ? <span className="tag success">已就绪</span> : <span className="tag warning">加载中</span>}</li>
              <li><span className="k">应急暂停</span>{s.paused.length ? <span className="tag danger">{s.paused.map((p) => p.wh).join("、")}</span> : <span className="tag success">无</span>}</li>
              <li><span className="k">失败的计算</span>{t.failed ? <a href="#/tasks?status=失败" className="tag danger plain">{t.failed} 次，去查看</a> : <span className="tag success">无</span>}</li>
            </ul>
            <h3 className="sub-title">即将生效</h3>
            {s.upcoming.length === 0 ? <p className="hint">没有待生效的仓状态或覆盖变更</p> : (
              <ul className="status-list">{s.upcoming.map((u, i) => (
                <li key={i}><span>{u.text}</span><span className="num hint">{u.date}</span></li>))}</ul>)}
          </div>
        </section>
      </div>

      <DeliveryCard board={b} whSeries={whSeries} />
      <CategoryCard board={b} whSeries={whSeries} />

      <div className="grid3">
        <section className="card">
          <header><h2>各仓分配件数</h2></header>
          <div className="card-body"><BarList items={d.by_warehouse.map((x) => ({ name: x.name, value: x.units }))} format={wan} /></div>
        </section>
        <section className="card">
          <header><h2>结构分布</h2><span className="hint">需求件数</span></header>
          <div className="card-body stack">
            <SegGroup label="维度" value={dim} onChange={setDim} options={DIMS.map((x) => [x, x])} />
            <BarList items={(b.dims[dim] || []).map((x) => ({ name: x.name, value: x.units }))} format={wan} empty="该维度暂无数据" />
            {(b.dim_counts[dim] || 0) > 12 && <p className="hint" style={{ margin: 0 }}>共 {b.dim_counts[dim]} 个取值，只显示件数最多的 12 个</p>}
          </div>
        </section>
        <section className="card">
          <header><h2>仓库状态</h2><span className="hint">今天</span></header>
          <div className="card-body">
            <ul className="status-list">{s.warehouses.map((w) => (
              <li key={w.name}><span>{w.name}</span><StatusTag status={w.status} paused={w.paused} /></li>))}</ul>
          </div>
        </section>
      </div>

      <MoneyCard m={b.money} />
      <SupplierCard list={b.suppliers} whSeries={whSeries} />

      <section className="card">
        <header><h2>最近计算</h2></header>
        {d.recent.length === 0 ? <Empty title="还没有计算记录" desc="在「计算记录」里上传海鼎导出的分仓订单信息表开始计算。" /> : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>任务</th><th>订单</th><th>品类</th><th>供应商</th><th className="num">交期</th><th className="num">件数</th><th className="num">SKU</th><th>守恒</th><th className="num">计算时间</th></tr></thead>
            <tbody>{d.recent.map((x) => {
              const cats = Object.entries(x.stats.dalei || {}).sort((a, c) => c[1] - a[1]).map(([k]) => k);
              const sups = x.stats.suppliers || [];
              return (
                <tr key={x.id}>
                  <td><div className="row"><a href={`#/tasks/${x.id}`}>{x.task_no}</a><TaskStatus status={x.status} /></div></td>
                  <td>{x.order_nos.join("、") || "—"}</td>
                  <td className="cell-sub nowrap">{cats.slice(0, 2).join("、") || "—"}{cats.length > 2 && ` 等 ${cats.length} 类`}</td>
                  <td className="cell-sub ellipsis" title={sups.join("、")}>{sups.slice(0, 2).join("、") || "—"}{sups.length > 2 && ` 等 ${sups.length} 家`}</td>
                  <td className="num cell-sub nowrap">{x.stats.delivery_from ? (x.stats.delivery_from === x.stats.delivery_to ? x.stats.delivery_from : `${x.stats.delivery_from} ~ ${x.stats.delivery_to.slice(5)}`) : "—"}</td>
                  <td className="num">{num(x.stats.units)}</td><td className="num">{num(x.stats.skus)}</td>
                  <td>{x.status !== "已完成" ? "—" : x.stats.checks_ok ? <span className="tag success">一致</span> : <span className="tag danger">不一致</span>}</td>
                  <td className="num">{dt(x.created_at)}</td>
                </tr>);
            })}</tbody>
          </table></div>)}
      </section>
    </div>
  );
}
