# 更新记录 / 连续开发记录

> 项目：PCB Copilot · AI PCB 本地工作台
> 仓库：https://github.com/B612-shelter/PCB_Copilot
> 本文件按版本持续记录迭代内容，配合 GitHub 提交历史作为连续开发记录。

## 2026-12-25 · v0.3.4 — 连接中心合并为嘉立创统一连接卡片

- 将连接中心原本三张独立的「嘉立创 EDA 专业版（CLI 桥接）」「嘉立创 MCP 通道」「EasyEDA API Skill」卡片合并为一张 **CONNECTOR 01 · JLCEDA** 统一连接卡片，减少重复入口。
- 统一卡片内分两栏：左栏保留基础连接状态、会话列表、本地工程与嘉立创原图；右栏集中展示 CLI 桥接、MCP 通道、EasyEDA API Skill 三个通道的状态、指标与启停按钮（MCP 启停 / 写入开关、Bridge 启停 / 让 AI 试用技能）。
- 页面下方保留独立的「AI 模型接口（CONNECTOR 02）」与「最近变更」两栏；同步更新页面说明与 `static/app.css` 的 `.jlc-unified-*` / `.channel-*` 响应式样式（窄屏自动单列）。
- 实测：连接中心只出现一张嘉立创连接卡片，MCP 通道启动 / 停止、EasyEDA Bridge 启动 / 停止均正常刷新状态，`/api/health` 返回版本 `0.3.4`。

## 2026-12-25 · v0.3.3 — 内置 EasyEDA API Skill 接入工作台

- 将嘉立创官方 `easyeda-api` Skill（v1.0.3，MIT）真正接入本地 PCB Copilot：`skills/easyeda-api/` 随项目分发，新增 `core/easyeda_skill.py` 负责元数据、文档索引、Bridge 托管与端口探测。
- 连接中心新增「CONNECTOR 04 · SKILL」卡片：显示 Skill 版本、287 篇 Markdown 文档规模（120 类 / 62 枚举 / 70 接口 / 19 类型别名 / 13 篇开发指南）、Node.js 与 `ws` 依赖、Bridge 端口 / PID、嘉立创 EDA 扩展连接状态，支持一键启动 / 停止 Bridge。
- AI 副驾新增只读工具 `easyeda_skill`（`action=search / read / status`）：按关键词检索并精读内置 API 参考、扩展开发文档与 Bridge 用法，避免把整包文档塞进提示词；修改板图仍走 `propose_component_change` 受控写入。
- 新增接口 `GET /api/skills/easyeda/status`、`POST /api/skills/easyeda/start`、`POST /api/skills/easyeda/stop`；`/api/bootstrap`、`/api/jlc/status` 返回 `easyeda_skill` 状态。
- 实测：Bridge 启动后监听 `127.0.0.1:49620`，`/health` 返回 `easyeda-bridge`，停止后端口释放；连接中心卡片启停与 `easyeda_skill` 检索 / 读取均已验证。

## 2026-12-25 · v0.3.2 补充 — 内置 EasyEDA API Skill

- 新增 `skills/easyeda-api/`：嘉立创官方 EasyEDA Pro API Skill（v1.0.3，MIT，作者 JLCEDA），包含 120 个 API 类、62 个枚举、70 个接口的完整参考、扩展开发指南与 Node.js WebSocket Bridge（`scripts/bridge-server.mjs`，端口 49620–49629）。
- 不提交 `node_modules/`（已在 `skills/easyeda-api/.gitignore` 忽略），首次使用在 `skills/easyeda-api/` 下执行 `npm install` 即可；使用说明已补充到 README 第 5 节。

## 2026-12-25 · v0.3.2 — 库存台账精简

- 库存台账「名称（器件类型）」列改为显示器件类型（如 `10uH` → 功率电感、`100nF` → 贴片电容(MLCC)、`SS34` → 肖特基二极管），优先采用立创核验结果，未核验的按原名称 / 数值 / 型号 / 封装本地推断。
- 台账表格精简为：序号 / 名称（器件类型）/ 规格型号 / 封装 / 厂家 / 库存状态 / 最近更新 / 操作；删除数值列与起订 / 递增列。
- 台账顶部只保留「最近更新」，台账页隐藏库存合计、物料种数、欠料、零库存等统计卡片；编辑弹窗与导出库存表同步为新口径。
- 内部库存匹配键仍是原名称 + 数值 + 厂家 + 规格型号 + 封装，已有 17 项库存与 17 项核对清单保持不变。

## 2026-12-25 · v0.3.1 — 余额预警、AI 副驾修复与输出上限

- 板图工作台左栏新增「API 余额」卡片，接入 `GET /api/ai/balance`（DeepSeek `/user/balance`），显示总余额、充值 / 赠金拆分与更新时间，支持手动刷新和 5 分钟自动刷新；低于 5 元橙色预警、低于 2 元或不可用红色预警。
- AI 副驾改为原位 DOM 更新，不再整条重建消息节点或重置打字动画，修复流式回答时回答框持续闪烁。
- 点击停止后立即结束思考 / 工具 / 打字动画，思考状态显示「已暂停思考」，正在运行的工具标记为「已停止」。
- 默认最大输出 tokens 提高到 32768（可设置范围 128–393216，旧配置 ≤2048 的思考型模型自动按 16384 生效）；区分 `finish_reason=length` 的思考截断 / 正文截断 / 工具参数截断提示，不再误报「模型没有返回文本内容」。

## 2026-12-25 · v0.3.0 — 库存工作区内嵌与公开仓库

- 原独立桌面工具「硬件物料核对清单」业务完整迁入 `core/inventory.py`，并嵌入工作台左侧导航 **物料 → 库存**；原桌面工具文件未改动。
- 支持 BOM 导入预览、逐项打勾核对与进度保存、登记本次用料（仅核对 / 核对并扣库存）、库存台账、按 BOM 采购入库、变动记录、立创核验与 Excel / CSV 导出。
- 仓库首次公开发布，并补充参赛话题。

## 前期迭代 · v0.2.0 — MCP 客户端与受控写入

- 托管嘉立创官方 MCP 服务（`lceda-pro --mcp http`），实现纯标准库 JSON-RPC 2.0 客户端。
- 新增 `jlc_api_doc`、`jlc_mcp`、`propose_component_change` 三个 AI 工具。
- 受控写入闭环：AI 提议 → 待确认卡片 → 手动确认 → 自动备份 → MCP 写入 → 读回校验与落盘校验 → 重新同步；支持移动器件、修改器件值、修改位号，支持取消与撤销。

## 前期迭代 · v0.1.0 — 本地工作台上线

- Python 本地服务 + Chrome / Edge 应用窗口（`--app` 模式），所有数据保存在本机 `data/`。
- 内置合成演示板、交互式矢量板图、6 项规则预检、实时 DRC、BOM 与 Markdown 报告导出。
- 接入嘉立创 EDA 专业版 CLI：打开 / 挂接 / 同步 / 定位器件与网络 / 截取嘉立创原图。
- AI 副驾：OpenAI 兼容接口、SSE 流式输出、思考过程折叠、工具调用、离线演示。
- 启动 / 停止脚本与桌面快捷方式。

## 后续计划

- 更多受控写入动作（批量改位号、替换封装 / 器件、走线编辑）与更细的权限白名单；
- 更丰富的规则预检（线宽 / 间距 / 丝印 / 孔径 / 拼板）与自定义规则；
- 库存工作区与板图 BOM 联动；
- 在线嘉立创云端工程支持。