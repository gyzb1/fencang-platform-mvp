# 智能分仓平台

平台代码、初始模型、原始数据、UI 规范都在这里，不依赖目录外的任何文件。
首次使用先看 [CLAUDE.md](CLAUDE.md) 的开发约定和下面的「交接后第一次运行」。
所有命令都在本目录（项目根）下执行。由 V4 生产化而来，迁移过程见 [docs/迁移清单.md](docs/迁移清单.md)。

## 目录

```
fencang_core/        共享算法库（线上分仓与离线回测共用同一份实现）
  model.py             业务配置结构：仓库、起分量、兜底参数、各类规则
  artifact.py          模型产物结构：历史特征、GB 模型、权重网格、尺码分布、超参
  ratio.py             基础比例：PIT 统计 + 品类回退 + GB 混合
  rules/               规则层：geo / 地区权重 / 仓合并 / 供应商直发 / 起分量兜底
  inventory.py         库存净需求
  rounding.py          取整（最大余数 / 尺码×仓双边守恒）
  sizes.py             仓内尺码拆分
  allocator.py         单批分仓主流程（各层按固定顺序施用）
  fallback.py          兜底比例：应急切换 / 单批出错自动降级时替代模型比例
  io/                  文件适配（迁移期读 V4 缓存与种子配置；计算模块不 import 它）
offline/             离线：原始数据 → 缓存 → 训练 → 回测（pipeline.py 单一入口）
  ingest/              月度销量主数据（含月份重叠检查）、原始文件体检
  build/               尺码分布、库存、物流（地区需求/跨仓溢价）、回测实际尺码销量
  train/               GB 模型训练
  evaluate/            月度回测（调用 fencang_core，与线上同一份算法）
service/
  app.py               平台服务入口（FastAPI）：接口 + 页面
  auth.py              登录、会话、角色的菜单 / 操作权限
  config_center/       配置中心：快照结构、种子导入、校验 / 预览 / 差异、草稿与版本
  integration/         对外服务：开放接口鉴权（security）、提交与查询（inbound）、外部接口与结果推送（outbound）、MCP 服务（mcp）
  models/              模型训练：训练仓口径（plan）、后台跑离线流水线与发布（runner）
  tasks/               计算任务：引擎（加载模型、计算、与现有系统对比）、任务存储、历史导入、Excel 导出
  api/                 接口路由（config / accounts / tasks / models / integration）
  haiding/             海鼎订单格式：读订单明细 → 订单汇总 + SCCP 明细（即推送内容）
config/seed/         业务配置种子（仓库主数据含迁仓映射与区域组、规则、全局参数；配置中心上线后迁入数据库）
config/offline.json  离线配置：原始文件清单、时间窗口、品牌过滤、物流口径
config/model/        模型参数：GB 混合权重网格、冻结的 geo 因子、覆盖变更基期发货（lane_base.json）
web/                 管理页面（React + Vite，按 UI规范 B 端）
models/initial/      初始模型（V4 训练，2026-07-23）：GB 模型、特征缓存、库存快照、尺码分布、权重网格；
                     training_record/ 是当时的训练记录。平台没有发布过新模型时线上用它，「恢复初始模型」也回到它。只读
data/                原始数据（数据中心导出的 dw_temp.*.data）+ 业务表格（起分量、品牌分类、生产周期、地区/省仓对应），只读
  v4_order_history/    V4 工具的 17 条计算记录，平台首次启动时导入为「历史导入」任务
workspace/           平台运行目录：platform.db（数据库）、secret.key（对外接口主密钥）、cache/（训练用数据缓存，
                     可删除重建）、model_runs/（每次训练一个子目录，含产物包）
venv/                Python 运行环境
tests/               回归与接口测试（golden/ 黄金基线）
docs/                文档；docs/UI规范/ 是前端必须遵守的 UI 规范（设计令牌、组件画册）
CLAUDE.md            开发约定（交接必读）
```

data/ 里各文件的用途：

| 文件 | 用途 |
|---|---|
| `dw_temp.调拨_销售明细数据{,2,3,4,5}.data` | 销售明细（训练、尺码分布、回测实际销量），登记在 `config/offline.json` |
| `9月_ / 10月_dw_temp.调拨_销售明细数据.data` | 新到的销售明细，尚未登记；「模型」页会提示，登记后参与训练 |
| `dw_temp.调拨_库存明细数据.data` | 回测「现有系统」代理（截至 2025-12-31） |
| `dw_temp.调拨_库存明细数据5.data` | 当前库存快照（取文件最后一天） |
| `9月_ / 10月_dw_temp.调拨_库存明细数据.data` | 新到的库存明细，更新库存快照时改 `snapshot_inventory_file` |
| `dw_temp.h5ccarrier_sf_fee_{2024,2025,2026}.data` | 顺丰运费（跨仓溢价、地区需求） |
| `最新起分量.xls` `品类生产周期.csv` `地区仓对应关系.csv` | 配置中心初始数据与起分量 |
| `品牌分类.csv` `省仓对应关系.csv` | 商品主数据、省→仓对应 |
| `市级覆盖.csv` `仓容配置.csv` `库容.xls` | 暂未使用，留作市级覆盖与仓容功能的输入 |

## 施用顺序

```
模型比例（或兜底比例）→ geo 去偏差 → 地区归属权重 → 仓生命周期(转继任仓) → 仓合并 → 覆盖变更(区域承接)
        → 应急暂停 → 库存净需求 → 供应商直发(短路) → 取整 → 起分量兜底 → 仓内尺码
```

## 回归

改动 `fencang_core` 或 `service/haiding` 后必须跑：

```bash
bash tests/golden/regress.sh      # 退出码 0 = 272 个用例全部逐件一致
```

改动仓库生命周期 / 覆盖变更 / 兜底比例相关逻辑后，再跑场景测试：

```bash
./venv/bin/python tests/core/test_warehouse_lifecycle.py
./venv/bin/python tests/core/test_fallback.py
```

## 交接后第一次运行

GitHub 仓库里只有代码和配置。下面这些不进版本库，要另外拿到数据包，放回项目根的同名位置：

| 目录 | 内容 | 缺了会怎样 |
|---|---|---|
| `data/` | 原始数据、业务表格（起分量等）、`v4_order_history/` | 平台无法启动（缺业务表格）、无法训练 |
| `models/initial/` | 初始模型 | 平台无法启动 |
| `tests/golden/inputs/`、`tests/golden/cases/` | 黄金基线的 17 笔真实订单及结果 | 无法跑 `regress.sh` |
| `workspace/platform.db` | 现有配置、计算记录、账号（可选） | 从种子数据重建，计算记录只剩历史导入 |

`venv/`（Python 环境）和 `web/node_modules/` 不进版本库，第一次运行时自动创建：

1. 安装 Python 3.13（`python3.13` 要在 PATH 里）和 Node.js（只有改了页面才需要）。
2. 双击 **一键启动.command**：没有 `venv/` 时自动按 `requirements.txt` 创建（约 3 分钟），然后启动并打开浏览器。
3. 用管理员账号 `moguolong` 和 `workspace/initial_admin.txt` 中的随机初始密码登录，按提示修改密码。设置过 `FENCANG_ADMIN_PASSWORD` 的，使用该环境变量提供的密码。

`workspace/secret.key`（对外接口主密钥）没有随目录带走，首次启动自动生成；目前没有开放接口调用方，不受影响。

## 一键启动（本机测试）

在访达里双击 **一键启动.command**。每次双击都会先关掉之前运行的平台（包括占用 8100 端口的旧实例）再启动，
所以改了代码后再双击一次就是重启。启动前自动检查 Python 环境与依赖（缺了自动安装）、初始模型与业务表格、
页面是否需要重新构建；启动后打开浏览器，窗口里显示实时日志。关掉窗口不影响平台运行，运行期间 Mac 不会空闲休眠。

终端里也可以用：`bash 一键启动.command status` 查看状态，`bash 一键启动.command stop` 停止。
日志在 `workspace/logs/server.log`。

## 管理平台（手动运行）

```bash
cd web && npm install && npm run build && cd ..       # 构建页面（改了 web/src 后重跑 build）
./venv/bin/python -m uvicorn service.app:create_app --factory --app-dir . --port 8100
```

浏览器打开 http://localhost:8100 ，使用管理员账号 `moguolong` 登录。
本目录自带的 `workspace/platform.db` 已含现有配置、计算记录和这个管理员账号。删掉它再启动则从种子数据重建，首次启动会：

- 建管理员账号 `moguolong`，使用 `FENCANG_ADMIN_PASSWORD` 或生成随机初始密码（保存在数据库旁的 `initial_admin.txt`，默认在 `workspace/`），首次登录须修改；
- 把 V4 工具的 17 条计算记录导入为「历史导入」任务；
- 后台预加载模型产物（约 15 秒）。

「模型」页可一键训练新模型：弹窗里选数据文件（新数据放进 `data/`、文件名带「销售明细」「库存明细」「sf_fee」，
点「扫描新文件」即可选用）、按月选特征期 / 目标期 / 验证 / 测试期，按当前仓库配置生成训练仓口径（迁仓 / 承接区域的新仓并入老仓口径），
跑离线流水线（只重建输入变了的数据步骤）、回测新模型与生效模型，确认后发布。已有模型（含初始模型）可在详情页「执行回测」，
选数据和月份单独回测（可同时回测当前生效模型作对照），页面显示逐月进度，完成后打开结果页：满足率、错配件数、
各仓总量偏差、跨仓运费估算、SKU 胜负等指标，与现有系统 / 生效模型对比，以图展示（`service/models/metrics.py`）。训练目录缺省 `workspace/model_runs/`（`FENCANG_RUNS_DIR`），
每次训练的产物包约 70MB，没发布的可在页面删除。口径见 `docs/平台设计.md` 7.5。

数据库缺省为 `workspace/platform.db`（SQLite，删掉即回到初始状态），生产环境用 `FENCANG_DATABASE_URL`
指向 PostgreSQL，其余设置见 `service/settings.py`。

接口测试：

```bash
./venv/bin/python tests/service/test_config_api.py
./venv/bin/python tests/service/test_accounts_tasks.py    # 含一次真实计算，约 30 秒
./venv/bin/python tests/service/test_integration.py       # 开放接口签名 / 幂等 / 推送 / MCP，约 40 秒
./venv/bin/python tests/service/test_models.py            # 训练仓口径与模型接口；加 --real 跑一次真实训练（约 10 分钟）
```

## 离线流水线

```bash
./venv/bin/python offline/pipeline.py --list          # 步骤
./venv/bin/python offline/pipeline.py                 # 全量（读原始数据约 1 小时）
./venv/bin/python offline/pipeline.py --from train    # 从某步继续
```

目录由环境变量 `FENCANG_RAW_DIR`（原始数据，只读）与 `FENCANG_WORK_DIR`（工作目录）指定；
默认为 `data/` 与 `workspace/`。

## 环境

Python 3.13，依赖见 `requirements.txt`，环境在 `venv/`。scikit-learn 版本必须与训练模型时一致。
