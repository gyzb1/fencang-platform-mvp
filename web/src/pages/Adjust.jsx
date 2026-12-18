// 调整分仓：迁仓、开仓、关仓、区域改判的高频操作都在这第一屏。
import { WarehouseStatusCard } from "./Warehouses.jsx";
import { CoverageChangesCard } from "./Coverage.jsx";
import { MergeRulesCard } from "./Rules.jsx";

export default function Adjust() {
  return (
    <div className="stack-lg">
      <div className="tab-head">
        <div><p>迁仓、开仓、关仓、区域改判，都在这里改。</p></div>
      </div>
      <WarehouseStatusCard />
      <CoverageChangesCard />
      <MergeRulesCard />
    </div>
  );
}
