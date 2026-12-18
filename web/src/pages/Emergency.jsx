// 应急措施：模型切换为兜底比例；暂停 / 恢复某仓分货。立即生效（不等发布），全部留痕。
import { useState } from "react";

import { api, today } from "../api.js";
import { useConfig } from "../context.js";
import { BasisModal, Button, Notice, StatusTag } from "../components/ui.jsx";
import { statusOn } from "./Warehouses.jsx";

const PARTICIPATING = ["爬坡", "正常", "迁出中"];

function backupsOf(snap, wh, on) {
  const ok = snap.warehouses.map((w) => w.name).filter((n) => n !== wh && PARTICIPATING.includes(statusOn(snap, n, on)) && !snap.paused.some((p) => p.wh === n));
  const w = snap.warehouses.find((x) => x.name === wh);
  const fixed = (w.backup || []).filter((n) => ok.includes(n));
  if (fixed.length) return [fixed, "指定替补仓"];
  const group = ok.filter((n) => w.group && snap.warehouses.find((x) => x.name === n).group === w.group);
  if (group.length) return [group, `同组（${w.group}）`];
  return [ok, "其余全部仓"];
}

function FallbackCard() {
  const { draft, run } = useConfig();
  const [acting, setActing] = useState(null);
  const fb = draft.snapshot.ratio_fallback || { active: null, fixed: {} };
  const on = !!fb.active;
  return (
    <section className="card">
      <header><h2>模型兜底</h2>
        {on ? <span className="tag danger">已切换为兜底比例</span> : <span className="tag success">使用模型比例</span>}
        <div className="actions">{on
          ? <Button kind="primary" onClick={() => setActing("off")}>切回模型</Button>
          : <Button kind="danger" onClick={() => setActing("on")}>切换为兜底比例</Button>}</div></header>
      <div className="card-body stack">
        {on && <Notice tone="danger" title={`${fb.active.since} 起全部计算使用兜底比例`}>{fb.active.reason}（{fb.active.by}）</Notice>}
        <p>模型异常（比例明显不对、新模型效果变差且来不及回退）时使用。兜底比例依次取：该 SKU 近 12 个月各仓销售占比 →
          品类（小类 → 中类 → 大类）近 12 个月占比 → 固定比例（在「基础设置」里配置）。迁仓、覆盖变更、应急暂停、起分量等规则照常生效。</p>
        <p className="hint">不切换时，单个批次模型出错也会自动降级为兜底比例，不影响整单；计算记录里会标明。</p>
      </div>
      {acting && <BasisModal danger={acting === "on"} title={acting === "on" ? "切换为兜底比例" : "切回模型"}
        confirmText={acting === "on" ? "切换为兜底比例" : "切回模型"}
        desc={acting === "on" ? "切换后，新提交的计算全部不用模型，改用兜底比例。已完成的计算不受影响。" : "切回后，新提交的计算重新使用当前生效模型。"}
        impact={acting === "on" && <Notice tone="warning">立即生效并生成新的配置版本；切换期间算出的任务都会标明用了兜底比例。</Notice>}
        onClose={() => setActing(null)}
        onConfirm={(reason) => run(() => api.switchFallback(acting === "on", reason),
          acting === "on" ? "已切换为兜底比例" : "已切回模型")} />}
    </section>
  );
}

export default function Emergency() {
  const { draft, run } = useConfig();
  const [acting, setActing] = useState(null);
  // 应急作用在已发布配置上：用草稿里的仓库列表展示，状态按今天
  const snap = draft.snapshot;
  const now = today();
  return (
    <div className="stack-lg">
      <div className="tab-head">
        <div><p>应急措施立即生效，不需要发布，全部记入配置版本与审计日志。</p></div>
      </div>
      <FallbackCard />
      {snap.paused.length > 0 && <Notice tone="danger" title={`${snap.paused.length} 个仓正在应急暂停`}
        items={snap.paused.map((p) => `${p.wh}：${p.since} 起，${p.reason}（${p.by}）`)} />}
      <section className="card">
        <header><h2>暂停仓库分货</h2></header>
        <div className="card-body"><p className="hint" style={{ margin: 0 }}>仓库突然不能收货（爆仓、停电、盘点）时使用；暂停期间该仓份额转给替补仓。</p></div>
        <div className="table-wrap"><table className="table">
          <thead><tr><th>仓库</th><th>今天状态</th><th>暂停后份额转给</th><th>暂停信息</th><th className="ops">操作</th></tr></thead>
          <tbody>{snap.warehouses.map((w) => {
            const st = statusOn(snap, w.name, now);
            const p = snap.paused.find((x) => x.wh === w.name);
            const [to, how] = backupsOf(snap, w.name, now);
            const can = PARTICIPATING.includes(st);
            return (
              <tr key={w.name}>
                <td className="cell-main">{w.name}</td>
                <td><StatusTag status={st} paused={!!p} /></td>
                <td>{can ? <>{to.join("、") || "无可用仓"}<div className="cell-sub">{how}</div></> : "—（当前不参与分仓）"}</td>
                <td className="cell-sub">{p ? `${p.since} 起 · ${p.reason} · ${p.by}` : "—"}</td>
                <td className="ops">{p
                  ? <Button onClick={() => setActing({ wh: w.name, resume: true })}>恢复分货</Button>
                  : <Button kind="danger" disabled={!can || to.length === 0} onClick={() => setActing({ wh: w.name, resume: false, to })}>暂停分货</Button>}</td>
              </tr>);
          })}</tbody>
        </table></div>
      </section>
      {acting && <BasisModal danger={!acting.resume} title={acting.resume ? `恢复 ${acting.wh} 分货` : `暂停 ${acting.wh} 分货`}
        confirmText={acting.resume ? `恢复 ${acting.wh}` : `暂停 ${acting.wh}`}
        desc={acting.resume ? `恢复后，新提交的计算重新给 ${acting.wh} 分货。` : `暂停后，新提交的计算不再给 ${acting.wh} 分货，份额转给：${acting.to.join("、")}。已完成的计算不受影响。`}
        impact={!acting.resume && <Notice tone="warning">立即生效并生成新的配置版本；草稿里未发布的其他变更保持不变。</Notice>}
        onClose={() => setActing(null)}
        onConfirm={(reason) => run(() => (acting.resume ? api.resume(acting.wh, reason) : api.pause(acting.wh, reason)),
          acting.resume ? `已恢复 ${acting.wh} 分货` : `已暂停 ${acting.wh} 分货`)} />}
    </div>
  );
}
