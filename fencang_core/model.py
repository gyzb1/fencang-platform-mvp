"""
业务配置的数据结构（与存储无关）。

core 只认这些结构：来源可以是种子文件（迁移期）、数据库（配置中心上线后），
计算逻辑不关心。所有原先写死在 V4 代码/环境变量里的业务参数都收敛到这里。
"""
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

# 仓库生命周期。只有 PARTICIPATING 里的状态参与分仓；其余状态的份额按继任仓 / 替补仓转出。
STATUSES = ("筹备", "爬坡", "正常", "迁出中", "停止分货", "关闭")
PARTICIPATING = frozenset({"爬坡", "正常", "迁出中"})
DEFAULT_STATUS = "正常"      # 初始状态缺省值（兼容迁移期种子配置里的现有仓）


@dataclass(frozen=True)
class Warehouse:
    """仓库主数据。

    name         内部短名，如「嘉定」
    model_code   历史销量/模型里的仓码（模型按它出比例）
    receive_code 收货仓码（对外下单用）
    order_col    海鼎「订单汇总」里的仓列名
    sccp_name    海鼎「SCCP 明细」里的入仓地名称
    group        所属仓组（覆盖区域按组配置，如 上海 = 嘉定 + 奉贤）
    successor    继任仓：本仓不再参与分仓后（停止分货 / 关闭），份额和所有引用本仓的规则都转给它
    backup       替补仓：应急暂停本仓时份额转给它们（按当前比例分摊）；为空时用同组其他仓
    size_profile 尺码参考仓：本仓没有尺码历史时（新仓）借用该仓的尺码分布
    initial_status 第一条状态记录生效之前的状态：现有仓为「正常」，配置中心新建的仓为「筹备」
    """
    name: str
    model_code: int
    receive_code: int
    order_col: str
    sccp_name: str
    group: str = ""
    successor: Optional[str] = None
    backup: tuple = ()
    size_profile: Optional[str] = None
    initial_status: str = DEFAULT_STATUS


@dataclass(frozen=True)
class WarehouseStatusChange:
    """仓状态变更：从 effective（按批次交货日判断）起，wh 进入 status。"""
    wh: str
    status: str
    effective: date
    basis: str = ""


@dataclass(frozen=True)
class CoverageTransfer:
    """覆盖变更施用到分仓比例的形式：从 effective 起，from_wh 份额的 share 转给 to_whs。

    share 由配置中心按「from_wh 发往被转区域的件数 ÷ from_wh 总发货」预先算好；
    to_whs 有多个仓时（承接方是仓组）按它们当前比例分摊，当前比例都为 0 则均分。
    一次覆盖变更（区域 R 由仓组改给仓 W）会展开成每个原发货仓一条。
    """
    key: str
    label: str
    from_wh: str
    to_whs: tuple
    share: float
    effective: date
    region: str = ""


@dataclass(frozen=True)
class QflTable:
    """起分量：小类精确 → 中类兜底 → 默认值。"""
    by_xiaolei: dict          # (大类, 中类, 小类) -> int
    by_zhonglei: dict         # (大类, 中类) -> int
    default: int = 2000

    def lookup(self, dalei, zhonglei, xiaolei):
        """返回 (起分量, 匹配依据描述)。"""
        dl = str(dalei or "").strip()
        zl = str(zhonglei or "").strip()
        xl = str(xiaolei or "").strip()
        if xl:
            v = self.by_xiaolei.get((dl, zl, xl))
            if v is not None:
                return v, f"小类匹配({xl})"
        if zl:
            v = self.by_zhonglei.get((dl, zl))
            if v is not None:
                return v, f"中类兜底({zl})"
        return self.default, "默认值(未匹配)"


@dataclass(frozen=True)
class QflFallback:
    """起分量不足时的兜底：副仓至少拿 sub_min_share（不低于模型量），其余入主仓，其它仓归零。"""
    main_wh: str = "奉贤"
    sub_wh: str = "天津"
    sub_min_share: float = 0.27


@dataclass(frozen=True)
class FallbackConfig:
    """兜底比例（fallback.py）。active = 应急切换：全部批次不用模型、改用兜底比例；
    不管 active 与否，单批模型比例出错时都自动用兜底（降级）。fixed = 第 3 级固定比例 {仓: 份额}。"""
    active: bool = False
    window: int = 12
    fixed: dict = field(default_factory=dict)
    reason: str = ""


@dataclass(frozen=True)
class GeoDebiasConfig:
    """地理去偏差。因子来自模型产物（离线算出），这里只管开关和跳过的大类。"""
    enabled: bool = False
    skip_dalei: frozenset = frozenset({"推广品"})


@dataclass(frozen=True)
class RegionWeightConfig:
    """地区归属调整（省市级应发仓规则变更 → 仓级权重）。

    base     {仓: (该仓总发货, 该仓发往迁出地区)}，离线全量扫描顺丰数据得到
    receiver 接收方仓组（按现有出货量比例分摊增量）
    donors   各口径下让出量的仓
    """
    enabled: bool = False
    mode: str = "conservative"
    base: dict = field(default_factory=dict)
    receiver: tuple = ()
    donors: dict = field(default_factory=dict)      # mode -> tuple[仓]
    moved_province: str = ""
    moved_cities: tuple = ()


@dataclass(frozen=True)
class WarehouseMergeRule:
    """仓合并（撤仓过渡）：命中的品类不再分给 from_wh，其份额并入 to_wh。

    dalei=None 表示全部大类；exclude_kids=True 表示只作用于成人（童装照旧分仓）。
    """
    key: str
    label: str
    from_wh: str
    to_wh: str
    dalei: Optional[tuple] = None
    exclude_kids: bool = False

    @property
    def tag(self):
        return f"{self.from_wh}→{self.to_wh}"


@dataclass(frozen=True)
class SupplierForceRule:
    """供应商直发（"不分仓"）：命中的批次整批入 wh，收货记到 order_col / sccp_name。"""
    key: str
    label: str
    wh: str                    # 建模仓（仓内尺码按它的历史拆）
    suppliers: tuple
    order_col: Optional[str] = None
    sccp_name: Optional[str] = None
    receive_code: Optional[int] = None
    note: str = ""


@dataclass(frozen=True)
class AllocationConfig:
    """一次分仓计算用到的全部业务配置。"""
    warehouses: tuple                       # tuple[Warehouse]，顺序即对外展示/导出顺序
    lead_months: dict                       # 大类 -> 生产周期（月）
    qfl: QflTable
    qfl_fallback: QflFallback = QflFallback()
    geo: GeoDebiasConfig = GeoDebiasConfig()
    region_weight: RegionWeightConfig = RegionWeightConfig()
    merge_rules: tuple = ()                 # tuple[WarehouseMergeRule]
    supplier_rules: tuple = ()              # tuple[SupplierForceRule]
    default_lead: int = 1
    status_changes: tuple = ()              # tuple[WarehouseStatusChange]
    transfers: tuple = ()                   # tuple[CoverageTransfer]，只放未被模型吸收的
    paused: frozenset = frozenset()         # 应急暂停的仓（立即生效，不看交货日）
    order_wh_columns: tuple = ()            # 订单汇总的仓列（顺序即导出顺序）；空 = 沿用固定模板
    fallback: FallbackConfig = FallbackConfig()

    @property
    def warehouse_names(self):
        return [w.name for w in self.warehouses]

    def status_on(self, name, on):
        """name 在日期 on 的状态。on=None 表示不看日期，取最后一条（回测按当前配置评估时用）。"""
        status = self.warehouse(name).initial_status
        for c in sorted((c for c in self.status_changes if c.wh == name), key=lambda c: c.effective):
            if on is None or c.effective <= on:
                status = c.status
        return status

    def participating(self, name, on):
        return self.status_on(name, on) in PARTICIPATING

    def resolve(self, name, on):
        """引用仓 → 实际承接的仓：沿继任仓链找到第一个参与分仓的仓；找不到返回 None。"""
        seen = set()
        while name is not None and name not in seen:
            if self.participating(name, on):
                return name
            seen.add(name)
            name = self.warehouse(name).successor
        return None

    def warehouse(self, name):
        for w in self.warehouses:
            if w.name == name:
                return w
        raise KeyError(f"未知仓：{name}")


@dataclass(frozen=True)
class ProductMaster:
    """商品主数据中分仓需要的部分。童装判定：上传品牌含「童装」或 SKU 在童装清单里。"""
    kids_skus: frozenset = frozenset()

    def is_kids(self, sku, brand=""):
        return "童装" in str(brand or "") or str(sku).strip() in self.kids_skus
