"""离线构建公用：日志、仓库映射（迁仓/并仓）、品牌过滤、原始文件分块读取。"""
import json
import os
from datetime import datetime
from pathlib import Path

import pandas as pd

from fencang_core.io.seed import SEED_DIR

CHUNK_SIZE = 500_000


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


class WarehouseMap:
    """历史仓码/仓名 → 当前模型仓码。来源 config/seed/warehouses.json 的 history_codes / history_names。

    例：9039 鄂州 → 9031 荆门、9035 旧天津 → 9040 天津、9036 佛山 → 9042 南宁。
    迁仓/并仓时只改配置，构建脚本不用改。

    环境变量 FENCANG_WAREHOUSE_MAP 指向另一份同结构的文件时以它为准：平台发起训练时按当前仓库配置生成
    （新仓的销量并入它承接的老仓口径等，见 service/models/plan.py），整条流水线用同一份口径。
    """

    def __init__(self, seed_dir=SEED_DIR):
        path = os.environ.get("FENCANG_WAREHOUSE_MAP") or Path(seed_dir) / "warehouses.json"
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        self.warehouses = d["warehouses"]
        self.code_merge = {}            # 历史仓码 → 当前仓码
        self.name_to_code = {}          # 历史仓名 → 当前仓码
        for w in self.warehouses:
            for c in w["history_codes"]:
                self.code_merge[int(c)] = int(w["model_code"])
            for n in w["history_names"]:
                self.name_to_code[n] = int(w["model_code"])
        self.ec_codes = set(self.code_merge)
        self.model_codes = [int(w["model_code"]) for w in self.warehouses]
        self.short = {int(w["model_code"]): w["name"] for w in self.warehouses}
        self.order = [w["name"] for w in self.warehouses]

    def label(self, code):
        """品类级尺码分布表的仓列名，如 9037 → '嘉定(9037)'。"""
        return f"{self.short[code]}({code})"


def warehouse_signature(warehouses):
    return sorted([int(w["model_code"]), sorted(int(c) for c in w["history_codes"]), sorted(w["history_names"])]
                  for w in warehouses)


def file_stamp(raw_dir, name):
    """文件名 + 大小 + 修改时间：同名文件被重新导出（内容变了）也能识别出来。"""
    p = Path(raw_dir) / name
    if not p.exists():
        return [name, None, None]
    st = p.stat()
    return [name, st.st_size, int(st.st_mtime)]


# 平台训练用到的数据步骤（actual_size 只给命令行的尺码级对账用，平台不读）
SIGNED_STEPS = ["sales", "size", "inventory", "logistics"]


def step_signatures(cfg, warehouses, raw_dir):
    """每个数据步骤的输入签名（仓口径、读哪些文件、时间窗口）。签名与缓存里记录的不同，这一步就要重建。"""
    from offline import windows as W
    w = W.normalize(cfg["windows"])
    whs = warehouse_signature(warehouses)
    stamps = lambda names: [file_stamp(raw_dir, f) for f in names]
    sales = {"warehouses": whs, "files": stamps(cfg["sales_files"])}
    return {
        "sales": sales,
        "size": {"warehouses": whs, "files": stamps(cfg["size_history_files"]),
                 "sku_months": W.spec(*w["size_sku"]), "category_until": W.label(w["size_until"])},
        "inventory": {"warehouses": whs, "files": stamps(cfg["current_system_inventory_files"]),
                      "cutoff": w["current_system_cutoff"], "snapshot": file_stamp(raw_dir, cfg["snapshot_inventory_file"]),
                      "brand": cfg["brand_include"]["current_system"], "brand_file": file_stamp(raw_dir, "品牌分类.csv")},
        # 地区需求用到月度销量，销售数据变了它也要重算
        "logistics": {"warehouses": whs, "files": stamps(cfg["sf_fee_files"]), "rules": cfg["logistics"], "sales": sales,
                      "province_map": file_stamp(raw_dir, "省仓对应关系.csv")},
    }


def load_brand_filter(brand_file, include):
    """返回允许的 SKU 集合；include 为 None 时不过滤（返回 None）。"""
    if include is None:
        log("  品牌过滤：全品类保留")
        return None
    include = set(include)
    if not Path(brand_file).exists():
        log(f"⚠️  品牌分类文件不存在：{brand_file}，不做品牌过滤")
        return None
    for enc in ["utf-8-sig", "utf-8", "gbk", "gb2312"]:
        for sep in [",", "\t"]:
            try:
                df = pd.read_csv(brand_file, sep=sep, dtype=str, encoding=enc)
                if "品牌分类" in df.columns and "sku" in df.columns:
                    df.columns = df.columns.str.strip()
                    df["品牌分类"] = df["品牌分类"].str.strip()
                    df["sku"] = df["sku"].str.strip()
                    sku_set = set(df[df["品牌分类"].isin(include)]["sku"])
                    log(f"  品牌过滤：保留 {sorted(include)} 共 {len(sku_set):,} 个SKU")
                    return sku_set
            except Exception:
                pass
    log("⚠️  品牌文件读取失败，不做品牌过滤")
    return None


def read_chunks(path, usecols, names, chunksize=CHUNK_SIZE, **kw):
    """原始 .data 文件：无表头、tab 分隔、全部按字符串读。"""
    return pd.read_csv(path, sep="\t", header=None, usecols=usecols, names=names,
                       dtype=str, chunksize=chunksize, on_bad_lines="skip", **kw)


def existing(paths):
    """过滤出存在的文件；缺失的打印警告。"""
    out = []
    for p in paths:
        p = Path(p)
        if p.exists():
            out.append(p)
        else:
            log(f"⚠️  文件不存在，已跳过：{p}")
    return out
