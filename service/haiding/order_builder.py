"""
海鼎订单明细 → 分仓 → 订单汇总 + SCCP 明细（推送给海鼎的内容）。

  1) 按 (订单编号, 款号, 确认交期按日) 分批，每批用自己的交货月独立跑分仓；
  2) 仓合计由 fencang_core.Allocator 算出；
  3) 尺码维持上传原尺码，按「尺码 × 仓」双边守恒铺开（biproportional_round）：
       · 每个尺码的跨仓之和 == 上传该尺码数量（业务按尺码对账）
       · 每个仓的各尺码之和 == 订单汇总该仓分配量
  4) cross_check 把 款 / 收货去向 / 尺码 三个维度都验一遍。

输入既可以是上传的 Excel（upload.read_upload_table），也可以是将来海鼎接口给的同版式明细。
V4 来源：order_excel.process_import_file / _cross_check。
"""
from datetime import date, datetime

import pandas as pd

from fencang_core.rounding import biproportional_round, fit_totals
from fencang_core.rules import supplier_force

from .columns import IMPORT_REQUIRED, QTY_TO_AMOUNT, UPLOAD_ALIASES, UPLOAD_TO_ORDER
from .upload import find_col


def _as_number(v):
    try:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return 0.0
        s = str(v).replace(",", "").strip()
        if s == "" or s.lower() in ("nan", "none"):
            return 0.0
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def _first_nonnull(series):
    for v in series:
        if v is None:
            continue
        if isinstance(v, float) and pd.isna(v):
            continue
        s = str(v).strip()
        if s and s.lower() not in ("nan", "none"):
            return v
    return None


def _int_sum(series):
    return int(round(sum(_as_number(v) for v in series)))


def build_orders(df, allocator, routes, use_inventory=False, inv_override=None,
                 supplier_force_keys=None, today=None):
    """df：上传/接口明细（原始列名）。routes：columns.routes(cfg)。

    supplier_force_keys：本次启用的供应商直发规则 key；空 = 一条都不启用。
    today：明细没有「下单日期」时 SCCP 用的日期，默认当天。
    """
    supplier_rules = allocator.cfg.supplier_rules
    force_keys = set(supplier_force_keys or ())
    if today is None:
        today = datetime.now()
    today = today.strftime("%Y-%m-%d") if isinstance(today, (date, datetime)) else str(today)

    cols = {name: find_col(df.columns, aliases) for name, aliases in UPLOAD_ALIASES.items()}
    missing = [name for name in IMPORT_REQUIRED if cols.get(name) is None]
    if missing:
        raise ValueError("上传表缺少必填列:" + "、".join(missing))

    order_col = cols["订单编号"]
    sku_col = cols["款号"]
    size_col = cols["尺码"]
    qty_col = cols["合计需求数量"]
    ship_col = cols["确认交期"]

    clean = df.copy()
    clean = clean[clean[order_col].notna() & clean[sku_col].notna()].copy()
    clean["__订单编号"] = clean[order_col].astype(str).str.strip()
    clean["__SKU"] = clean[sku_col].astype(str).str.strip()
    clean = clean[(clean["__订单编号"] != "") & (clean["__SKU"] != "")]
    clean = clean[(clean["__订单编号"].str.lower() != "nan") & (clean["__SKU"].str.lower() != "nan")]
    clean["__交期dt"] = pd.to_datetime(clean[ship_col], errors="coerce").dt.normalize()

    order_rows, sccp_rows, sku_summary, size_expect, warnings = [], [], [], [], []
    summary = {w: 0 for w in routes.wh_order}
    stats = {"total_sku": 0, "total_batch": 0, "mature_sku": 0, "new_sku": 0,
             "fallback_batch": 0, "out_of_range_batch": 0,
             "forced_batch": 0, "forced_units": 0}
    forced_detail = []
    seen_sku = set()

    for (order_no, sku, ship_dt), group in clean.groupby(
            ["__订单编号", "__SKU", "__交期dt"], dropna=False, sort=False):
        if pd.isna(ship_dt):
            warnings.append(f"订单 {order_no} / {sku}: 有 {len(group)} 行无有效确认交期,该批已跳过")
            continue
        delivery_ym = int(ship_dt.year) * 12 + int(ship_dt.month)
        ship_pydt = ship_dt.to_pydatetime()
        ship_label = ship_pydt.strftime("%Y-%m-%d")

        # 文本字段取首个非空，数量字段求和，金额字段计算得出
        values = {name: None for name in routes.header}
        for src, tgt in UPLOAD_TO_ORDER.items():
            col = cols.get(src)
            if col is not None:
                values[tgt] = _first_nonnull(group[col])
        values["订单编号"] = order_no
        values["SKU号"] = sku

        qty_sums = {}
        for src, (amount_col, tgt_qty_col) in QTY_TO_AMOUNT.items():
            col = cols.get(src)
            qty_sums[tgt_qty_col] = _int_sum(group[col]) if col is not None else 0
            values[tgt_qty_col] = qty_sums[tgt_qty_col]

        tag_price = _as_number(values["吊牌价"])
        unit_price = _as_number(values["采购单价"])
        for src, (amount_col, tgt_qty_col) in QTY_TO_AMOUNT.items():
            values[amount_col] = round(qty_sums[tgt_qty_col] * tag_price, 2)
        values["合计采购成本额"] = round(qty_sums["合计需求数量"] * unit_price, 2)

        total_qty = qty_sums["合计需求数量"]
        if total_qty <= 0:
            warnings.append(f"订单 {order_no} / {sku} / 交期 {ship_label}: 合计需求数量 ≤ 0,已跳过")
            continue

        values["确定发货日期"] = ship_pydt
        for k in ("要求交期", "上市日期"):
            if isinstance(values[k], str):
                v = pd.to_datetime(values[k], errors="coerce")
                if not pd.isna(v):
                    values[k] = v.to_pydatetime()

        factory_name = values.get("工厂")
        hit_rule = (supplier_force.match(supplier_rules, factory_name, enabled_keys=force_keys)
                    if force_keys else None)

        res = allocator.allocate(
            sku, total_qty, delivery_ym,
            dalei=str(values["大类"] or "").strip(),
            zhonglei=str(values["中类"] or "").strip(),
            xiaolei=str(values["小类"] or "").strip(),
            sizes=[],            # 按上传原尺码，下面自己拆
            use_inventory=use_inventory, inv_override=inv_override,
            force_wh=hit_rule.wh if hit_rule else None,
            brand=str(values.get("品牌") or "").strip(),
            delivery_date=ship_pydt.date(),
        )
        if hit_rule:
            stats["forced_batch"] += 1
            stats["forced_units"] += int(total_qty)
            forced_detail.append({
                "order_no": order_no, "sku": sku, "ship": ship_label,
                "factory": str(factory_name), "rule": hit_rule.label,
                "wh": hit_rule.wh, "order_col": hit_rule.order_col,
                "code": hit_rule.receive_code, "units": int(total_qty),
            })

        # 回填仓列：命中供应商规则的批次整批走规则自带的收货列，其余按各仓默认列
        for col in {r.order_col for r in routes.all}:
            values[col] = 0
        for wh in routes.wh_order:
            q = int(res["wh_totals"].get(wh, 0))
            col = hit_rule.order_col if (hit_rule and hit_rule.wh == wh) else routes.to_order_col[wh]
            values[col] = int(values.get(col) or 0) + q
            summary[wh] += q
        for blank in routes.blank_cols:
            values[blank] = None

        order_rows.append(values)
        sku_summary.append({"订单编号": order_no, "SKU": sku, "确认交期": ship_label,
                            "大类": str(values["大类"] or "").strip(),
                            "中类": str(values["中类"] or "").strip(),
                            "新老": "老款" if res["has_history"] else "新款",
                            "强制入仓": res.get("forced_wh") or "",
                            "仓合并": res.get("wh_merge_tag") or "",
                            "仓合并规则": res.get("wh_merge") or "",
                            **({"比例来源": f'{res["fallback"]["mode"]}·{res["fallback"]["level"]}'}
                               if res.get("fallback") else {}),
                            **{wh: int(res["wh_totals"].get(wh, 0)) for wh in routes.wh_order}})

        # ---- SCCP 明细：本批仓合计以订单汇总为准，仓内按上传尺码比例双边守恒拆分 ----
        biz_type = values.get("订货类型")
        season = values.get("产品上市季")
        desc = values.get("订货说明")
        factory = values.get("工厂")

        order_date_col = cols.get("下单日期")
        order_date_v = None
        if order_date_col is not None:
            v = _first_nonnull(group[order_date_col])
            if v is not None:
                ts = pd.to_datetime(v, errors="coerce")
                order_date_v = ts.to_pydatetime() if not pd.isna(ts) else v
        if order_date_v is None:
            order_date_v = today

        size_totals = {}
        for size, size_group in group.groupby(size_col, dropna=False, sort=False):
            sq = _int_sum(size_group[qty_col])
            if sq > 0:
                size_totals[size] = size_totals.get(size, 0) + sq
        if not size_totals:
            warnings.append(f"{order_no} / {sku} / 交期 {ship_label}: 无有效尺码数据,SCCP 跳过")
            continue
        sizes_list = list(size_totals.keys())
        size_qty = [int(size_totals[s]) for s in sizes_list]

        wh_list = [wh for wh in routes.wh_order if int(res["wh_totals"].get(wh, 0)) > 0]
        wh_qty_list = [int(res["wh_totals"].get(wh, 0)) for wh in wh_list]
        if sum(size_qty) != sum(wh_qty_list):
            warnings.append(
                f"{order_no} / {sku} / 交期 {ship_label}: 各尺码数量之和 {sum(size_qty)} "
                f"与合计需求数量 {sum(wh_qty_list)} 不一致,已按比例对齐后再分仓")
            size_qty = fit_totals(size_qty, sum(wh_qty_list))

        grid = biproportional_round(size_qty, wh_qty_list)
        for si, size in enumerate(sizes_list):
            size_expect.append({"order_no": order_no, "sku": sku, "ship": ship_label,
                                "size": size, "qty": size_qty[si]})

        for wj, wh in enumerate(wh_list):
            for si, size in enumerate(sizes_list):
                qty = grid[si][wj]
                if qty <= 0:
                    continue
                size_str = "" if (size is None or (isinstance(size, float) and pd.isna(size))) else str(size)
                sccp_rows.append([
                    biz_type,           # 业务类型 ← 订货类型
                    None,               # 预算项目号
                    season,             # 上市季 ← 产品上市季
                    None,               # 签收部门
                    None,               # 渠道
                    sku,                # 款号
                    size_str,           # 尺码 ← 上传尺码
                    int(qty),           # 采购申请数量
                    ship_pydt,          # 期望交期 ← 本批确认交期
                    None,               # 期货月
                    (hit_rule.sccp_name if (hit_rule and hit_rule.wh == wh)
                     else routes.to_sccp[wh]),   # 入仓地（命中规则的批次走规则去向）
                    None,               # 库位
                    order_no,           # 业务项目号 ← 订单编号
                    desc,               # 采购申请描述 ← 订货说明
                    factory,            # 成品供应商 ← 工厂
                    None,               # 明细备注
                    None,               # 下单人（明确留空）
                    order_date_v,       # 下单日期
                ])

        stats["total_batch"] += 1
        if sku not in seen_sku:
            seen_sku.add(sku)
            stats["total_sku"] += 1
            if res["has_history"]:
                stats["mature_sku"] += 1
            else:
                stats["new_sku"] += 1
        if not res.get("qfl_passed", True):
            stats["fallback_batch"] += 1
        if not res["feasible"]:
            stats["out_of_range_batch"] += 1
        fb = res.get("fallback")
        if fb:
            # 兜底比例的计数有发生才写（没发生时结果与 V4 字段完全一致）
            k = "ratio_fallback_batch" if fb["mode"] == "应急切换" else "degraded_batch"
            stats[k] = stats.get(k, 0) + 1
            if fb.get("error"):
                warnings.append(f"{order_no} / {sku} / 交期 {ship_label}: 模型比例出错，该批已降级为兜底比例"
                                f"（{fb['level']}）：{fb['error']}")

    checks = cross_check(order_rows, sccp_rows, routes, size_expect)
    return {
        "order_rows": order_rows,
        "sccp_rows": sccp_rows,
        "sku_summary": sku_summary,
        "summary": summary,
        "warnings": warnings,
        "stats": stats,
        "checks": checks,
        "forced_detail": forced_detail,
    }


def cross_check(order_rows, sccp_rows, routes, size_expect=None):
    """
    三个守恒：
      1. 款：该 SKU 在 SCCP 中采购申请数量之和 == 订单汇总该 SKU 合计需求数量
      2. 收货去向：SCCP 入仓地之和 == 订单汇总对应仓列之和（按去向核对，同一建模仓可能落两列）
      3. 尺码：每个 (订单,款号,交期,尺码) 在 SCCP 中跨仓之和 == 上传该尺码数量
    """
    sccp_by_sku = {}
    for r in sccp_rows:
        sccp_by_sku[r[5]] = sccp_by_sku.get(r[5], 0) + int(r[7])
    order_by_sku = {}
    for row in order_rows:
        s = row.get("SKU号")
        order_by_sku[s] = order_by_sku.get(s, 0) + int(row.get("合计需求数量") or 0)
    sku_mismatches = []
    for sku, order_total in order_by_sku.items():
        sccp_total = sccp_by_sku.get(sku, 0)
        if sccp_total != order_total:
            sku_mismatches.append({"sku": sku, "order_total": order_total,
                                   "sccp_total": sccp_total, "diff": sccp_total - order_total})

    sccp_by_wh = {v: 0 for v in routes.to_sccp.values()}
    for r in sccp_rows:
        sccp_by_wh[r[10]] = sccp_by_wh.get(r[10], 0) + int(r[7])
    wh_mismatches = []
    for route in routes.all:
        order_wh_total = sum(int(row.get(route.order_col) or 0) for row in order_rows)
        sccp_wh_total = sccp_by_wh.get(route.sccp, 0)
        if order_wh_total != sccp_wh_total:
            wh_mismatches.append({"wh": route.label, "order_col": route.order_col,
                                  "order_total": order_wh_total, "sccp_total": sccp_wh_total,
                                  "diff": sccp_wh_total - order_wh_total})

    size_mismatches = []
    if size_expect:
        sccp_by_size = {}
        for r in sccp_rows:
            ship = r[8].strftime("%Y-%m-%d") if hasattr(r[8], "strftime") else str(r[8])[:10]
            key = (str(r[12]), str(r[5]), ship, str(r[6]))
            sccp_by_size[key] = sccp_by_size.get(key, 0) + int(r[7])
        for e in size_expect:
            size_str = "" if (e["size"] is None or (isinstance(e["size"], float) and pd.isna(e["size"]))) else str(e["size"])
            key = (str(e["order_no"]), str(e["sku"]), e["ship"], size_str)
            got = sccp_by_size.get(key, 0)
            if got != int(e["qty"]):
                size_mismatches.append({"sku": e["sku"], "order_no": e["order_no"], "ship": e["ship"],
                                        "size": size_str, "upload_total": int(e["qty"]),
                                        "sccp_total": got, "diff": got - int(e["qty"])})

    return {
        "sku_match": len(sku_mismatches) == 0,
        "wh_match": len(wh_mismatches) == 0,
        "size_match": len(size_mismatches) == 0,
        "sku_mismatches": sku_mismatches,
        "wh_mismatches": wh_mismatches,
        "size_mismatches": size_mismatches,
        "sku_total": len(order_by_sku),
        "sku_bad": len(sku_mismatches),
        "wh_total": len(routes.all),
        "wh_bad": len(wh_mismatches),
        "size_total": len(size_expect or []),
        "size_bad": len(size_mismatches),
        "size_units": sum(int(e["qty"]) for e in (size_expect or [])),
        "size_bad_units": sum(abs(m["diff"]) for m in size_mismatches),
    }
