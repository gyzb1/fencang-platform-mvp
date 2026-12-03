# 黄金基线（迁移第 1 步）

2026-10-12 用**当时的 V4 代码 + V4 缓存/配置**，对 V4 工具的 17 笔历史上传表（现存 `data/v4_order_history`）重算，作为
`fencang_core` 迁移的对照标准：**新代码必须对这份基线逐件一致**。

- 冻结时间：2026-10-12
- 规模：17 笔订单 × 4 环境场景 × 4 请求变体 = 272 个用例，合计 783,671 件/变体
- 确定性：独立重跑两次，272 个用例全部逐字段一致
- 守恒自检（款 / 仓 / 尺码三个维度）：272 个用例全部通过

## 场景

| 环境场景 | 开关 | | 请求变体 | 勾选 |
|---|---|---|---|---|
| `base` | GEO=0 REGION=0（线上默认） | | `plain` | 无 |
| `region_conservative` | REGION=1 保守口径 | | `force` | 全部供应商直发规则 |
| `region_full` | REGION=1 全量口径 | | `inv` | 扣库存净需求 |
| `geo` | GEO=1（默认关，仍覆盖） | | `force_inv` | 两者都开 |

每层都确认实际生效了：`force` 改变 2/17 笔（只有含广西李宁供应商的单），`inv` 改变 13/17，
`region_*` / `geo` 改变 17/17。

## 文件

```
run_core.py          用 fencang_core 重跑全部用例（regress.sh 调用）
common.py            固定日期、请求变体、指纹、结果规范化（与冻结时同一套）
diff_golden.py       比较两份输出：result 层(业务对账口径) + allocate_calls 层(逐批中间量)
manifest.json        输入文件指纹(SHA-256)、场景定义、每个用例的分仓汇总
inputs/<订单id>/      原始上传文件 + 原 meta.json
cases/<场景>/<订单id>.json
```

## 用法

```bash
# 在 核心/ 目录下
bash tests/golden/regress.sh                                   # 一键：重跑 + 比对，退出码 0 = 全部一致
./venv/bin/python tests/golden/run_core.py --out <目录> [--scenarios base,geo]
./venv/bin/python tests/golden/diff_golden.py tests/golden <目录>
```

## 注意

- **基线绑定输入指纹**。`manifest.json.fingerprints` 里任一输入文件（初始模型的缓存与模型、起分量、
  品牌分类、尺码分布 CSV）变化，run_core.py 会拒绝运行。指纹按冻结时的 V4 路径记录，run_core.py 里有对照表；
  V4 代码已移出，不再核对。冻结脚本 freeze_baseline.py 依赖 V4 代码，已随 V4 一起移出，基线不能再重新冻结。
- 上传表没有「下单日期」列时 V4 用当天日期，冻结时固定为 2026-10-12。
- 与 `order_history/result.json` 里当时存的结果相比，17 笔中 8 笔不同，原因都是规则或缓存
  在那之后变过，不是本次冻结的问题：
  - 2026-09-01 前的 7 笔：9-01 重建了销量缓存和库存快照；
  - `20260917-103422-7e7fc4`（配件 92,025 + 器材 2,466 件）：在 9-18 加入「成人配件/器材 奉贤
    并入嘉定」之前计算，今天重算后 32,672 件从奉贤改到嘉定。
