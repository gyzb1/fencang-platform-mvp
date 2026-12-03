"""
起分量兜底：同一交期该 SKU 下单量 ≤ 起分量时不做多仓拆分，只在 主仓/副仓 间分：
  副仓 = max(模型量, round(sub_min_share × 总量))，不超过总量；其余入主仓；其它仓归零。

副仓最低份额 27% 的出处：顺丰 lane 运费回测（V4 验证脚本/backtest_fallback_split.py），
天津就近发北方（约占电商需求 27%）比全塞奉贤更省运费。
主仓若已被仓合并规则撤出，改入承接仓。
"""


def apply(wh_totals, names, quantity, cfg, merge_rule):
    """wh_totals: {仓: 件数}（取整后）。返回兜底后的 {仓: 件数}。"""
    main_wh = merge_rule.to_wh if (merge_rule and cfg.main_wh == merge_rule.from_wh) else cfg.main_wh
    sub_model = wh_totals.get(cfg.sub_wh, 0)
    sub = max(sub_model, int(round(cfg.sub_min_share * int(quantity))))
    sub = min(sub, int(quantity))
    out = {n: 0 for n in names}
    out[cfg.sub_wh] = sub
    out[main_wh] = int(quantity) - sub
    return out
