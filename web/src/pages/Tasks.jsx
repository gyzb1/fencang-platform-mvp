// 计算记录：每一次计算（上传 / 海鼎接口 / 历史导入）的列表，可筛选；上传订单发起计算。
import { useEffect, useRef, useState } from "react";

import { api, dt, num } from "../api.js";
import { Icon } from "../components/icons.jsx";
import { Button, Empty, Field, LoadError, Modal, Notice, Select, SkeletonRows, useToast } from "../components/ui.jsx";

export function TaskStatus({ status }) {
  const tone = { 已完成: "success", 计算中: "primary", 失败: "danger" }[status] || "";
  return <span className={`tag ${tone}`}>{status}</span>;
}

function UploadModal({ onClose, onDone }) {
  const toast = useToast();
  const input = useRef(null);
  const [opts, setOpts] = useState(null);
  const [file, setFile] = useState(null);
  const [force, setForce] = useState([]);
  const [useInv, setUseInv] = useState(false);
  const [over, setOver] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.taskOptions().then((o) => { setOpts(o); setForce([]); }).catch((e) => setErr(e.message));
  }, []);
  const pick = (f) => {
    if (!f) return;
    if (!/\.(csv|xlsx?|xls)$/i.test(f.name)) { setErr("请选择 CSV / XLS / XLSX 格式的分仓订单信息表"); return; }
    setErr(""); setFile(f);
  };
  const submit = async () => {
    if (!file) { setErr("请先选择文件"); return; }
    setBusy(true);
    try {
      const r = await api.upload(file, { supplier_force_keys: force, use_inventory: useInv });
      toast("已提交计算，完成后可查看结果");
      onDone(r.id);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Modal title="上传订单计算" onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button>
      <Button kind="primary" loading={busy} onClick={submit}>开始计算</Button>
    </>}>
      <div className="form">
        {err && <Notice tone="danger" title="无法提交">{err}</Notice>}
        <div className={"dropzone" + (over ? " over" : "")} role="button" tabIndex={0}
          onClick={() => input.current.click()} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current.click()}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files[0]); }}>
          <Icon name="upload" size={24} />
          {file ? <span><b>{file.name}</b>（{(file.size / 1024).toFixed(0)} KB）· 点击更换</span>
            : <span><b>点击选择</b>或拖入海鼎导出的分仓订单信息表</span>}
          <span className="hint">支持 CSV / XLS / XLSX，最大 20MB</span>
          <input ref={input} type="file" accept=".csv,.xls,.xlsx" hidden onChange={(e) => pick(e.target.files[0])} />
        </div>
        {opts && <>
          <Field label="供应商直发" hint="勾选的规则生效：命中的批次不分仓，整批进指定仓">
            <div className="stack">{opts.supplier_rules.length === 0 ? <span className="hint">当前配置没有供应商直发规则</span>
              : opts.supplier_rules.map((r) => (
                <label key={r.key} className="check"><input type="checkbox" checked={force.includes(r.key)}
                  onChange={(e) => setForce(e.target.checked ? [...force, r.key] : force.filter((k) => k !== r.key))} />
                  {r.label}<span className="hint">（{r.suppliers.join("、")} → {r.wh}）</span></label>))}</div>
          </Field>
          <label className="check"><input type="checkbox" checked={useInv} onChange={(e) => setUseInv(e.target.checked)} />
            扣减各仓现有库存（按库存快照估算到货时的剩余库存，只补缺口）</label>
          <p className="hint" style={{ margin: 0 }}>按当前生效配置（版本 {opts.config_version}）计算。{!opts.engine_ready && "模型正在加载，第一单约需 30 秒。"}</p>
        </>}
      </div>
    </Modal>
  );
}

function readQuery() {
  const q = window.location.hash.split("?")[1] || "";
  return Object.fromEntries(new URLSearchParams(q));
}

export default function Tasks({ me }) {
  const init = readQuery();
  const [f, setF] = useState({ q: "", source: "", status: init.status || "", date_from: "", date_to: "" });
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);
  const size = 20;
  const load = async () => {
    setError("");
    try { setData(await api.tasks({ ...f, page, size })); } catch (e) { setError(e.message); }
  };
  useEffect(() => { load(); }, [page, f.source, f.status, f.date_from, f.date_to]);  // eslint-disable-line react-hooks/exhaustive-deps
  // 有计算中的任务时每 3 秒刷新
  useEffect(() => {
    if (!data?.items.some((x) => x.status === "计算中")) return undefined;
    const t = setTimeout(load, 3000);
    return () => clearTimeout(t);
  }, [data]);  // eslint-disable-line react-hooks/exhaustive-deps

  const set = (k) => (e) => { setPage(1); setF({ ...f, [k]: e.target.value }); };
  const pages = data ? Math.max(1, Math.ceil(data.total / size)) : 1;
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>计算记录</h1>
          <p>每一次分仓计算及其结果。点「详情」查看各仓分配、逐批明细和与现有系统的差异，用于复盘。</p>
        </div>
        {me.perms.includes("task_upload") &&
          <div className="actions"><Button kind="primary" onClick={() => setUploading(true)}><Icon name="upload" />上传订单计算</Button></div>}
      </div>

      <section className="card">
        <div className="filters">
          <Field label="搜索">
            <input className="input" style={{ width: 240 }} placeholder="订单号 / 文件名 / 任务号" value={f.q}
              onChange={(e) => setF({ ...f, q: e.target.value })} onKeyDown={(e) => e.key === "Enter" && (setPage(1), load())} />
          </Field>
          <Field label="来源">
            <Select width={120} value={f.source} onChange={(v) => { setPage(1); setF({ ...f, source: v }); }} ariaLabel="来源" options={[{ value: "", label: "全部" }, { value: "上传", label: "上传" }, { value: "接口", label: "接口" }, { value: "历史导入", label: "历史导入" }]} />
          </Field>
          <Field label="状态">
            <Select width={120} value={f.status} onChange={(v) => { setPage(1); setF({ ...f, status: v }); }} ariaLabel="状态" options={[{ value: "", label: "全部" }, { value: "已完成", label: "已完成" }, { value: "计算中", label: "计算中" }, { value: "失败", label: "失败" }]} />
          </Field>
          <Field label="计算日期从"><input type="date" className="input" value={f.date_from} onChange={set("date_from")} /></Field>
          <Field label="到"><input type="date" className="input" value={f.date_to} onChange={set("date_to")} /></Field>
          <Button onClick={() => { setPage(1); load(); }}>查询</Button>
          {(f.q || f.source || f.status || f.date_from || f.date_to) &&
            <Button kind="link" onClick={() => { setPage(1); setF({ q: "", source: "", status: "", date_from: "", date_to: "" }); }}>清空条件</Button>}
        </div>
        {error ? <LoadError error={error} onRetry={load} /> : !data ? <SkeletonRows rows={8} cols={7} /> :
          data.items.length === 0 ? <Empty title="没有符合条件的计算记录" desc="调整筛选条件，或上传订单发起一次计算。" /> : <>
            <div className="table-wrap"><table className="table">
              <thead><tr>
                <th>订单</th><th>状态</th><th>任务号 / 来源</th>
                <th className="num">件数</th><th className="num">SKU</th><th className="num">批次</th>
                <th className="num">交期</th><th className="num">计算时间</th><th className="ops">操作</th>
              </tr></thead>
              <tbody>{data.items.map((x) => (
                <tr key={x.id}>
                  <td><div className="cell-main">{x.order_nos.join("、") || "—"}</div><div className="cell-sub ellipsis" title={x.filename}>{x.filename}</div></td>
                  <td><TaskStatus status={x.status} />{x.status === "失败" && <div className="cell-sub field-error ellipsis" title={x.error}>{x.error}</div>}</td>
                  <td><div className="nowrap">{x.task_no}</div><div className="cell-sub">{x.source}{/^\d+$/.test(x.config_version) ? ` · 配置版本 ${x.config_version}` : ""}</div></td>
                  <td className="num">{num(x.stats.units)}</td>
                  <td className="num">{num(x.stats.skus)}</td>
                  <td className="num">{num(x.stats.batches)}</td>
                  <td className="num cell-sub">{x.stats.delivery_from ? (x.stats.delivery_from === x.stats.delivery_to ? x.stats.delivery_from : `${x.stats.delivery_from} ~ ${x.stats.delivery_to.slice(5)}`) : "—"}</td>
                  <td className="num">{dt(x.created_at)}</td>
                  <td className="ops">
                    <a className="btn link" href={`#/tasks/${x.id}`}>详情</a>
                    {x.status === "已完成" && <a className="btn link" href={api.downloadUrl(x.id)}>下载</a>}
                  </td>
                </tr>))}</tbody>
            </table></div>
            <div className="pager">
              <span>共 {num(data.total)} 条</span>
              <Button disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</Button>
              <span className="num">{page} / {pages}</span>
              <Button disabled={page >= pages} onClick={() => setPage(page + 1)}>下一页</Button>
            </div>
          </>}
      </section>
      {uploading && <UploadModal onClose={() => setUploading(false)} onDone={(id) => { window.location.hash = `#/tasks/${id}`; }} />}
    </div>
  );
}
