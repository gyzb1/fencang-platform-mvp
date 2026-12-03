"""
分仓主流程：单个「款 × 交期」批次 → 各仓件数（+ 仓内尺码）。

  asof = 交货月 − 生产周期 − data_lag（超出数据范围夹到最新月，feasible=False）
  模型比例(ratio.base_ratio)；应急切换或该批模型出错时改用兜底比例(fallback.ratio)
    → geo 去偏差 → 地区归属权重
    → 仓生命周期（不参与分仓的仓转给继任仓） → 仓合并 → 覆盖变更（区域承接） → 应急暂停
    → 库存净需求(可选) → 供应商直发(短路)
    → largest-remainder 取整 → 起分量兜底
    → 仓内尺码拆分

仓的维度：模型训练时的仓在前（顺序 == 模型输出顺序），配置里模型没有的仓（新仓）接在后面，
它们的模型比例为 0，份额来自覆盖变更。生命周期、覆盖变更按批次交货日判断；
规则里引用的仓若已停止分货，按继任仓解析（Allocator.resolve）。

V4 来源：allocation_service.AllocationService.allocate。没有新仓、仓状态、覆盖变更、应急暂停时，
计算顺序与浮点运算与 V4 逐行一致，由 tests/golden 逐件回归保证。
"""
from dataclasses import replace
from datetime import date

import numpy as np

from . import fallback
from .inventory import InventorySnapshot, net_need
from .model import ProductMaster
from .ratio import base_ratio
from .rounding import largest_remainder
from .rules import (coverage_transfer, geo_debias, lifecycle, qfl_fallback, region_weight,
                    supplier_force, warehouse_change)
from .sizes import split_sizes


def ym_first_day(ym):
    ym = int(ym)
    return date((ym - 1) // 12, (ym - 1) % 12 + 1, 1)


class Allocator:
    def __init__(self, artifact, config, inventory=None, products=None):
        self.art = artifact
        self.cfg = config
        self.inv = inventory or InventorySnapshot()
        self.products = products or ProductMaster()
        model_names = artifact.model_names
        missing = [n for n in model_names if n not in config.warehouse_names]
        if missing:
            # 模型给这些仓出比例，配置里必须有它们（哪怕已关闭），否则份额无处可去
            raise ValueError(f"模型仓 {missing} 不在仓库配置里；已关闭的仓也要保留并配置继任仓")
        extra = [w for w in config.warehouses if w.name not in model_names]
        self.names = model_names + [w.name for w in extra]
        self.codes = list(artifact.model_codes) + [w.model_code for w in extra]
        self.n_extra = len(extra)
        by_name = {w.name: w for w in config.warehouses}
        code_of = dict(zip(self.names, self.codes))
        # 尺码分布用的仓码：新仓借用尺码参考仓
        self.size_codes = [code_of[by_name[n].size_profile] if by_name[n].size_profile else code_of[n]
                           for n in self.names]
        self.region_vec = region_weight.weight_vector(config.region_weight, self.names)

    def lead_of(self, dalei):
        return self.cfg.lead_months.get(str(dalei).strip(), self.cfg.default_lead)

    def resolve(self, name, on):
        """规则里引用的仓 → 实际承接的仓（继任链 + 应急暂停的第一替补）。"""
        x = self.cfg.resolve(name, on)
        if x is not None and x in self.cfg.paused:
            backups = lifecycle.backups_of(self.cfg, x, self.names, on)
            x = backups[0] if backups else None
        return x

    def _merge_rule(self, sku, dalei, brand, on):
        rule = warehouse_change.match(self.cfg.merge_rules, dalei, self.products.is_kids(sku, brand))
        if rule is None:
            return None
        src, dst = self.cfg.resolve(rule.from_wh, on), self.cfg.resolve(rule.to_wh, on)
        if src is None or dst is None or src == dst:
            return None
        if (src, dst) == (rule.from_wh, rule.to_wh):
            return rule
        return replace(rule, from_wh=src, to_wh=dst)

    def ratio(self, sku, dalei, zhonglei, xiaolei, asof, brand="", apply_rules=True, on=None):
        """模型比例 + 比例层规则。线上分仓与离线回测共用。

        on：判断仓状态、覆盖变更生效的日期（批次交货日）；None 表示按配置的最终状态。
        返回 (比例向量, 有无自身历史, geo 是否施用, 地区权重是否施用, 命中的仓合并规则, 过程记录)。
        apply_rules=False 只返回模型比例（回测评估模型本身时用）。
        """
        trace = {"succession": [], "transfers": [], "paused": [], "fallback": None}
        fb = self.cfg.fallback
        error = None
        if not fb.active:
            try:
                r, has_history = base_ratio(self.art, sku, dalei, zhonglei, xiaolei, asof)
                if fallback.model_ratio_invalid(r):
                    error = "模型比例无效（含空值或合计为 0）"
            except Exception as e:      # 单批模型出错：该批降级，不阻塞整单
                error = f"{type(e).__name__}: {e}"[:200]
        if fb.active or error:
            r, has_history, info = fallback.ratio(self.art, self.names, sku, dalei, zhonglei, xiaolei, asof,
                                                  fb.window, fb.fixed)
            trace["fallback"] = {"mode": "应急切换" if fb.active else "自动降级",
                                 **info, **({"error": error} if error else {}),
                                 **({"reason": fb.reason} if fb.active and fb.reason else {})}
        elif self.n_extra:
            r = np.concatenate([r, np.zeros(self.n_extra)])
        if not apply_rules:
            return r, has_history, False, False, None, trace
        r, geo_applied = geo_debias.apply(r, self.names, self.art.geo_factors, self.cfg.geo, dalei)
        r, region_applied = region_weight.apply(r, self.region_vec)
        r, trace["succession"] = lifecycle.succession(r, self.names, self.cfg, on)
        merge_rule = self._merge_rule(sku, dalei, brand, on)
        r = warehouse_change.apply(r, self.names, merge_rule)
        r, trace["transfers"] = coverage_transfer.apply(r, self.names, self.cfg, on)
        r, trace["paused"] = lifecycle.pause(r, self.names, self.cfg, on)
        return r, has_history, geo_applied, region_applied, merge_rule, trace

    def allocate(self, sku, quantity, delivery_ym, dalei="", zhonglei="", xiaolei="",
                 lead=None, sizes=None, use_inventory=False, inv_override=None,
                 force_wh=None, brand="", delivery_date=None):
        art, cfg, names = self.art, self.cfg, self.names
        sku = str(sku).strip()
        quantity = int(quantity)
        on = delivery_date or ym_first_day(delivery_ym)
        meta = art.sku_meta.loc[sku] if sku in art.sku_meta.index else None
        if not dalei and meta is not None:
            dalei = meta["dalei"]
        if not zhonglei and meta is not None:
            zhonglei = meta["zhonglei"]
        if not xiaolei and meta is not None:
            xiaolei = meta["xiaolei"]
        if lead is None:
            lead = self.lead_of(dalei)
        asof_intended = int(delivery_ym) - int(lead) - art.hp.data_lag
        feasible = asof_intended <= art.latest_ym
        asof = min(asof_intended, art.latest_ym)

        # 起分量只做记录，不提前返回：先按模型算完，再看是否走兜底
        qfl, qfl_basis = cfg.qfl.lookup(dalei, zhonglei, xiaolei)
        qfl_passed = quantity > qfl

        r, has_history, geo_applied, region_applied, merge_rule, trace = self.ratio(
            sku, dalei, zhonglei, xiaolei, asof, brand, on=on)

        ratio_used = r
        leftover = {n: 0.0 for n in names}
        net_info = None
        if use_inventory:
            ratio_used, leftover, net_info = net_need(
                art, self.inv, sku, r, quantity, delivery_ym, dalei, inv_override,
                names=names, codes=self.codes)

        forced_wh = None
        if force_wh:
            target = self.resolve(str(force_wh).strip(), on)
            if target is None:
                raise ValueError(f"供应商直发目标仓 {force_wh} 已停止分货且没有可用的继任仓")
            forced_wh = supplier_force.resolve_target(target, names, merge_rule)
            ratio_used = supplier_force.one_hot(names, forced_wh)

        alloc = largest_remainder(ratio_used, quantity)
        wh_totals = {names[i]: int(alloc[i]) for i in range(len(names))}

        if not qfl_passed and forced_wh is None:
            fb = cfg.qfl_fallback
            main, sub = self.resolve(fb.main_wh, on), self.resolve(fb.sub_wh, on)
            if (main, sub) != (fb.main_wh, fb.sub_wh):
                if main is None:
                    main, sub = sub, None
                fb = replace(fb, main_wh=main, sub_wh=sub if sub is not None else main)
            wh_totals = qfl_fallback.apply(wh_totals, names, quantity, fb, merge_rule)

        rows = []
        for i, wcode in enumerate(self.size_codes):
            q = int(wh_totals.get(names[i], 0))
            if q <= 0:
                continue
            szmap = split_sizes(art.sizes, sku, wcode, q, dalei, zhonglei, xiaolei, set(sizes or []))
            if szmap:
                for sz, sq in szmap.items():
                    rows.append({"SKU": sku, "大类": dalei, "仓": names[i], "尺码": sz, "分配量": sq})
            else:
                rows.append({"SKU": sku, "大类": dalei, "仓": names[i], "尺码": "(未分尺码)", "分配量": q})
        res = {
            "sku": sku, "大类": dalei, "中类": zhonglei, "小类": xiaolei,
            "quantity": quantity, "lead": int(lead),
            "delivery_ym": art.ym_label(delivery_ym),
            "asof": art.ym_label(asof),
            "has_history": has_history, "feasible": feasible,
            "wh_totals": wh_totals, "rows": rows,
            "ratios": {names[i]: round(float(r[i]), 4) for i in range(len(names))},
            "used_inventory": use_inventory, "leftover": leftover, "net_need": net_info,
            "qfl": int(qfl), "qfl_basis": qfl_basis, "qfl_passed": qfl_passed,
            "geo_debias": geo_applied,
            "region_reweight": region_applied,
            "region_reweight_mode": cfg.region_weight.mode if region_applied else None,
            "forced_wh": forced_wh,
            "wh_merge": merge_rule.label if merge_rule else None,
            "wh_merge_tag": merge_rule.tag if merge_rule else None,
        }
        # 生命周期 / 覆盖变更 / 应急暂停 / 兜底比例的过程记录：有发生才写，没发生时结果与 V4 字段完全一致
        res.update({k: v for k, v in trace.items() if v})
        return res
