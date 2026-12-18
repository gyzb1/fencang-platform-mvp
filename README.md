# 智能分仓平台（MVP）

电商订单下单时，把每个 SKU 的订货量自动拆到各仓、再拆到尺码，让货一入仓就离要买它的顾客更近，减少跨仓发货和调拨。

当前仓库是 **MVP 版**（`mvp` 分支）：保留「传订单 → 算分仓 → 拿分仓表」这条核心闭环，砍掉了大盘看板等非核心入口。完整版在 `main` 分支。

- 面向读者：接手本项目的开发人员。
- 业务设计：[docs/项目介绍.md](docs/项目介绍.md)、[docs/平台设计.md](docs/平台设计.md)
- 开发约定：[CLAUDE.md](CLAUDE.md)
- MVP 取舍：[docs/MVP方案.md](docs/MVP方案.md)

---

## 1. 一句话说清楚它做什么

一批订单（同一 SKU、同一交货日）进来，经过「模型预测比例 → 一系列业务规则修正 → 取整拆尺码」，最终输出一张可直接拿去发货的分仓表（订单汇总 + SCCP 明细），并给出每一步的解释和与现有系统的对比。

核心是：**模型预测「每个 SKU 各仓卖多少」，业务规则把比例修正成「每个仓最终分多少件」。**

---

## 2. 核心业务逻辑

### 2.1 分仓怎么算（施用顺序）

线上分仓与离线回测调用的是**同一份算法**（`fencang_core/`），所以回测看到的就是线上会怎么分。一批货按固定顺序经过以下各层：

```
模型比例（或兜底比例）→ 地理去偏差 → 地区归属权重 → 仓生命周期（转继任仓）→ 仓合并
     → 覆盖变更（区域承接）→ 应急暂停 → 扣减库存（净需求）→ 供应商直发（短路）→ 取整
     → 起分量兜底 → 仓内尺码拆分
```

| 环节 | 作用 |
|---|---|
| 模型比例 | 有历史的 SKU：统计自身历史占比并用 GB 模型修正；新款：按品类（大类 → 中类 → 小类）占比回退 |
| 地理去偏差 / 地区权重 | 按地区需求修正比例 |
| 仓生命周期 | 停止分货 / 关闭 / 筹备的仓，份额沿继任链转给继任仓；没有继任仓则按比例分给其余仓 |
| 仓合并 | 品类临时规则：某品类整批并入承接仓 |
| 覆盖变更 | 迁仓 / 新开仓 / 区域改判：把某区域从原发货仓改由承接仓承接 |
| 应急暂停 | 暂停某仓，份额按当前比例转给替补仓（未配置用同组仓，再没有用其余全部仓） |
| 库存净需求 | 先扣掉各仓到货时还剩的库存，只分真正缺的量 |
| 供应商直发 | 命中直发规则时短路，整批进指定仓 |
| 取整 | 最大余数法，各仓之和严格等于订货量；尺码 × 仓双边守恒 |
| 起分量兜底 | 订货量太小（≤ 起分量）时只在主仓 + 副仓分，副仓保底份额 |
| 尺码拆分 | 仓内按尺码分布拆到具体尺码 |

关键点：**规则按批次的「交货日」判断是否生效，不按计算日。** 所有规则都来自配置中心，代码里不写死任何仓名。

### 2.2 模型比例 vs 兜底比例

计算时优先用模型比例；兜底比例是三级备胎（`fencang_core/fallback.py`）：

1. 该 SKU 近 12 个月各仓销售占比
2. 品类（小类 → 中类 → 大类）近 12 个月各仓销售占比
3. 业务配置的固定比例（没配则模型仓均分）

两种用法：

- **应急切换**（`ratio_fallback.active`）：全部批次改用兜底比例，用于「模型明显不对、来不及回退」。
- **自动降级**：单个批次模型比例出错（NaN / 负数 / 合计为 0）时，只降级这一批，不阻塞整单。

### 2.3 配置中心（草稿 → 发布 → 版本）

一份完整业务配置是「快照」（JSON）。所有编辑先落草稿，点「发布」才生成不可变版本并生效：

```
编辑 → 草稿（唯一一份，可反复改） → 发布（校验无 error 才允许）→ 新版本（不可变，计算按它执行）
```

- **应急变更**（暂停 / 恢复某仓、切换兜底比例）不等发布，直接在最新版本上生成新版本，立即生效，同时同步到草稿。
- 每次编辑、发布、应急都记审计（操作人、依据、时间）。
- 发布前校验（`config_center/analysis.py` 的 `validate`）：仓库重复、继任链成环、引用了不存在的仓、份额超 100% 等，有 error 不能发布。

### 2.4 计算任务（上传 → 计算 → 结果）

```
上传订单表（CSV/XLS/XLSX）→ 加载模型产物 → 逐批分仓 → 结果（订单汇总 49 列 + SCCP 明细 18 列）
                                                              → 汇总指标 + 与现有系统逐批对比
```

- 结果与计算时的**配置版本 + 模型版本**一起保存，可复盘。
- 上传的原始文件原样入库，可复算。
- 与现有系统的对比是近似：按该 SKU 截至 2025 年底的历史库存在各仓的占比拆分同一总量。

### 2.5 「效果预览」和「实际计算」的区别

配置页的「效果预览」只用来**看配置方向对不对**：它拿「基期各仓发货占比」当底数，过「继任 → 覆盖变更 → 应急暂停」三层规则，给出示意份额。它**不跑模型、也不跑兜底比例**（兜底是按 SKU 现算的，配置中心没有 SKU 级数据）。

所以「切换兜底比例」在预览里看不出变化，只有真正提交计算（上传订单 / 调接口）后，在任务明细的「比例来源」里才能看到。

---

## 3. 技术架构

| 部分 | 选型 / 位置 |
|---|---|
| 算法库 | Python，`fencang_core/`（纯计算，不访问数据库和网络，线上 / 离线共用） |
| 离线流水线 | `offline/`：原始数据 → 数据缓存 → 训练 → 回测 |
| 平台服务 | FastAPI，`service/` |
| 管理页面 | React 18 + Vite 5，`web/` |
| 数据库 | 开发用 SQLite（`workspace/platform.db`），生产用 PostgreSQL |
| 模型 | GB 模型是 pickle，`scikit-learn` 版本必须与训练时一致（1.9.0），否则加载报错或结果漂移 |

### 目录结构

```
fencang_core/        共享算法库（线上分仓与离线回测共用同一份实现）
  model.py             业务配置结构（仓库、起分量、兜底参数、各类规则）
  allocator.py         单批分仓主流程（各层按固定顺序施用）
  fallback.py          兜底比例（应急切换 / 单批出错自动降级）
  ratio.py             基础比例（PIT 统计 + 品类回退 + GB 混合）
  rules/               规则层：geo / 地区权重 / 仓合并 / 供应商直发 / 起分量兜底 / 生命周期 / 覆盖变更
  inventory.py         库存净需求
  rounding.py          取整（最大余数 / 尺码×仓双边守恒）
  sizes.py             仓内尺码拆分
  io/                  文件适配（读 V4 缓存与种子配置；计算模块不 import 它）
offline/             离线：原始数据 → 缓存 → 训练 → 回测（pipeline.py 单一入口）
service/
  app.py               平台服务入口（FastAPI）：接口 + 页面
  auth.py              登录、会话、角色权限
  config_center/       配置中心：快照、校验 / 预览 / 差异、草稿与版本
  models/              模型训练：训练仓口径、后台跑流水线与发布
  tasks/               计算任务：引擎、任务存储、历史导入、Excel 导出
  integration/         对外服务：开放接口鉴权、提交与查询、结果推送、MCP
  haiding/             海鼎订单格式：订单汇总 + SCCP 明细（推送契约）
  api/                 接口路由（config / accounts / tasks / models / integration）
config/              配置种子与模型参数（仓库主数据、规则、全局参数、GB 权重、基期发货 lane_base）
web/                 管理页面（React + Vite，B 端规范）
models/initial/       初始模型（V4 训练）；只读
data/                 原始数据 + 业务表格（不进版本库，单独分发）
workspace/            运行目录：platform.db、secret.key、缓存、model_runs/
tests/                回归与接口测试（golden/ 黄金基线）
docs/                 业务设计、UI 规范、迁移清单
```

---

## 4. 本地启动

### 前置条件

- Python 3.13（`python3.13` 在 PATH 里）
- Node.js（只有改页面才需要）

### macOS（一键启动）

双击根目录的 **一键启动.command**：自动检查 / 创建 `venv/`、安装依赖、构建页面、启动并打开浏览器。日志在 `workspace/logs/server.log`。

```bash
bash 一键启动.command start   # 启动
bash 一键启动.command stop    # 停止
bash 一键启动.command status  # 查看状态
```

### 手动启动（跨平台）

```bash
# 1. 创建环境并装依赖（首次）
python3.13 -m venv venv
./venv/bin/python -m pip install -r requirements.txt        # Windows: venv\Scripts\python.exe

# 2. 构建页面（改了 web/src 后重跑）
cd web && npm install && npm run build && cd ..

# 3. 启动服务
./venv/bin/python -m uvicorn service.app:create_app --factory --app-dir . --port 8100
```

浏览器打开 http://localhost:8100 。

### 账号

管理员账号 `moguolong`。首次启动会生成随机初始密码，保存在数据库旁的 `initial_admin.txt`（默认 `workspace/`），首次登录须修改。设置了 `FENCANG_ADMIN_PASSWORD` 环境变量时用该值。

---

## 5. 测试与回归

改动 `fencang_core/` 或 `service/haiding/` 后必须跑黄金基线回归：

```bash
bash tests/golden/regress.sh      # 退出码 0 = 272 个用例逐件一致（数据不在 Git 上）
```

改动仓库生命周期 / 覆盖变更 / 兜底比例相关逻辑后，再跑：

```bash
./venv/bin/python tests/core/test_warehouse_lifecycle.py
./venv/bin/python tests/core/test_fallback.py
```

接口测试：

```bash
./venv/bin/python tests/service/test_config_api.py
./venv/bin/python tests/service/test_accounts_tasks.py    # 含一次真实计算
./venv/bin/python tests/service/test_integration.py       # 开放接口签名 / 幂等 / 推送 / MCP
./venv/bin/python tests/service/test_models.py            # 训练仓口径与模型接口
```

---

## 6. 交接注意

### 数据包（不进 Git）

Git 仓库里只有代码和配置。下面这些要另外拿到数据包，放回项目根的同名位置：

| 目录 | 内容 | 缺了会怎样 |
|---|---|---|
| `data/` | 原始数据、业务表格（起分量等）、`v4_order_history/` | 无法启动 / 无法训练 |
| `models/initial/` | 初始模型 | 无法启动 |
| `tests/golden/inputs/`、`tests/golden/cases/` | 黄金基线 17 笔真实订单及结果 | 无法跑 `regress.sh` |
| `workspace/platform.db` | 现有配置、计算记录、账号（可选） | 从种子重建，计算记录只剩历史导入 |

`workspace/secret.key`（对外接口主密钥）首次启动自动生成，没有调用方时不受影响。

### 开发约定（必读 CLAUDE.md）

- 算法只在 `fencang_core/` 里写一份，不要在 `service/` 或 `offline/` 另写。
- **不要在代码里写死任何仓名**：仓库关系（继任仓、替补仓、尺码参考仓）都走配置。
- 推送给海鼎的表格列顺序（订单汇总 49 列 + SCCP 明细 18 列）是对接契约，不能改。
- 前端按 [docs/UI规范/](docs/UI规范/) 的 B 端规范开发，颜色 / 尺寸只引用 `tokens.css` 变量，不硬编码色值；配置类表单用弹窗，不用抽屉。
- 环境变量见 [service/settings.py](service/settings.py)（`FENCANG_DATABASE_URL`、`FENCANG_MODEL_DIR`、`FENCANG_DATA_DIR` 等）。

### 已知问题 / 待办

- **SQLite 并发写锁**：`service/db.py` 未设 `timeout` 和 WAL 模式，多个服务实例并发写 `platform.db` 会 `database is locked`。本机单实例无碍，生产用 PostgreSQL；若要多实例部署需补 PRAGMA。
- 迁仓向导、原样复算（待做）；效果监控（实单跟踪、新仓爬坡）与告警（待做）；运维部署文档与上线验收（待做）。
- `docs/MVP方案.md` 写的是早期「减到 3 个菜单」的方案，与实际保留的 6 个菜单（计算记录 / 模型 / 配置 / 发布记录 / 对外服务 / 系统管理）不一致，以代码为准。
