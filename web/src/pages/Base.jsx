// 基础设置：建仓时填一次、平时不用碰的地基与参数。全部折叠，点标题展开要改的。
import { useState } from "react";

import { useConfig } from "../context.js";
import { OrderColumnsCard } from "./Warehouses.jsx";
import { CoverageMapCard } from "./Coverage.jsx";
import { SupplierRulesCard, QflFallbackCard, FallbackFixedCard, LeadCard } from "./Rules.jsx";

function FoldCard({ title, desc, count, children }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="card">
      <header onClick={() => setOpen(!open)} style={{ cursor: "pointer" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          <span style={{ color: "var(--muted-foreground)", fontSize: 13 }}>{open ? "▾" : "▸"}</span>
          <h2 style={{ margin: 0 }}>{title}</h2>
          {desc && <span className="hint">{desc}</span>}
        </div>
        {count && <span className="tag plain">{count}</span>}
      </header>
      {open && <div className="card-body">{children}</div>}
    </section>
  );
}

export default function Base() {
  const { draft } = useConfig();
  const snap = draft?.snapshot;
  return (
    <div className="stack-lg">
      <div className="tab-head">
        <div><p>建仓时填一次、平时不用碰的地基与参数。点标题展开要改的。</p></div>
      </div>
      <FoldCard title="订单列清单" desc="导出订单表时各仓记到哪一列" count={`${snap?.order_wh_columns.length ?? 0} 列`}>
        <OrderColumnsCard />
      </FoldCard>
      <FoldCard title="现行覆盖表" desc="区域 → 仓组 的现行对照" count={`${snap?.coverage.length ?? 0} 条区域`}>
        <CoverageMapCard />
      </FoldCard>
      <FoldCard title="供应商直发" desc="某供应商整批直达某仓" count={`${snap?.supplier_rules.length ?? 0} 条规则`}>
        <SupplierRulesCard />
      </FoldCard>
      <FoldCard title="兜底规则" desc="模型算不了或量太小时怎么分">
        <div className="grid-2">
          <QflFallbackCard />
          <FallbackFixedCard />
        </div>
      </FoldCard>
      <FoldCard title="生产周期" desc="各品类下单到交货的月数">
        <LeadCard />
      </FoldCard>
    </div>
  );
}
