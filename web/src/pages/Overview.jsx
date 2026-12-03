// 配置概览：选一个交货日，看那天各仓状态、生效的覆盖变更、规则引用解析和示意份额。
import { useEffect, useState } from "react";

import { api, pct, today } from "../api.js";
import { useConfig } from "../context.js";
import { Empty, Field, LoadError, Notice, SkeletonRows, StatusTag } from "../components/ui.jsx";

export default function Overview() {
  const { draft } = useConfig();
  const [on, setOn] = useState(today());
  const [source, setSource] = useState(draft.pending.length ? "draft" : "published");
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  const load = async () => {
    setData(null); setError("");
    try { setData(await api.preview(on, source)); } catch (e) { setError(e.message); }
  };
  useEffect(() => { load(); }, [on, source, draft]);  // eslint-disable-line react-hooks/exhaustive-deps

  const { errors, warnings } = draft.validation;
  const max = data ? Math.max(...data.shares.map((s) => Math.max(s.base, s.effective)), 0.01) : 1;
  return (
    <div className="stack-lg">
      <div className="tab-head">
        <div>
          <p>按交货日查看配置生效后的结果。仓状态、覆盖变更都按批次的交货日生效，不按计算日。</p>
        </div>
      </div>

      {errors.length > 0 && <Notice tone="danger" title={`草稿有 ${errors.length} 个问题，修正后才能发布`} items={errors} />}
      {warnings.length > 0 && <Notice tone="warning" title="草稿提示" items={warnings} />}

      <section className="card">
        <div className="card-body row" style={{ gap: 24, alignItems: "flex-end" }}>
          <Field label="交货日">
            <input type="date" className="input" style={{ width: 180 }} value={on} onChange={(e) => e.target.value && setOn(e.target.value)} />
          </Field>
          <Field label="配置来源">
            <div className="seg" role="group" aria-label="配置来源">
              <button aria-pressed={source === "published"} onClick={() => setSource("published")}>已发布（版本 {draft.latest_version}）</button>
              <button aria-pressed={source === "draft"} onClick={() => setSource("draft")}>草稿{draft.pending.length ? `（${draft.pending.length} 项未发布）` : ""}</button>
            </div>
          </Field>
        </div>
      </section>

      {error ? <section className="card"><LoadError error={error} onRetry={load} /></section>
        : !data ? <section className="card"><SkeletonRows rows={5} /></section> : <>
          <div className="grid2">
            <section className="card">
              <header><h2>各仓状态</h2><span className="hint">{data.on}</span></header>
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>仓库</th><th>仓组</th><th>状态</th><th>不参与分仓时份额去向</th></tr></thead>
                  <tbody>{data.warehouses.map((w) => (
                    <tr key={w.name}>
                      <td className="cell-main">{w.name}</td>
                      <td>{w.group || "—"}</td>
                      <td><StatusTag status={w.status} paused={w.paused} /></td>
                      <td>{w.participating ? (w.paused ? "替补仓" : "—") : (w.goes_to ? `转给 ${w.goes_to}` : "按比例分给其余仓")}</td>
                    </tr>))}</tbody>
                </table>
              </div>
            </section>

            <section className="card">
              <header><h2>示意份额</h2><span className="hint">基期 {data.base_window?.join(" ~ ")} 发货占比</span></header>
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>仓库</th><th>基期</th><th>生效后</th></tr></thead>
                  <tbody>{data.shares.map((s) => (
                    <tr key={s.name}>
                      <td className="cell-main">{s.name}</td>
                      <td><div className="bar-cell"><div className="bar muted" style={{ width: `${s.base / max * 100}%` }} /><span className="num">{pct(s.base)}</span></div></td>
                      <td><div className="bar-cell"><div className="bar" style={{ width: `${s.effective / max * 100}%` }} /><span className="num">{pct(s.effective)}</span></div></td>
                    </tr>))}</tbody>
                </table>
              </div>
              <p className="hint card-body" style={{ margin: 0 }}>
                只用来检查配置方向是否正确：实际分仓按每个款的模型比例计算，品类临时规则因品类而异，这里不计。
              </p>
            </section>
          </div>

          <section className="card">
            <header><h2>生效中的覆盖变更</h2></header>
            {data.transfers.length === 0
              ? <Empty title="这一天没有生效的覆盖变更" desc="在「覆盖区域」里新建，例如把某省从原仓改给新仓承接。" />
              : <div className="table-wrap"><table className="table">
                <thead><tr><th>变更</th><th>原发货仓</th><th>承接仓</th><th className="num">转出份额（示意）</th></tr></thead>
                <tbody>{data.transfers.map((t, i) => (
                  <tr key={i}><td className="cell-main">{t.label}</td><td>{t.from || "—"}</td><td>{t.to.join("、") || "—"}</td>
                    <td className="num">{pct(t.moved)}</td></tr>))}</tbody>
              </table></div>}
          </section>

          <section className="card">
            <header><h2>规则里引用的仓</h2><span className="hint">引用的仓停止分货后，自动改为其继任仓</span></header>
            <div className="table-wrap"><table className="table">
              <thead><tr><th>规则</th><th>字段</th><th>配置值</th><th>这一天实际</th></tr></thead>
              <tbody>{data.references.map((r, i) => (
                <tr key={i}><td className="cell-main">{r.item}</td><td>{r.field}</td><td>{r.configured}</td>
                  <td>{r.effective === r.configured ? r.effective : <span className="tag warning plain">{r.effective || "无可用仓"}</span>}</td></tr>))}</tbody>
            </table></div>
          </section>
        </>}
    </div>
  );
}
