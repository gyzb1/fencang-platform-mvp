"""
fencang_core —— 智能分仓共享算法库。

线上服务与离线回测调用同一份实现。本包的计算模块不读文件、不连数据库、不读环境变量；
文件适配只在 fencang_core.io 中（迁移期读 V4 缓存与种子配置）。
"""
from .allocator import Allocator
from .artifact import HyperParams, ModelArtifact, SizeDistribution
from .inventory import InventorySnapshot
from .model import (AllocationConfig, CoverageTransfer, FallbackConfig, GeoDebiasConfig, ProductMaster, QflFallback,
                    QflTable, RegionWeightConfig, SupplierForceRule, Warehouse, WarehouseMergeRule,
                    WarehouseStatusChange)

__all__ = [
    "Allocator", "AllocationConfig", "CoverageTransfer", "FallbackConfig", "GeoDebiasConfig", "HyperParams", "InventorySnapshot",
    "ModelArtifact", "ProductMaster", "QflFallback", "QflTable", "RegionWeightConfig",
    "SizeDistribution", "SupplierForceRule", "Warehouse", "WarehouseMergeRule", "WarehouseStatusChange",
]
