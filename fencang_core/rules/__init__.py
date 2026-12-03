"""
规则层：模型比例之后、取整之前，逐层施用业务规则。施用顺序（allocator.allocate）：

  模型比例 → geo_debias → region_weight
         → lifecycle.succession(停止分货的仓转继任仓) → warehouse_change(仓合并)
         → coverage_transfer(区域承接) → lifecycle.pause(应急暂停)
         → 库存净需求 → supplier_force(供应商直发，短路) → 取整 → qfl_fallback(起分量兜底)

每层只依赖 model.AllocationConfig 里的配置，不读文件、不读环境变量。
"""
