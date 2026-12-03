"""
模型产物：离线训练/构建产出、线上只读使用的全部模型侧数据。

这里只定义结构，不做文件读写；加载由 fencang_core.io 负责
（迁移期从 V4 cache 目录读，第 5 步起从版本化的产物包读）。

与业务配置（model.AllocationConfig）的边界：
  · 产物 = 跟着模型版本走的东西：历史销量特征、GB 模型、混合权重网格、尺码分布、geo 因子、超参
  · 配置 = 业务随时可改的东西：仓库主数据、起分量、规则、开关
模型只在「训练时的仓」上出比例（model_codes）；仓的开关/迁移由规则层处理。
"""
from dataclasses import dataclass, field

import pandas as pd


@dataclass(frozen=True)
class HyperParams:
    pit_window: int = 12        # 自身历史窗口（月）
    pit_decay: float = 0.3      # 近月衰减
    data_lag: int = 1           # asof = 交货月 − 生产周期 − data_lag
    cat_window: int = 24        # 品类/全站比例窗口（月）
    self_weight: float = 0.7    # 老款：自身历史权重
    cat_weight: float = 0.3     # 老款：品类回退权重（单独存，不能写成 1−0.7，浮点不等）


@dataclass
class SizeDistribution:
    """仓内尺码分布：SKU 级优先，回退品类级（小类→中类→大类）。"""
    sku_dist: dict                      # (sku, model_code) -> {size: ratio}
    cat_dist: "pd.DataFrame | None"     # 品类级分布表，列含 level/dalei/zhonglei/xiaolei/size/<仓列>
    cat_columns: dict                   # model_code -> 品类级分布表里的仓列名，如 9037 -> "嘉定(9037)"

    def get(self, sku, wh_code, dalei="", zhonglei="", xiaolei=""):
        d = self.sku_dist.get((sku, int(wh_code)))
        if d:
            return d
        if self.cat_dist is None:
            return {}
        wh_col = self.cat_columns.get(wh_code)
        if wh_col is None:      # 新仓且未配置尺码参考仓
            return {}
        for level, col, val in [("小类", "xiaolei", xiaolei),
                                ("中类", "zhonglei", zhonglei),
                                ("大类", "dalei", dalei)]:
            sub = self.cat_dist[(self.cat_dist["level"] == level)
                                & (self.cat_dist[col] == val)]
            if sub.empty or wh_col not in sub.columns:
                continue
            sizes = {}
            for _, r in sub.iterrows():
                sz = str(r["size"])
                if sz in ("000", "nan", ""):
                    continue
                sizes[sz] = float(r.get(wh_col, 0) or 0)
            t = sum(sizes.values())
            if t > 0:
                return {s: v / t for s, v in sizes.items()}
        return {}


@dataclass
class ModelArtifact:
    version: str
    model_codes: list                   # 训练时的仓码，顺序 == 模型输出顺序
    code_to_name: dict                  # 训练时 仓码 -> 仓短名（权重网格、geo 因子按短名）
    monthly: pd.DataFrame               # 月 × SKU × 仓 销量（含 ym 列）
    latest_ym: int                      # 数据截止月（ym = 年*12 + 月）
    sku_meta: pd.DataFrame              # index=sku，列 first_entry_date/dalei/zhonglei/xiaolei
    sku_hist: dict                      # sku -> 该 SKU 的 monthly 子表
    gb_model: object                    # MultiOutputRegressor，输出顺序 == model_codes
    feat_cols: list
    encoders: dict
    ml_grid: dict                       # (仓短名, 大类) -> GB 混合权重
    ml_default: float
    sizes: SizeDistribution
    geo_factors: "dict | None" = None   # 仓短名 -> 有效因子（月均）；None = 产物里没有
    hp: HyperParams = HyperParams()
    _cat_cache: dict = field(default_factory=dict, repr=False)
    _site_cache: dict = field(default_factory=dict, repr=False)

    @property
    def model_names(self):
        return [self.code_to_name[c] for c in self.model_codes]

    def ym_label(self, ym):
        return f"{(int(ym) - 1) // 12}-{(int(ym) - 1) % 12 + 1:02d}"
