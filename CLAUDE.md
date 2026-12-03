# 智能分仓 · 操作平台 开发约定

接手开发前必读。项目结构、启动和测试命令见 [README.md](README.md)，业务设计见 [docs/平台设计.md](docs/平台设计.md)。

## 运行
- 所有命令都在项目根执行，Python 用 `./venv/bin/python`（Python 3.13，scikit-learn 必须是 1.9.0，模型是 pickle）。
- 本机启动或重启平台：双击 `一键启动.command`（或 `bash 一键启动.command start|stop|status`），端口 8100，日志在 `workspace/logs/server.log`。不要另起 uvicorn 占 8100。
- 管理员账号 `moguolong`，首次启动后从 `workspace/initial_admin.txt` 读取随机初始密码，或使用 `FENCANG_ADMIN_PASSWORD` 提供的密码。

## 算法改动
- `fencang_core/` 是线上计算和离线回测共用的唯一一份算法，不要在 `service/` 或 `offline/` 里另写一份。
- 改了 `fencang_core/` 或 `service/haiding/` 必须跑 `bash tests/golden/regress.sh`（退出码 0 = 272 个用例逐件一致）。黄金基线数据不在 GitHub 上，随数据包分发。
- 改了仓库生命周期、覆盖变更、兜底比例，还要跑 `tests/core/` 下的两个场景测试。
- 推送给海鼎的表格（订单汇总 49 列 + SCCP 明细 18 列）的列顺序是对接契约，不能随意改动。

## 业务规则
- 开仓、关仓、迁仓、映射、起分量、品类临时调整都由业务发起；配置修改不走审批，但必须记录发起人、业务依据和生效日期。
- 迁仓期间按区域分货：承接仓从生效日起覆盖业务指定的省或市，不按比例逐月过渡。迁仓时新旧仓先并行一段时间再关旧仓。
- 收益对比和回测只给管理员看。
- 不要在代码里写死任何仓名，仓库之间的关系（继任仓、替补仓、尺码参考仓）都走配置。

## 前端（web/）
- 按 [docs/UI规范/](docs/UI规范/) 的 **B 端规范**开发：根节点用 `.ds-b`，颜色和尺寸只引用 `web/src/styles/tokens.css` 里的变量（它是 `docs/UI规范/设计令牌.css` 的副本），不要硬编码色值。视觉基线以 `docs/UI规范/UI组件画册.html` 为准。
- 只做浅色，不做深色模式。
- 配置类表单用**弹窗**（Modal），不用右侧抽屉。字段多就拆成分步弹窗，参考 `web/src/pages/TrainModal.jsx`。
- 先复用 `web/src/components/` 里已有的组件，不要为单个页面复制组件。
- 改了 `web/src` 要重新构建页面：`cd web && npm run build`（一键启动会自动检查并构建）。

## 文档
- 给运维的部署文档要写成清单：版本、端口、目录逐项写明确值，每一步给能直接复制执行的命令和预期输出，并写清出错时怎么办，不假设读者了解这个项目。
