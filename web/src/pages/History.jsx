// 发布记录：配置版本与操作日志。
import { useEffect, useState } from "react";

import { api, dt } from "../api.js";
import { Empty, LoadError, SkeletonRows } from "../components/ui.jsx";

export default function History() {
  const [tab, setTab] = useState("versions");
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const load = async () => {
    setData(null); setError("");
    try { setData(await (tab === "versions" ? api.versions() : api.audit())); } catch (e) { setError(e.message); }
  };
  useEffect(() => { load(); }, [tab]);  // eslint-disable-line react-hooks/exhaustive-deps
  const current = tab === "versions" && data?.length ? data[0].id : null;

  return (
    <div className="page">
      <div className="page-head"><div><h1>发布记录</h1><p>每次发布、应急变更都生成不可修改的配置版本；每次计算都记录它用的版本。</p></div></div>
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "versions"} onClick={() => setTab("versions")}>配置版本</button>
        <button role="tab" aria-selected={tab === "audit"} onClick={() => setTab("audit")}>操作日志</button>
      </div>
      <section className="card">
        {error ? <LoadError error={error} onRetry={load} /> : !data ? <SkeletonRows /> : data.length === 0 ? <Empty title="还没有记录" /> :
          tab === "versions" ? (
            <div className="table-wrap"><table className="table">
              <thead><tr><th style={{ width: 120 }}>版本</th><th style={{ width: 88 }}>类型</th><th style={{ width: 260 }}>依据</th><th>变更内容</th><th style={{ width: 96 }}>操作人</th><th className="num" style={{ width: 140 }}>时间</th></tr></thead>
              <tbody>{data.map((v) => (
                <tr key={v.id}>
                  <td><div className="row" style={{ flexWrap: "nowrap" }}><span className="cell-main nowrap">版本 {v.id}</span>{v.id === current && <span className="tag success">当前</span>}</div></td>
                  <td><span className={`tag ${v.kind === "应急" ? "danger" : v.kind === "发布" ? "primary" : ""}`}>{v.kind}</span></td>
                  <td>{v.note}</td>
                  <td className="cell-sub">{v.changes.length ? v.changes.map((c) => `${c.action}${c.section}「${c.key}」`).join("；") : "—"}</td>
                  <td className="nowrap">{v.author}</td><td className="num">{dt(v.created_at)}</td>
                </tr>))}</tbody>
            </table></div>
          ) : (
            <div className="table-wrap"><table className="table compact">
              <thead><tr><th className="num" style={{ width: 140 }}>时间</th><th style={{ width: 96 }}>操作人</th><th style={{ width: 140 }}>操作</th><th>对象</th><th>依据</th></tr></thead>
              <tbody>{data.map((a) => (
                <tr key={a.id}><td className="num">{dt(a.at)}</td><td className="nowrap">{a.user}</td><td className="nowrap">{a.action}</td><td>{a.target}</td>
                  <td className="cell-sub">{a.detail?.basis || a.detail?.note || ""}</td></tr>))}</tbody>
            </table></div>
          )}
      </section>
    </div>
  );
}
