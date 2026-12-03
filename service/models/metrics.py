"""
回测评测指标：读 offline/evaluate/backtest.py 的输出目录，整理成页面用的报表。训练回测与单独回测共用。

  满足率       1 − Σ|分配 − 实际| ÷ Σ实际 ÷ 2：分到的货里，有多少正好落在了卖出它的仓
  错配件数     Σ|分配 − 实际| ÷ 2：分错仓、需要跨仓发货或调拨的件数
  总量偏差     (Σ分配 − Σ实际) ÷ Σ实际，按仓：正 = 分多（积压），负 = 分少（缺货）
  跨仓运费     缺货件数 × 该仓跨仓溢价（元/件，顺丰运费明细估算）
  SKU 胜负     逐 SKU·月比较绝对差异：模型更准 / 持平 / 对照更准
  SKU 平均满足率  每个 SKU·月 的满足率取平均（不按销量加权），看改善是否只来自大单品

只在现有系统可比的行（2025 年有库存记录的 SKU）上计算。给了对照模型（base）时，同一份数据上的结果并进
每一行的 baseline* 字段。
"""
from pathlib import Path

import pandas as pd

CSV = {"encoding": "utf-8-sig"}


def _sat(abs_, act):
    return 1 - abs_ / act / 2 if act else None


def _rows(df, key):
    out = []
    for _, x in df.iterrows():
        act = float(x["实际销量"])
        out.append({"key": str(x[key]) if key else "合计", "actual": int(act),
                    "model": _sat(float(x["模型绝对差异"]), act), "current": _sat(float(x["现有绝对差异"]), act),
                    "model_alloc": int(x["模型分配"]), "current_alloc": int(x["现有分配"]),
                    "model_abs": int(x["模型绝对差异"]), "current_abs": int(x["现有绝对差异"])})
    return out


def _tables(d):
    return {"overall": _rows(pd.read_csv(d / "overall.csv", **CSV), None)[0],
            "by_month": _rows(pd.read_csv(d / "by_month.csv", **CSV), "月份"),
            "by_wh": _rows(pd.read_csv(d / "by_wh.csv", **CSV), "仓"),
            "by_dalei": _rows(pd.read_csv(d / "by_dalei.csv", **CSV), "大类")}


def _cost(d):
    p = d / "cost_a.csv"
    if not p.exists():
        return None
    c = pd.read_csv(p, **CSV)
    return [{"key": str(r["月份"]), "model": int(r["模型"]), "current": int(r["现有"])} for _, r in c.iterrows()]


def _detail(d):
    files = sorted((Path(d) / "明细").glob("*.csv"))
    if not files:
        return None
    df = pd.concat([pd.read_csv(f, **CSV, usecols=["SKU", "仓", "模型分配", "实际销量", "现有系统分配"]).assign(月=f.stem)
                    for f in files], ignore_index=True)
    return df[df["现有系统分配"].notna()]


def _wins(a, b, w):
    win, tie = a < b, a == b
    n = len(a) or 1
    tw = float(w.sum()) or 1.0
    return {"win": int(win.sum()), "tie": int(tie.sum()), "lose": int((~win & ~tie).sum()), "n": int(len(a)),
            "win_share": float(win.sum() / n), "win_units_share": float(w[win].sum()) / tw,
            "lose_share": float((~win & ~tie).sum() / n)}


def _sku(d, base=None):
    df = _detail(d)
    if df is None or df.empty:
        return None
    df = df.assign(m=(df["模型分配"] - df["实际销量"]).abs(), c=(df["现有系统分配"] - df["实际销量"]).abs())
    cols = {"m": "sum", "c": "sum", "实际销量": "sum"}
    if base is not None:
        b = _detail(base)
        if b is not None:
            df = df.merge(b[["SKU", "仓", "月", "模型分配"]].rename(columns={"模型分配": "基线分配"}),
                          on=["SKU", "仓", "月"], how="left")
            df["b"] = (df["基线分配"] - df["实际销量"]).abs()
            cols["b"] = "sum"
    g = df.groupby(["月", "SKU"]).agg(cols)
    g = g[g["实际销量"] > 0]
    act = g["实际销量"]
    out = {"sku_months": int(len(g)), "vs_current": _wins(g["m"], g["c"], act),
           "model_mean": float((1 - g["m"] / act / 2).mean()), "current_mean": float((1 - g["c"] / act / 2).mean())}
    if "b" in g:
        ok = g["b"].notna()
        out["vs_baseline"] = _wins(g.loc[ok, "m"], g.loc[ok, "b"], act[ok])
        out["baseline_mean"] = float((1 - g.loc[ok, "b"] / act[ok] / 2).mean())
    return out


def report(d, base=None):
    """回测输出目录 → {overall, by_month, by_wh, by_dalei, cost, sku}；base = 对照模型在同一份数据上的输出目录。"""
    d = Path(d)
    base = Path(base) if base and (Path(base) / "overall.csv").exists() else None
    rep = {**_tables(d), "cost": _cost(d), "sku": _sku(d, base), "metrics": 2}
    if base is None:
        return rep
    bt = _tables(base)
    rep["overall"].update(baseline=bt["overall"]["model"], baseline_alloc=bt["overall"]["model_alloc"],
                          baseline_abs=bt["overall"]["model_abs"])
    for k in ("by_month", "by_wh", "by_dalei"):
        bm = {x["key"]: x for x in bt[k]}
        for x in rep[k]:
            y = bm.get(x["key"]) or {}
            x.update(baseline=y.get("model"), baseline_alloc=y.get("model_alloc"), baseline_abs=y.get("model_abs"))
    bc = {x["key"]: x["model"] for x in (_cost(base) or [])}
    for x in rep["cost"] or []:
        x["baseline"] = bc.get(x["key"])
    return rep


def as_baseline(rep):
    """训练报表里「对照模型」那一侧，改写成以它为主角的报表（初始模型页借用训练里的对照回测）。"""
    def pick(x):
        return {"key": x["key"], "actual": x["actual"], "model": x.get("baseline"), "current": x["current"],
                "model_alloc": x.get("baseline_alloc"), "current_alloc": x.get("current_alloc"),
                "model_abs": x.get("baseline_abs"), "current_abs": x.get("current_abs")}
    return {"overall": pick(rep["overall"]), **{k: [pick(x) for x in rep[k]] for k in ("by_month", "by_wh", "by_dalei")},
            "cost": [{"key": x["key"], "model": x.get("baseline"), "current": x["current"]} for x in rep.get("cost") or []
                     if x.get("baseline") is not None] or None,
            "sku": None}
