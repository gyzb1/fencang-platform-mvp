// 图表：横向条形列表、柱状图、双系列对比条、多系列折线 / 分组条 / 分组柱、100% 分段条。单系列用主色，对比用 --chart-1 / --chart-2，数值都直接标注。
import { useLayoutEffect, useRef, useState } from "react";

import { num } from "../api.js";

// 横向条形：标签 | 条 | 数值，三列对齐
export function BarList({ items, format = num, share = true, empty = "暂无数据" }) {
  if (!items.length) return <p className="hint">{empty}</p>;
  const max = Math.max(...items.map((x) => x.value), 1);
  const total = items.reduce((a, x) => a + x.value, 0) || 1;
  return (
    <div className="barlist" role="table">
      {items.map((x) => (
        <div className="barlist-row" role="row" key={x.name}>
          <span className="barlist-label" role="cell">{x.name}</span>
          <span className="barlist-track" role="cell" aria-hidden="true">
            <span className="barlist-fill" style={{ width: `${(x.value / max) * 100}%` }} />
          </span>
          <span className="barlist-value num" role="cell">{format(x.value)}</span>
          {share && <span className="barlist-share num" role="cell">{((x.value / total) * 100).toFixed(1)}%</span>}
        </div>
      ))}
    </div>
  );
}

// 柱状图（单系列）：y 轴从 0 起，柱顶标数值，悬停显示明细
export function ColumnChart({ data, format = num, tip, height = 220 }) {
  const [hover, setHover] = useState(null);
  if (!data.length) return <p className="hint">暂无数据</p>;
  const W = 640, H = height, pad = { l: 48, r: 8, t: 20, b: 28 };
  const max = Math.max(...data.map((d) => d.value), 1);
  const step = niceStep(max / 4);
  const top = Math.ceil(max / step) * step;
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const bw = Math.min(40, (iw / data.length) * 0.56);
  const x = (i) => pad.l + (iw / data.length) * (i + 0.5);
  const y = (v) => pad.t + ih - (v / top) * ih;
  return (
    <div className="chart" onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="柱状图">
        {Array.from({ length: top / step + 1 }, (_, i) => i * step).map((v) => (
          <g key={v}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} className={v === 0 ? "axis" : "grid"} />
            <text x={pad.l - 8} y={y(v) + 4} textAnchor="end" className="tick">{format(v)}</text>
          </g>
        ))}
        {data.map((d, i) => (
          <g key={d.label} onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={0}
            aria-label={`${d.label} ${format(d.value)}`}>
            <rect x={x(i) - (iw / data.length) / 2} y={pad.t} width={iw / data.length} height={ih} className="hit" />
            <path d={roundTop(x(i) - bw / 2, y(d.value), bw, y(0) - y(d.value), 4)} className={hover === i ? "col on" : "col"} />
            <text x={x(i)} y={y(d.value) - 6} textAnchor="middle" className="val">{format(d.value)}</text>
            <text x={x(i)} y={H - 8} textAnchor="middle" className="tick">{d.label}</text>
          </g>
        ))}
      </svg>
      {hover != null && tip && (
        <div className="chart-tip" style={{ left: `${(x(hover) / W) * 100}%` }}>{tip(data[hover])}</div>
      )}
    </div>
  );
}

// 双系列对比：每个类别两条（A / B），右侧给数值和差值
export function PairBars({ rows, labels, format = num }) {
  const max = Math.max(...rows.flatMap((r) => [r.a, r.b]), 1);
  return (
    <div className="pairbars">
      <div className="pair-row pair-head">
        <span className="legend"><span><i className="sw a" />{labels[0]}</span><span><i className="sw b" />{labels[1]}</span></span>
        <span />
        <span className="num pair-vals hint"><span>{labels[0]}</span><span>{labels[1]}</span></span>
        <span className="num pair-diff hint">差值</span>
      </div>
      {rows.map((r) => {
        const d = r.a - r.b;
        return (
          <div className="pair-row" key={r.name}>
            <span className="barlist-label">{r.name}</span>
            <span className="pair-bars" aria-hidden="true">
              <span className="pair-fill a" style={{ width: `${(r.a / max) * 100}%` }} />
              <span className="pair-fill b" style={{ width: `${(r.b / max) * 100}%` }} />
            </span>
            <span className="num pair-vals"><span>{format(r.a)}</span><span>{format(r.b)}</span></span>
            <span className={`num pair-diff ${d > 0 ? "up" : d < 0 ? "down" : ""}`}>{d > 0 ? "+" : d < 0 ? "−" : ""}{format(Math.abs(d))}</span>
          </div>
        );
      })}
    </div>
  );
}

// 堆叠柱状图：series = [{key, label, color?}]（缺省按顺序取 --series-N；调用方应按实体固定颜色，不按排名），
// data = [{label, values: {key: 数}}]。柱顶标合计，悬停显示各系列明细。
export function StackedColumns({ data, series, format = num, height = 240, unit = "件" }) {
  const [hover, setHover] = useState(null);
  if (!data.length) return <p className="hint">暂无数据</p>;
  const W = 720, H = height, pad = { l: 52, r: 8, t: 20, b: 28 };
  const tot = (d) => series.reduce((a, s) => a + (d.values[s.key] || 0), 0);
  const max = Math.max(...data.map(tot), 1);
  const step = niceStep(max / 4);
  const top = Math.ceil(max / step) * step;
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const slot = iw / data.length;
  const bw = Math.max(4, Math.min(36, slot * 0.6));
  const x = (i) => pad.l + slot * (i + 0.5);
  const y = (v) => pad.t + ih - (v / top) * ih;
  const every = Math.ceil(data.length / 16);       // x 轴标签过密时隔几个显示
  const color = (j) => series[j].color || `var(--series-${j + 1})`;
  return (
    <div className="chart" onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="堆叠柱状图">
        {Array.from({ length: top / step + 1 }, (_, i) => i * step).map((v) => (
          <g key={v}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} className={v === 0 ? "axis" : "grid"} />
            <text x={pad.l - 8} y={y(v) + 4} textAnchor="end" className="tick">{format(v)}</text>
          </g>
        ))}
        {data.map((d, i) => {
          let acc = 0;
          const t = tot(d);
          return (
            <g key={d.label} className={hover === i ? "on" : ""} onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={0}
              aria-label={`${d.label} 合计 ${format(t)}：` + series.map((s) => `${s.label} ${format(d.values[s.key] || 0)}`).join("，")}>
              <rect x={x(i) - slot / 2} y={pad.t} width={slot} height={ih} className="hit" />
              {series.map((s, j) => {
                const v = d.values[s.key] || 0;
                if (!v) return null;
                const y0 = y(acc), y1 = y(acc + v);
                acc += v;
                return <rect key={s.key} className="seg" x={x(i) - bw / 2} y={y1} width={bw} height={Math.max(0, y0 - y1)} fill={color(j)} />;
              })}
              {data.length <= 20 && <text x={x(i)} y={y(t) - 6} textAnchor="middle" className="val">{format(t)}</text>}
              {i % every === 0 && <text x={x(i)} y={H - 8} textAnchor="middle" className="tick">{d.label}</text>}
            </g>
          );
        })}
      </svg>
      <div className="chart-legend">{series.map((s, j) => <span key={s.key}><i className="sw" style={{ background: color(j) }} />{s.label}</span>)}</div>
      {hover != null && (
        <div className="chart-tip" style={{ left: `${(x(hover) / W) * 100}%` }}>
          <b>{data[hover].full || data[hover].label}</b> · 合计 {num(tot(data[hover]))} {unit}
          {series.map((s, j) => (
            <div className="tip-row" key={s.key}><i className="sw" style={{ background: color(j) }} /><span>{s.label}</span><b>{num(data[hover].values[s.key] || 0)}</b></div>))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- 多系列对比（回测报表）
// series = [{key, label, color, dash?, marker?}]：颜色跟随实体（模型 / 生效模型 / 现有系统），不随排名变；
// 每个系列另有线型或标记形状，不只靠颜色区分。

// 按容器实际宽度画 SVG（高度固定），宽屏下不会把图等比放得很高
function useWidth(fallback = 720) {
  const ref = useRef(null);
  const [w, setW] = useState(fallback);
  useLayoutEffect(() => {
    if (!ref.current) return undefined;
    const ro = new ResizeObserver(([e]) => setW(Math.max(320, Math.round(e.contentRect.width))));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

function Marker({ shape = "circle", x, y, color }) {
  if (shape === "square") return <rect x={x - 4} y={y - 4} width={8} height={8} rx={1.5} fill={color} className="mk" />;
  if (shape === "diamond") return <path d={`M${x},${y - 5}L${x + 5},${y}L${x},${y + 5}L${x - 5},${y}Z`} fill={color} className="mk" />;
  return <circle cx={x} cy={y} r={4} fill={color} className="mk" />;
}

export function Legend({ series }) {
  return <div className="chart-legend">{series.map((s) => (
    <span key={s.key}><svg width="22" height="10" aria-hidden="true">
      <line x1="1" x2="21" y1="5" y2="5" stroke={s.color} strokeWidth="2" strokeDasharray={s.dash || undefined} />
      <Marker shape={s.marker} x={11} y={5} color={s.color} /></svg>{s.label}</span>))}</div>;
}

// 折线（多系列）：x 为类别（月份），悬停显示十字线与各系列数值；y 轴按数据范围取整，不从 0 起
export function LineChart({ labels, series, format = num, tipFormat = format, tipExtra, height = 260, ariaLabel = "折线图" }) {
  const [hover, setHover] = useState(null);
  const [box, W] = useWidth();
  if (!labels.length) return <p className="hint">暂无数据</p>;
  const H = height, pad = { l: 52, r: 16, t: 16, b: 28 };
  const vals = series.flatMap((s) => s.values).filter((v) => v != null);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const step = niceStep((hi - lo || Math.abs(hi) || 1) / 4);
  lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  if (hi === lo) hi = lo + step;
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const slot = iw / labels.length;
  const x = (i) => pad.l + slot * (i + 0.5);
  const y = (v) => pad.t + ih - ((v - lo) / (hi - lo)) * ih;
  const ticks = Array.from({ length: Math.round((hi - lo) / step) + 1 }, (_, i) => lo + i * step);
  const every = Math.ceil(labels.length / 12);
  return (
    <div className="chart" ref={box} onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel}>
        {ticks.map((v, i) => (
          <g key={v}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} className={i === 0 ? "axis" : "grid"} />
            <text x={pad.l - 8} y={y(v) + 4} textAnchor="end" className="tick">{format(v)}</text>
          </g>))}
        {hover != null && <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={pad.t + ih} className="crosshair" />}
        {series.map((s) => {
          const pts = s.values.map((v, i) => (v == null ? null : [x(i), y(v)]));
          const d = pts.reduce((acc, p, i) => (p ? acc + `${acc && pts[i - 1] ? "L" : "M"}${p[0]},${p[1]}` : acc), "");
          return <g key={s.key}>
            <path d={d} fill="none" stroke={s.color} strokeWidth="2" strokeDasharray={s.dash || undefined} strokeLinejoin="round" />
            {pts.map((p, i) => p && (labels.length <= 16 || hover === i) && <Marker key={i} shape={s.marker} x={p[0]} y={p[1]} color={s.color} />)}
          </g>;
        })}
        {labels.map((l, i) => (
          <g key={l} onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={0}
            aria-label={`${l}：` + series.map((s) => `${s.label} ${format(s.values[i])}`).join("，")}>
            <rect x={x(i) - slot / 2} y={pad.t} width={slot} height={ih} className="hit" />
            {i % every === 0 && <text x={x(i)} y={H - 8} textAnchor="middle" className="tick">{l}</text>}
          </g>))}
      </svg>
      <Legend series={series} />
      {hover != null && (
        <div className="chart-tip" style={{ left: `${(x(hover) / W) * 100}%` }}>
          <b>{labels[hover]}</b>
          {series.map((s) => (
            <div className="tip-row" key={s.key}><i className="sw" style={{ background: s.color }} /><span>{s.label}</span><b>{tipFormat(s.values[hover])}</b></div>))}
          {tipExtra?.(hover)}
        </div>)}
    </div>
  );
}

// 横向分组条：每个类别一组（每个系列一条），右侧直接标数值；diverging 时以 0 为中线，正负分列两侧
export function GroupBars({ rows, series, format = num, diverging = false, tipExtra, labelWidth = 72, divergingLabels, showLegend = true }) {
  const [hover, setHover] = useState(null);
  if (!rows.length) return <p className="hint">暂无数据</p>;
  const all = rows.flatMap((r) => series.map((s) => r.values[s.key])).filter((v) => v != null);
  const max = Math.max(...all.map((v) => Math.abs(v)), 1e-9);
  const lo = diverging ? 0 : Math.min(0, ...all);
  const span = diverging ? max : Math.max(...all, 1e-9) - lo;
  const cols = { gridTemplateColumns: `${labelWidth}px 1fr 76px` };
  return (
    <div className="groupbars" onMouseLeave={() => setHover(null)}>
      {diverging && divergingLabels && (
        <div className="gb-axis" style={cols} aria-hidden="true">
          <span />
          <span className="gb-axis-labels"><span>{divergingLabels.left}</span><span>{divergingLabels.right}</span></span>
          <span />
        </div>)}
      {rows.map((r, i) => (
        <div className={"gb-row" + (hover === i ? " on" : "")} style={cols} key={r.name} tabIndex={0}
          onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)}
          aria-label={`${r.name}：` + series.map((s) => `${s.label} ${format(r.values[s.key])}`).join("，")}>
          <span className="barlist-label" title={r.name}>{r.name}</span>
          <span className={"gb-bars" + (diverging ? " div" : "")} aria-hidden="true">
            {series.map((s) => {
              const v = r.values[s.key];
              if (v == null) return <span key={s.key} className="gb-track" />;
              const w = (diverging ? Math.abs(v) / span / 2 : (v - lo) / span) * 100;
              const style = diverging
                ? { width: `${w}%`, background: s.color, [v >= 0 ? "left" : "right"]: "50%", borderRadius: v >= 0 ? "0 4px 4px 0" : "4px 0 0 4px" }
                : { width: `${Math.max(w, 0.5)}%`, background: s.color, left: 0 };
              return <span key={s.key} className="gb-track"><span className="gb-fill" style={style} /></span>;
            })}
          </span>
          <span className="gb-vals num">{series.map((s) => <span key={s.key} className={s.key === series[0].key ? "lead" : ""}>{format(r.values[s.key])}</span>)}</span>
          {hover === i && (
            <div className="chart-tip gb-tip">
              <b>{r.full || r.name}</b>
              {series.map((s) => (
                <div className="tip-row" key={s.key}><i className="sw" style={{ background: s.color }} /><span>{s.label}</span><b>{format(r.values[s.key])}</b></div>))}
              {tipExtra?.(r)}
            </div>)}
        </div>))}
      {showLegend && <Legend series={series.map((s) => ({ ...s, dash: undefined, marker: "square" }))} />}
    </div>
  );
}

// 纵向分组柱：每个类别（月份）一组，y 轴从 0 起，悬停显示各系列与差值
export function GroupColumns({ data, series, format = num, tipFormat = format, tipExtra, height = 240, ariaLabel = "分组柱状图" }) {
  const [hover, setHover] = useState(null);
  const [box, W] = useWidth();
  if (!data.length) return <p className="hint">暂无数据</p>;
  const H = height, pad = { l: 56, r: 8, t: 16, b: 28 };
  const max = Math.max(...data.flatMap((d) => series.map((s) => d.values[s.key] || 0)), 1);
  const step = niceStep(max / 4);
  const top = Math.ceil(max / step) * step;
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const slot = iw / data.length;
  const bw = Math.max(3, Math.min(18, (slot * 0.72 - 2 * (series.length - 1)) / series.length));
  const x = (i) => pad.l + slot * (i + 0.5);
  const y = (v) => pad.t + ih - (v / top) * ih;
  const every = Math.ceil(data.length / 12);
  return (
    <div className="chart" ref={box} onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel}>
        {Array.from({ length: top / step + 1 }, (_, i) => i * step).map((v) => (
          <g key={v}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} className={v === 0 ? "axis" : "grid"} />
            <text x={pad.l - 8} y={y(v) + 4} textAnchor="end" className="tick">{format(v)}</text>
          </g>))}
        {data.map((d, i) => {
          const gw = series.length * bw + (series.length - 1) * 2;
          return (
            <g key={d.label} className={hover === i ? "on" : ""} onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={0}
              aria-label={`${d.label}：` + series.map((s) => `${s.label} ${format(d.values[s.key])}`).join("，")}>
              <rect x={x(i) - slot / 2} y={pad.t} width={slot} height={ih} className="hit" />
              {series.map((s, j) => {
                const v = d.values[s.key];
                return v ? <path key={s.key} d={roundTop(x(i) - gw / 2 + j * (bw + 2), y(v), bw, y(0) - y(v), 3)} fill={s.color} className="gcol" /> : null;
              })}
              {i % every === 0 && <text x={x(i)} y={H - 8} textAnchor="middle" className="tick">{d.label}</text>}
            </g>);
        })}
      </svg>
      <Legend series={series.map((s) => ({ ...s, dash: undefined, marker: "square" }))} />
      {hover != null && (
        <div className="chart-tip" style={{ left: `${(x(hover) / W) * 100}%` }}>
          <b>{data[hover].label}</b>
          {series.map((s) => (
            <div className="tip-row" key={s.key}><i className="sw" style={{ background: s.color }} /><span>{s.label}</span><b>{tipFormat(data[hover].values[s.key])}</b></div>))}
          {tipExtra?.(data[hover])}
        </div>)}
    </div>
  );
}

// 饼图：parts = [{key, label, value, color}]，从顶部顺时针，扇区间留缝；labeled 时用引出线把「名称」+「占比」分两行标到饼图两侧、中心留空，并支持悬浮提示
export function PieChart({ parts, size = 176, centerLabel, centerSub, labeled = false, showLegend = true }) {
  const total = parts.reduce((a, p) => a + (p.value || 0), 0) || 1;
  const [hover, setHover] = useState(null);
  const [pos, setPos] = useState({ x: 0, y: 0 });
  // labeled：宽画布，饼图居中偏大，标签只占左右两侧，减少上下留白
  const W = labeled ? 360 : size;
  const H = labeled ? 200 : size;
  const cx = W / 2, cy = H / 2;
  const r = labeled ? 76 : size / 2 - 8;
  const pt = (deg, rad) => {
    const a = (deg * Math.PI) / 180;
    return [cx + rad * Math.sin(a), cy - rad * Math.cos(a)];
  };
  let acc = 0;
  const slices = parts.map((p) => {
    const start = (acc / total) * 360;
    acc += p.value || 0;
    return { ...p, start, end: (acc / total) * 360, share: p.value / total };
  }).filter((p) => p.value > 0);
  return (
    <div className="pie" onMouseMove={(e) => {
      const rect = e.currentTarget.getBoundingClientRect();
      setPos({ x: e.clientX - rect.left, y: e.clientY - rect.top });
    }} onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} style={labeled ? { width: "100%", maxWidth: 320, height: "auto" } : { width: size, height: size }} role="img"
        aria-label={parts.map((p) => `${p.label} ${Math.round((p.value / total) * 100)}%`).join("，")}>
        {slices.map((s, i) => {
          const [sx, sy] = pt(s.start, r), [ex, ey] = pt(s.end, r);
          const large = s.end - s.start > 180 ? 1 : 0;
          const mid = (s.start + s.end) / 2;
          const [mx, my] = pt(mid, r);
          const [lx, ly] = pt(mid, r + 8);
          const right = Math.sin((mid * Math.PI) / 180) >= 0;
          return (
            <g key={s.key} onMouseEnter={() => setHover(i)}>
              <path d={`M${cx},${cy} L${sx},${sy} A${r},${r} 0 ${large},1 ${ex},${ey} Z`} fill={s.color} stroke="var(--color-surface)" strokeWidth="2"
                style={{ cursor: "pointer" }} />
              {labeled && (
                <g>
                  <polyline points={`${mx},${my} ${lx},${ly} ${right ? lx + 8 : lx - 8},${ly}`} fill="none" stroke="var(--color-text-secondary)" strokeWidth="1" />
                  <text x={right ? lx + 12 : lx - 12} y={ly - 7} textAnchor={right ? "start" : "end"} dominantBaseline="central"
                    style={{ fontSize: 12, fill: "var(--color-text)" }}>{s.label}</text>
                  <text x={right ? lx + 12 : lx - 12} y={ly + 8} textAnchor={right ? "start" : "end"} dominantBaseline="central"
                    style={{ fontSize: 11, fill: "var(--color-text-secondary)" }}>{Math.round(s.share * 100)}%</text>
                </g>
              )}
            </g>
          );
        })}
        {!labeled && centerLabel && <text x={cx} y={centerSub ? cy - 6 : cy + 5} textAnchor="middle"
          style={{ fontSize: 22, fontWeight: 600, fill: "var(--color-text)" }}>{centerLabel}</text>}
        {!labeled && centerSub && <text x={cx} y={cy + 15} textAnchor="middle"
          style={{ fontSize: 12, fill: "var(--color-text-secondary)" }}>{centerSub}</text>}
      </svg>
      {hover != null && (
        <div className="chart-tip" style={{ left: pos.x, top: pos.y }}>
          <b>{slices[hover].label}</b>
          <div className="tip-row"><i className="sw" style={{ background: slices[hover].color }} /><span>占比</span><b>{Math.round(slices[hover].share * 100)}%</b></div>
          <div className="tip-row"><i className="sw" style={{ background: slices[hover].color }} /><span>SKU·月</span><b>{num(slices[hover].value)}</b></div>
        </div>
      )}
      {!labeled && showLegend && <div className="chart-legend">
        {parts.map((p) => <span key={p.key}><i className="sw" style={{ background: p.color }} />{p.label}</span>)}
      </div>}
    </div>
  );
}

// 100% 分段条：parts = [{key, label, value, color}]，占比标在图例里（段内白字在浅色段上对比度不够），段间留 2px 间隙
export function SplitBar({ parts, format = (v, t) => `${((v / t) * 100).toFixed(1)}%`, label }) {
  const t = parts.reduce((a, p) => a + p.value, 0) || 1;
  return (
    <div className="splitbar-wrap">
      <div className="splitbar" role="img" aria-label={(label ? `${label}：` : "") + parts.map((p) => `${p.label} ${format(p.value, t)}`).join("，")}>
        {parts.map((p) => p.value > 0 && (
          <span key={p.key} style={{ flexGrow: p.value, background: p.color }} title={`${p.label} ${num(p.value)}（${format(p.value, t)}）`} />))}
      </div>
      <div className="chart-legend">{parts.map((p) => (
        <span key={p.key}><i className="sw" style={{ background: p.color }} />{p.label} <b className="num">{format(p.value, t)}</b><span className="hint num">（{num(p.value)}）</span></span>))}</div>
    </div>
  );
}

// 分段按钮（视图 / 粒度切换）
export function SegGroup({ value, options, onChange, label }) {
  return (
    <div className="seg-group" role="group" aria-label={label}>
      {options.map(([k, l]) => <button key={k} type="button" aria-pressed={value === k} onClick={() => onChange(k)}>{l}</button>)}
    </div>
  );
}

function niceStep(raw) {
  const p = 10 ** Math.floor(Math.log10(raw || 1));
  for (const k of [1, 2, 2.5, 5, 10]) if (k * p >= raw) return k * p;
  return 10 * p;
}

function roundTop(x, y, w, h, r) {
  if (h <= 0) return "";
  r = Math.min(r, h, w / 2);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}
