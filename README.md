# PCB Copilot · AI PCB 本地工作台

**参赛话题：#嘉立创EDA AI生态热身赛**


<img src="assets/icon.png" alt="PCB Copilot" width="88" />

> 一块板，一位 AI 副驾。把嘉立创 EDA 专业版里的 PCB 工程同步到本机工作台，看板图、跑检查、问 AI，全程在你这台电脑上完成。

<img src="assets/screenshot-overview.png" alt="PCB Copilot 总览界面（内置演示板）" width="100%" />

*总览界面：内置合成演示板 LumenDrive-M1，离线演示状态。*

**版本**：v0.3.20（AI 副驾可直接读取过孔网络 / 坐标 / 外径 / 孔径，并通过受控变更新增、修改、删除过孔，不再要求用户手动框选；v0.3.19 起支持按工程记忆对话上下文、单次提问工具调用上限 10 轮） · **平台**：Windows 10/11 · **依赖**：Python 3.10+（标准库即可运行；导入/导出 `.xlsx` 需要 `openpyxl`，可执行 `pip install -r requirements.txt`，CSV 与已有 JSON 数据不依赖它）

---

## 1. 这是什么

PCB Copilot 是一个**本地运行**的 PCB 工作台：后端是一个 Python 小服务，界面是一个浏览器窗口（启动脚本会用 Chrome/Edge 的“应用模式”打开，看起来就像一个独立桌面软件）。

它做五件事：

1. **接入 AI**：支持任意 OpenAI 兼容的 `/chat/completions` 接口（DeepSeek、通义千问、豆包·火山方舟、智谱、Kimi、硅基流动、OpenAI、Ollama、自定义网关），有真实流式输出、深度思考折叠、工具调用；**没有 API Key 也能用**——内置离线演示回答。
2. **连接嘉立创 EDA 专业版**：调用嘉立创官方 CLI，在独立会话里打开 `.eprj3` 工程，把当前 PCB 的器件、焊盘、网络、走线、过孔、铺铜、板框、DRC 同步到工作台；支持定位器件/网络（v0.3.14 起不再截取嘉立创原图）。
3. **看得见的板图与检查**：矢量板图、图层开关、网络高亮、6 项规则预检、实时 DRC、BOM 表与 CSV 导出、Markdown 报告导出。
4. **MCP 通道 + 受控写入（v0.2 新增）**：工作台在本机托管嘉立创官方 MCP 服务（`lceda-pro --mcp http`），AI 可通过它查询 API 文档、调用只读命令；需要改板时，AI 只能先生成**待确认变更**（移动器件 / 修改器件值 / 修改位号），由你在卡片上点击「确认执行」后才会真正写入嘉立创，执行前自动备份、执行后校验落盘并支持撤销。
5. **库存与物料核对（v0.3 新增）**：把原独立的「硬件物料核对清单」桌面工具完整内嵌进工作台左侧导航 **物料 → 库存**：导入 BOM 生成可逐项打勾的核对清单，打勾后询问「这份 BOM 做几套、要不要扣库存」，缺料按起订量自动入库；并内置库存台账、手动盘点、变动记录、按 BOM 采购入库、导出核对结果/库存表、立创核验。不再需要打开独立桌面程序。

> **关于写入**：v0.2 起具备受控写入能力，但 AI **不能**在你确认之前改动板图。所有修改都必须经过：`AI 提议 → 待确认卡片 → 手动点击确认 → 自动备份 → MCP 写入并保存 → 校验 → 重新同步`，且可在「设置 → 嘉立创 EDA」里一键关闭“允许 AI 提议修改板图”。布线、删除器件、改封装等更复杂的编辑不在当前白名单内。

---

## 2. 快速开始

### 方式 A：双击启动脚本（推荐）

双击项目目录里的 **`启动 PCB Copilot.vbs`**（也可以给它创建桌面快捷方式）。脚本会自动：

1. 在后台启动本地服务（端口默认 `8765`，被占用时自动顺延）；
2. 等待服务就绪（最多 20 秒）；
3. 用 Chrome / Edge 的应用窗口打开工作台（找不到时退回默认浏览器）。

再次双击不会重复启动服务，只会重新打开界面窗口。  
`停止 PCB Copilot.vbs` 用于停止后台服务（会提示 PID），停止后可关闭窗口。

### 方式 B：命令行（调试用，可看日志）

```powershell
git clone https://github.com/B612-shelter/PCB_Copilot.git
cd PCB_Copilot
pip install -r requirements.txt   # 仅 .xlsx 导入/导出需要 openpyxl；只用 CSV 可跳过
python app.py --port 8765
```

然后浏览器访问 `http://127.0.0.1:8765/`。端口被占用时程序会自动选择空闲端口，并写入 `data\runtime.json`。

首次打开看到的是**内置合成演示板 LumenDrive-M1**（96 × 60 mm、2 层、38 器件、140 焊盘、26 网络、278 段走线、55 过孔、故意留了 3 个 DRC 违规用于演示）。它不是真实工程，可以随便点、随便问。

---

## 3. 界面与功能

左侧导航栏有 7 个工作区（总览、板图、审查、物料、库存、连接、设置），右上角是快捷设置入口（AI / 嘉立创 / 工作台），底部是 AI 副驾。

| 工作区 | 能做什么 |
| --- | --- |
| **总览** | 板子关键指标（器件、网络、走线总长、DRC 问题）、当前板卡摘要、连接状态（嘉立创 / AI 模型）、规则预检摘要、AI 快捷指令 |
| **板图** | 交互式矢量板图：平移缩放、点选器件、高亮网络、悬浮查看信息、图层显隐、DRC 标记定位；**v0.3.14 起只保留矢量「分析视图」**，删除「嘉立创原图」切换、截图按钮和底部检查器条（「点选板图上的器件 / 查看审查」不再显示，器件定位与解读统一交给右侧 AI 副驾）。**分析视图会绘制真实铺铜（v0.3.8）与实心填充铜皮（v0.3.10），并按真实封装外形绘制器件（v0.3.9）**：顶层暖色、底层蓝色，同一层多块铜独立编号配色（v0.3.10 调色板扩到 10 色），实心为实际铺铜 / 填充铜皮、留空为未铺铜 / 避让区；`pcb_PrimitiveFill` 采集的实心铜皮（如 P1 端子的 +3.3V 铜皮）与 `Pour / Poured` 铺铜一并计入铜区、图例和图层显隐；连接器外壳改为透明描边，P1 下方 GND 与 +3.3V 两块铜皮和避让间隙可直接看到；**v0.3.13 起铺铜图例每一行都带小眼睛，可逐块排除 / 显示铜区**，左栏「当前板图」只保留板框尺寸与层数 |
| **审查** | 运行 6 项规则预检、调用嘉立创实时 DRC、按严重程度分组查看违规、点击违规在板图上定位、导出 Markdown 报告 |
| **物料** | 由板图数据自动汇总的 BOM（按位号分组），支持搜索、点击位号跳回板图并选中器件、导出 CSV |
| **库存** | 内嵌的「硬件物料核对清单 + 库存台账」：导入物料表、逐项打勾核对、登记本次用料、核对库存、库存台账与采购入库、立创核验、导出。左侧「库存」按钮带徽标：有待核对项显示剩余未核对数，否则有欠料时显示欠料项数 |
| **连接** | **嘉立创 EDA 统一连接卡片**（CLI 与 MCP 是同一套连接的两种用法，不再拆成两条通道）：安装与版本状态、本地工程（v0.3.13 起删除「运行中的会话」列表；v0.3.14 起删除「嘉立创原图」预览与截图入口）；主操作是等宽的橙色「启动嘉立创 EDA」和「连接嘉立创」（v0.3.11 起不再放同步板图按钮）；**「连接嘉立创」是唯一连接入口（v0.3.12）**：点击后同时启动 MCP 并自动挂接运行中的会话（优先窗口会话），成功后按钮变为绿色「已连接」，再次点击断开（停止 MCP + 解除挂接）；打开工程改为系统文件选择框直接选 `.eprj3` 等工程文件（v0.3.11，不再要求手输路径）；同一卡片内查看 MCP 模式 / PID / 端口 / 工具清单、受控写入开关；**v0.3.14 起两列并排：嘉立创 EDA 专业版在左列、AI 模型接口在右列**，两块连接信息同时可见；下方是整行的**最近变更队列**（确认执行 / 取消 / 撤销 / 在板图定位）。**画板约束技能**的启用开关位于板图工作区 AI 副驾面板顶部（只保留「是否启用这个技能」单行开关，只约束 AI 画板与审查，不展示文档统计 / 规则详情，也不再提供「用技能审查」按钮，不参与嘉立创连接）；内置提示词与补充约束在左侧「设置」中管理；API 余额在左侧栏紧凑显示 |
| **设置** | **v0.3.13 新增，v0.3.14 重构为只读内置 + 可编辑补充**。页面分三块只读内置内容（深色淡字、带「内置 · 只读」锁标，不可修改）：① 画板约束内置规则 `EASYEDA_SKILL_PROMPT`（667 字符）；② `EasyEDA API Skill` 提示词原文（`skills/easyeda-api/SKILL.md`，约 2 万字符，不展示 287 篇 API 文档）；③ `lceda-pro-review` 工程审查提示词原文（`skills/lceda-pro-review/SKILL.md`，约 4.7 千字符）。每次 AI 对话会把内置规则 + 两个 Skill 提示词 + 用户补充约束一并注入。下方「我的补充约束」是用户自己的可编辑内容（默认空白，留空表示只用内置内容），支持保存、清空补充、重新载入；「AI 辅助修改」只改这一段，生成修改稿填入编辑框但不自动保存，核对后再点「保存补充约束」生效。补充内容保存在 `data/settings.json` 的 `skills.easyeda_api.constraint` |

### AI 副驾

- **流式回答**：逐字输出；推理模型（如 `deepseek-reasoner`）的思考过程会折叠显示在“思考”块里。
- **工具调用**：AI 不只是聊天，它能调用工作台里的真实能力——选中器件、高亮网络、清除高亮、运行 DRC、查询器件详情、查询嘉立创 API 文档、通过 MCP 调用只读命令，并在回答里显示工具执行结果标签（例如“DRC 完成：发现 15 项违规”）。**v0.3.19 起单次提问内最多可连续调用 10 轮工具**（旧版 4 轮就会提示“工具调用次数已达上限”），足够完成“查网络 → 读图元 → 提议走线/铺铜/过孔修改 → 复核”这类多步改板。
- **工程级上下文记忆（v0.3.19）**：每个工程按板图 `pcb_uuid`（无 UUID 时退化为本地工程路径 / 工程标题）生成独立上下文键，对话记录、思考摘要、工具卡片与关联的变更卡片保存在 `data/ai_history.json`；刷新页面、重开工作台或切换工程后自动恢复各自工程的对话，不同工程之间互不串上下文；每次发送最近 30 条消息（后端保留最近 32 条 / 约 16 轮）给 AI，刷新后不用重新查板、重新解释。
- **待确认变更卡片**：当你让 AI 改板（如“把 R2 往上挪 5mm”“C2 换成 1uF”“R1 改名为 R11”）时，AI 会调用 `propose_component_change` 生成一张变更卡片，列出修改理由、修改前后对比（如 `(7.34, 19.22) mm → (25.00, 15.00) mm`）和目标工程；同时板图上会显示原位置高亮、虚线箭头与目标 ghost 框。**在你点击「确认执行」前，板图与工程文件不会有任何改动。**
- **快捷指令**：全面审查这块板、检查电源与地网络、找出未连接与单点网络、生成 BOM 摘要、解释当前选中器件等。
- **Markdown 渲染**：标题、列表、粗体、引用、代码、表格都能正常显示。
- **离线演示**：未配置 API Key 时，发送消息会得到内置的演示回答并带上“离线演示”标签，方便先体验交互流程。
- **聊天布局（v0.3.9）**：AI 副驾面板从上到下依次是标题栏 → 画板约束开关 → 欢迎卡片 / 对话记录（可滚动）→ 快捷提问与输入框（固定在面板底部）；`Enter` 发送、`Shift + Enter` 换行，回答生成中可点击停止按钮中断。

### 板图与 BOM 联动

- 在 BOM 里点击位号（如 `U1`）→ 自动切回板图并选中该器件，画布高亮与悬浮提示同步显示。
- 点击网络列表里的网络 → 板图上高亮该网络的全部焊盘与走线。
- 在审查里点击违规 → 回到板图定位到对应器件/位置；真实嘉立创工程还会尝试让嘉立创编辑器同步定位。

### 库存与物料核对（v0.3 新增，原桌面工具已内嵌）

左侧导航 **物料 → 库存** 就是原「硬件物料核对清单」的全部功能，数据已从桌面工具迁移到 `data/inventory/`（原工具目录和原文件保持不动）。工作区顶部有 4 个统计卡（核对进度、库存物料、欠料物料、最近变动），下面分「核对清单 / 库存台账」两个页签。

**核对清单流程（从头走一遍）**

1. 点 **导入物料表**（或直接把文件拖进页面/弹窗）：支持嘉立创导出的 BOM 与手写物料表（`.xlsx` / `.xlsm` / `.csv`，旧版 `.xls` 请先另存为 `.xlsx`）。
2. 弹窗会先预览：可改工作表、表头在第几行（1 基，黄底标出），以及 6 个列映射（名称（器件类型）必填、数值、厂家、规格型号、封装、数量（每套用量））；立创编号列自动识别。确认后点「生成清单」。
3. 在清单里逐项打勾（点方框或双击一行）。**打第一个勾**时会弹出「登记本次用料」：填写这份 BOM 做几套、是否「库存没有/为 0/不够的按起订量入库一次」；看计划表确认后可选：
   - **核对并扣库存**：按「每套用量 × 套数」扣库存；缺料按起订量 / 递增量入库（取 `起订量 + k × 递增量` 能覆盖缺口的最小值）。
   - **仅核对（不扣库存）**：只记核对打勾，库存不动。
   - 直接关闭弹窗 / 按 Esc = 这次不登记用料（库存不动）。
4. 打勾进度自动保存，重新打开、重新导入同一份 BOM 或点「重新读取」都会恢复；「清空清单」只清清单和它的进度，**不动库存台账**。
5. 其他清单操作：搜索、筛选（全部 / 未核对 / 已核对）、点表头排序、复制单行；**核对库存**会用台账给库存大于 0 的物料自动打勾，然后再次询问是否登记本次用料；**立创核验**见下；**导出核对清单**支持 Excel / CSV。

**库存台账**

- 匹配键 = 名称 + 数值 + 厂家 + 规格型号 + 封装（五项完全一致才算同一种物料，清单被立创重命名后仍能对上原台账）。
- 负库存 = 欠料（整行标红），零库存标黄；可按关键词搜索，双击一行或点铅笔可手动盘点：改库存（可为负 / 小数）、起订量、递增量；删除物料前会二次确认并记入流水。
- **按当前 BOM 采购入库**：按当前清单每套用量 × 套数计算建议采购量（可选「先扣现有库存，只补缺口」），确认后写入库存并记一条采购入库流水。
- **变动记录**：倒序查看核对登记 / 采购入库 / 手动调整 / 删除物料等流水（最多保留 400 条），点任意一条查看逐项「用 -x / 采购 +x / 库存 before → after」明细。
- **导出库存表**：导出 `.xlsx`，含台账与「变动流水」工作表。导出的文件保存在 `data/exports/`，同时浏览器会触发下载。

**立创核验**

- 点「立创核验」后，后台会按清单里的立创编号（没有编号时按规格型号搜索）到立创商城核验，并用立创的「器件类型」给清单命名（例如「贴片电容(MLCC)」）。
- 首次使用会自动打开浏览器走立创 OAuth 授权（PKCE，本机回调 `127.0.0.1:39477`），同意后自动继续；授权信息保存在 `data/inventory/立创授权.json`（含令牌，勿外传），之后会自动续期。
- 型号不符 / 未找到的项不会编造器件类型，可在结果表里点「商品页」复核；核验只改清单命名，**不改库存键与库存数量**。

**与旧桌面工具的关系**

- 迁移时已把原工具 `库存\库存台账.json`、`核对进度\*.json`、`settings.json`、`立创授权.json` 复制到 `data/inventory/`，所以第一次打开就已经是原来的 17 项清单、17 种库存（合计 918）和原有勾选进度。
- 旧桌面工具的程序文件没有改动，仍可单独打开；但它是独立程序，之后两边数据不会自动互相同步。如果以后只在 PCB Copilot 里使用，就一直用工作台里的「库存」即可。
- 如需把旧工具的更新带过来：停止服务后，把旧工具 `库存\库存台账.json`、`核对进度\`、`settings.json`（可选 `立创授权.json`）复制覆盖到 `PCB_Copilot\data\inventory\` 对应位置，再启动即可。

---

## 4. 接入 AI

打开右上角 **设置 → AI 模型**（或在 AI 副驾顶部的模型配置入口）：

1. 选择服务商预设，或选「自定义（OpenAI 兼容）」；
2. 确认 Base URL 与模型名（可点「拉取模型」从接口读取可用模型，也可手动输入）；
3. 粘贴 API Key → 点「测试连接」→ 显示“连接成功 · 模型 · 延迟 · 回复”即通过；
4. 保存。

已内置预设：

| 服务商 | 默认 Base URL | 说明 |
| --- | --- | --- |
| DeepSeek（默认） | `https://api.deepseek.com/v1` | `deepseek-chat` 支持工具调用；`deepseek-reasoner` 带思考过程 |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | 阿里云百炼兼容模式 |
| 豆包 · 火山方舟 | `https://ark.cn-beijing.volces.com/api/v3` | 模型 ID 或推理接入点 ID（`ep-xxxx`） |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | |
| Kimi · Moonshot | `https://api.moonshot.cn/v1` | 建议先“拉取模型”确认名称 |
| 硅基流动 | `https://api.siliconflow.cn/v1` | |
| OpenAI | `https://api.openai.com/v1` | 使用代理网关请选“自定义” |
| Ollama 本地模型 | `http://127.0.0.1:11434/v1` | 需本机先启动 Ollama，Key 可留空 |
| 自定义（OpenAI 兼容） | 自行填写 | vLLM、LM Studio、One API 等 |

**说明**

- 默认把 API Key 保存在本机 `data/settings.json` 中（明文文件，界面里掩码显示），也可以用环境变量 `PCB_COPILOT_API_KEY` 提供（不落盘、优先级更高）；任何情况下 Key 都只会发给你配置的 AI 接口。
- 不同模型对“工具调用”的支持不同：不支持工具的模型仍可正常聊天，只是不会出现工具执行标签。

---

## 5. 连接嘉立创 EDA 专业版

### 前置条件

- 需要本机已安装 **嘉立创 EDA 专业版**（`lceda-pro`，实测 V4.1.126），并启用其官方 CLI。程序会在 PATH、`E:\lceda-pro`、`C:\Program Files` 等常见位置查找，也可以在「设置 → 嘉立创」或「连接」页里手动指定 `lceda-pro.exe` 路径。
- 一个本地 `.eprj3` 工程。项目自带官方示例：`samples\official-example\eprj3-example.eprj3`，可以直接拿来试。

### 连接步骤

1. 打开工具，点击左侧 **连接**（或总览连接状态卡里的「连接中心」）；
2. 点「打开本地工程…」（总览的「打开本地工程」/「打开工程」或板图左栏「切换」也会打开同一个窗口），从已扫描列表选一个工程，或点 **「选择工程文件…」** 在系统文件选择框里直接选你电脑上的 `.eprj3`（v0.3.11 起不再要求手输路径）；
3. 工具会调用嘉立创 CLI 开一个独立会话打开该工程，并自动挂接、载入板图与 DRC；
4. 打开成功后，顶栏状态变为 **「嘉立创 · 已连接」**，板图来源徽标显示「嘉立创实时同步」；
5. 需要重新拉取最新快照时，在板图工作区点 **「同步板图」**（连接页不再放同步板图按钮）；总览右上仍保留快捷同步入口；在审查页点「运行实时 DRC」会直接在嘉立创里执行 DRC 并取回结果。

> 如果你已经在嘉立创 EDA 里打开了工程，点「连接嘉立创」会自动挂接运行中的会话（优先窗口会话，同一工程复用已有会话，不会重复开窗）；按钮随后显示绿色「已连接」，再次点击即断开（停止 MCP 并解除挂接）。连接页不再单独显示「运行中的会话」列表，会话统一由「连接嘉立创」自动挂接。

### 能同步的数据

板名与工程信息、板框尺寸、层栈、器件（位号 / 封装 / 数值 / 坐标 / 所在层）、焊盘、网络表、走线（含各段长度）、过孔、铺铜（边框 + 实际填充几何，见下）、丝印、DRC 结果。

### 铺铜、分铜区与实心填充铜皮（v0.3.8；v0.3.10 补全 Fill）

分析视图不再只画走线，会按嘉立创真实铜皮几何绘制**铺铜区 / 分铜区 / 实心填充铜皮**：

- **采集**：`core/jlc_snapshot.js` 同时读取三类铜图元——每个 `Pour` 的边框 `complexPolygon`、每个 `Poured` 的 `pourFills[].path`（复合多边形，外环 + 避让孔洞），以及每个 `pcb_PrimitiveFill.getAll()` 的实心填充铜皮 `complexPolygon`（v0.3.10 新增，字段 `fills[]`）。`core/board.py` 解析 `R/L/ARC/CIRCLE/贝塞尔` 等图元，自动识别嘉立创 V4.1.126 中 `pourFills.path` 坐标比边框小 10 倍的问题并统一到板图 mil 坐标；`Fill` 的 `complexPolygon` 与板框同量纲，单独归一化成 `source: "fill"` 铜区，输出 `rings`、包围盒、面积 `area_mm2` 与标签位置。
- **画法**：`BoardViewer._drawPours()` 使用 `Path2D` + `nonzero` 填充规则，实心区域就是实际铺下的铜，内部孔洞（避让区）保持留空；底层先画、顶层后画，**暖色系（红 / 橙 / 粉 / 黄等 10 色）代表顶层铜区，蓝色系（蓝 / 青 / 紫等 10 色）代表底层铜区**；同一层多块铜（含 Fill 实心铜皮）按块独立配色并编号。铺铜边框用虚线标出分铜区范围；连接器外壳采用透明描边，不遮挡其下方铜皮。
- **判读**：画布上直接标注「顶层铜区 N / 底层铜区 N」；左下角 `#pourLegend` 图例汇总每块铜区的图层、编号、网络与面积。以 `MP4560-DCDC模块_copy` 为例：同步后共 **9 块铜区（顶层 7 块 + 底层 2 块）**——顶层 GND 铺铜 2 块（961 + 42.1 mm²）、VIN 填充 3 块（4.3 + 4.3 + 25.9 mm²）、`$1N813` 填充 1 块（31.9 mm²）、**`+3.3V` 填充 1 块（101 mm²）**；底层 GND 铺铜 1 块（1180 mm²）与 VIN 填充 1 块（105 mm²）。**P1 接线端子下方：1 脚（+3.3V）落在 `e2694` +3.3V 铜皮内，2 脚（GND）落在 `e95` GND 铺铜内，两块铜之间的避让间隙与嘉立创原图一致**。在左侧「图层与标记」里隐藏顶层，即可单独查看底层 GND / VIN 两块铜区；留空处就是未铺铜 / 避让区。

### 定位与器件外形

- 点选器件、BOM 位号或 DRC 违规时，工作台会尝试调用嘉立创编辑器定位到对应位置；需要看器件解释或让 AI 定位时，直接在右侧 AI 副驾提问（例如「定位 R2」）。
- **v0.3.14 起删除板图里的「嘉立创原图」视图、截图按钮、底部检查器条与所有自动截图逻辑**：连接嘉立创后编辑器本身就是打开的，工作台只保留实时矢量分析视图，不再生成或预览 `data/captures/` 截图（旧截图文件保留在磁盘，可在清理数据时删除）。
- **器件外形与连接器（v0.3.9；v0.3.10 透出铜皮）**：同步时 `core/jlc_snapshot.js` 通过 `pcb_Primitive.getPrimitivesBBox([componentId])` 采集每个器件的真实封装包围盒（含丝印 / 焊盘），`core/board.py` 把它转换成板图坐标下的 `body{cx,cy,w,h}`；前端 `compBBox()` 优先使用 `body.cx/cy` 定位，因此像 DC-DC 模块右侧 `P1`（WJ500V-5.08-2P 接线端子）会按约 10.5×10.5mm 的真实外形绘制外壳、内框与进线侧条纹，两个通孔焊盘按 2mm 圆焊盘显示；悬浮提示会标明「连接器 / 接头」。同时修正嘉立创 V4.1.126 通孔椭圆焊盘「宽为 mm、高为 mil」的混合单位问题（如 `["ELLIPSE",2,78.7]` 还原为 2mm 圆）。v0.3.10 起连接器外壳改为极淡透明填充 + 琥珀色描边，不再用不透明深色底盖住下方铜皮，因此能直接看到 P1 压着的 +3.3V 和 GND 两块不同铜皮。

### 已知限制

- 仅支持**本机嘉立创 EDA 专业版**及本地 `.eprj3` 工程；不支持直接打开在线云端工程或嘉立创商城工程。
- 需要嘉立创 CLI 可用；未安装或路径不对时，「连接」页会给出提示并允许手动指定。
- 同步效果取决于嘉立创当前打开的工程是否已加载出 PCB：如果刚打开还没渲染完，稍等 1–2 秒再点一次同步即可。若同一工程已在另一个会话打开，优先复用该会话。
- 本版本默认**只读分析**；写入走独立的受控流程（见下方「MCP 通道与受控写入」），且可以在设置中关闭。

### MCP 通道与受控写入（v0.2 新增）

#### MCP 通道是什么

嘉立创 EDA 专业版 V4.1.126 自带 MCP 服务：`lceda-pro.exe --mcp http --port <端口> --token <令牌>`（只监听 `127.0.0.1`）。它对外暴露 3 个元工具：`lceda-pro.help`、`lceda-pro.discover`、`lceda-pro.call`，底层对应 CLI 的 `doc.api` / `session.*` / `invoke` 等命令。

工作台内置了一个纯标准库实现的 MCP 客户端（`core/mcp.py`）：

- 需要时自动拉起 `lceda-pro --mcp http`（优先端口 3030，被占用时顺延，随机令牌鉴权，不暴露令牌）；
- 通过 JSON-RPC 2.0 完成 `initialize → tools/list → tools/call`；
- 在「连接」页的 **嘉立创 EDA 专业版** 统一连接卡片的「MCP 模式」一行与 MCP 工具区，可以查看运行状态、PID、端口、协议版本与工具清单；v0.3.12 起「连接嘉立创」= 启动 MCP + 自动挂接运行中的会话，按钮成功后显示绿色「已连接」，再次点击断开（CLI 与 MCP 同属一套 `lceda-pro` 连接，只在这里统一管理）。

#### AI 能用 MCP 做什么

| 工具 | 作用 | 是否写入 |
| --- | --- | --- |
| `jlc_api_doc` | 查询 `eda.*` 扩展 API 文档（类名/方法名/关键词），确认修改接口的正确用法 | 只读 |
| `jlc_mcp` | `action=help / discover` 查询 CLI 命令帮助；`action=call` 只允许调用只读白名单（`doc.api`、`doc.format`、`doc.external`、`session.list`、`functions`、`format.validate`、`doctor`）；`invoke` / `open` / `session.close` 等会被拒绝 | 只读 |
| `propose_component_change` | 生成一张待确认变更卡片（不会执行） | 生成待确认 |
| `list_board_primitives` | 读取走线（track）、铺铜（pour）与过孔（via）的 primitive id、网络、层、毫米坐标 / 轮廓 / 外径 / 孔径（v0.3.15；过孔读取 v0.3.20） | 只读 |
| `propose_primitive_change` | 生成走线 / 铺铜 / 过孔的新增、修改、删除待确认变更卡片（不会执行，v0.3.15；过孔 v0.3.20） | 生成待确认 |

#### 受控写入支持的操作

| action | 说明 | 校验 |
| --- | --- | --- |
| `move` | 移动器件（`x_mm`、`y_mm`，可选 `rotation`） | 坐标必须在板框范围内（相对板框包围盒左上角，X 向右、Y 向下，单位 mm，与画布悬浮提示显示一致） |
| `set_value` | 修改器件值（`value`，如 `1uF`、`10kΩ`，1–40 个字符） | 与当前值不同；写入 `otherProperty.Value`，并在器件名不是公式时同步 `name` |
| `set_designator` | 修改位号（`new_designator`，如 `R11`） | 字母开头，字母/数字/下划线，最长 16 个字符，且不得与现有位号重复 |
| `add_track` / `update_track` / `delete_track` | 新增、修改、删除走线（v0.3.15）：net、layer、`x1_mm/y1_mm/x2_mm/y2_mm`、`width_mm` | 网络必须在板图网络表内；层必须为铜层；坐标在板框内；线宽 0.05–5.0 mm、长度 ≥ 0.1 mm；修改/删除需提供 `list_board_primitives` 查到的 id |
| `add_pour` / `update_pour` / `delete_pour` | 新增、修改、删除铺铜（v0.3.15）：net、layer、`polygon_mm` 外轮廓、name、priority、fill_method、preserve_silos | 网络/铜层合法；轮廓 ≥ 3 点、≤ 64 点、面积 ≥ 0.5 mm²、不自交且位于板框内；名称唯一；修改/删除需提供 id；铺铜边框线宽受嘉立创 API 限制固定 0.2 mm，不支持自定义 |
| `add_via` / `update_via` / `delete_via` | 新增、修改、删除过孔（v0.3.20）：net、`x_mm/y_mm`、`diameter_mm`、`hole_mm`（贯通顶层到底层，无 layer） | 网络必须在板图网络表内；坐标在板框内；外径 0.2–5.0 mm、孔径 0.1–4.0 mm 且至少比外径小 0.05 mm；修改/删除需提供 `list_board_primitives` 查到的 id |

#### 一次受控修改的完整流程

1. **提议**：你对 AI 说“把 R2 挪到左上角”或“把这段走线加粗 / 在右下角补一块 GND 铺铜 / 删掉这个悬空过孔”，AI 分别调用 `propose_component_change` 或 `propose_primitive_change` → 聊天里出现待确认卡片，板图上出现预览（器件为起点高亮、虚线箭头和目标 ghost 框；走线为青色目标线段；铺铜为轮廓前后对比；过孔为前后圆环与钻孔对比）；状态为 `待确认`。
2. **确认前**：工程文件和嘉立创编辑器都不会被修改；卡片可点「取消」（状态 → `已取消`），也可点「在板图定位」重新查看预览。
3. **确认执行**：只有点击卡片上的「确认执行」后，工作台才会：
   1. 校验当前板图快照、挂接的嘉立创会话和工程路径仍与变更生成时一致（否则标记为 `已失效`，防止改错板）；
   2. 若变更记录含本地工程路径，把工程文件（`.eprj3`）及同级 `pcb/`、`sch/`、`panel/` 目录完整复制到 `data/backups/<变更号>_<时间戳>/`；通过嘉立创客户端直接打开的云端 / 团队工程没有本地路径时跳过文件级备份并在结果中提示（v0.3.15）；
   3. 通过 MCP `lceda-pro.call` → `invoke` 在嘉立创会话里执行修改：器件调用 `eda.pcb_PrimitiveComponent.modify(...)`；走线调用 `eda.pcb_PrimitiveLine.create / modify / delete`；铺铜调用 `eda.pcb_PrimitivePour.create / modify / delete` 并自动执行 `rebuildAllCopperRegions()` 重建覆铜；过孔调用 `eda.pcb_PrimitiveVia.create / modify / delete`；最后调用 `eda.pcb_Document.save()`；
   4. 校验修改后的坐标 / 线宽 / 轮廓 / 网络 / 层 / 名称等与目标一致（走线修改只发送真正变化的字段，避免 EDA 自动分段换 id；若换 id 会记录新 id 供撤销），并比对 `pcb/*.epcb2` 的修改时间、大小和哈希，确认文件真正落盘（`disk_verified`，无本地路径时跳过落盘校验）；
   5. 自动重新同步板图，状态变为 `已执行`；如果刷新失败也会保留结果并提示手动同步。
4. **撤销**：已执行的变更可点「撤销修改」，工作台会先做一次撤销前备份（`<变更号>_undo_<时间戳>/`，无本地路径时同样跳过），按 `after → before` 反向执行同一套校验与落盘流程，状态变为 `已撤销`；撤销铺铜删除时会按原参数重建并自动重建覆铜。
5. **失败与过期**：任何一步失败会记为 `执行失败` / `撤销失败` 并保留原因；板图变化导致前置条件不满足会记为 `已失效`。服务重启时若上次正处于执行中，会保守标记为失败并提示先同步确认。

#### 变更记录与备份

- 变更记录保存在 `data/changes.json`（最多保留最近 80 条，界面显示最近 30 条）；「连接」页的“最近变更”队列显示全部历史并支持再次操作。
- 每次执行/撤销前的备份都在 `data/backups/` 下，可直接用备份目录里的 `.eprj3` 与 `pcb/` 还原工程。
- 状态流转：`待确认 → 执行中 → 已执行 / 执行失败 / 已失效`；`已执行 → 撤销中 → 已撤销 / 撤销失败`；`待确认 → 已取消`。

#### 关闭受控写入

打开 **设置 → 嘉立创 EDA**，关闭 **「允许 AI 提议修改板图（受控写入）」**：之后 AI 的 `propose_component_change` 与 `propose_primitive_change`（走线 / 铺铜 / 过孔）都会被拒绝，只能做分析与只读 MCP 查询。已有的待确认变更也不能再执行。

### 内置 EasyEDA API Skill → 画板约束技能（v0.3.3 新增；v0.3.6 改为纯画板约束）

工作台已把嘉立创官方 **EasyEDA API Skill**（`skills/easyeda-api/`，v1.0.3，MIT，作者 JLCEDA）接入本地工具，作为 **AI 画板与审查约束技能**。它**不负责连接嘉立创EDA**：嘉立创连接统一由 CLI / MCP 完成；技能不再依赖 Node.js、不启动 Bridge、不需要 `run-api-gateway.eext` 扩展。

- **板图工作区 AI 副驾面板顶部「画板约束」单行开关**（v0.3.7 从左侧栏移入；v0.3.8 精简）：只显示「画板约束 · 是否启用这个技能：已启用 / 未启用」，不再展示文档规模统计、枚举 / 接口数量和四条规则详情，也移除了「用技能审查」按钮；连续点击开关不会再卡在「切换中…」。
- **内置内容只读与「我的补充约束」（v0.3.14 重构）**：左侧导航「设置」页上方分三块只读展示（深色淡字 + 「内置 · 只读」锁标，不可编辑）：① 画板约束内置规则 `EASYEDA_SKILL_PROMPT`（667 字符，禁止启动 Bridge 等边界）；② **EasyEDA API Skill** 提示词原文（`skills/easyeda-api/SKILL.md` 去掉 frontmatter 的正文，约 2 万字符；只放提示词，不展示 287 篇 API 参考文档）；③ **lceda-pro-review 工程审查**提示词原文（v0.3.14 新增 `skills/lceda-pro-review/`，约 4.7 千字符，包含 .epru 解析、审查清单、连线重建方法与汇报口径）。三块内置内容不可修改，会随每次 AI 对话一起发给 AI 副驾。
- **「我的补充约束」可编辑**：设置页下方是用户自己的补充约束（默认为空，留空表示只用上方内置内容），保存在 `data/settings.json` 的 `skills.easyeda_api.constraint`；支持「保存补充约束」「清空补充」「重新载入」。「AI 辅助修改」只改这一段：AI 会按自然语言返回补充约束修改稿并填入编辑框，不会动内置技能提示词，也不会自动保存，需核对后再点「保存补充约束」生效（v0.3.13 首次加入，v0.3.14 改为只编辑补充部分）。
- **启用后的作用**：`skills.easyeda_api.enabled=true` 时，AI 的系统提示词会注入当前生效的画板与审查约束（必须先用 `easyeda_skill` 查文档再下结论、遵循命名与坐标单位规范、改板走待确认变更、审查必须给板图证据与文档依据），同时 `easyeda_skill` 只读工具会提供给 AI；关闭后不注入约束，也不向 AI 提供该工具。
- **AI 副驾只读工具 `easyeda_skill`**：`action=search` 按关键词检索 API 参考与开发指南；`action=read` 精读指定文档（每次最多约 1.4 万字符）；`action=status` 查看技能启用状态与文档规模。文档按需检索，不会把 287 篇文档整包塞进提示词。
- **安全边界**：`easyeda_skill` 只读；涉及改板仍走既有受控写入流程（`propose_component_change` → 用户确认 → 备份 → 执行 → 校验）。

**HTTP 接口**：`GET /api/skills/easyeda/status`、`POST /api/skills/easyeda/toggle`（`{"enabled": true|false}`）、`GET /api/skills/easyeda/constraint`（返回生效全文 `text`、内置只读全文 `builtin_text`、用户补充 `custom_text`、`is_custom`、`chars`、`builtin_chars`、`custom_chars` 与 `sections[]`（三块只读内置内容各自的名称 / 来源 / 字符数 / 原文））、`POST /api/skills/easyeda/constraint`（`{"text": "..."}` 保存用户补充约束，允许为空表示只使用内置内容，上限 60000 字符）、`POST /api/skills/easyeda/constraint/revise`（`{"text": "当前补充约束", "instruction": "..."}` 让 AI 只返回补充约束修改稿，不保存）；`/api/bootstrap` 与 `/api/jlc/status` 也会返回 `easyeda_skill`（含 `enabled` / `active`）状态。

> 详细 API 参考文档见 [`skills/easyeda-api/SKILL.md`](skills/easyeda-api/SKILL.md)。该 Skill 自带的 `scripts/bridge-server.mjs` 仅作为官方文档原样保留，工作台不使用；本地运行不需要 Node.js，也无需 `npm install`。

---

## 6. 目录结构

```
PCB_Copilot/
├─ app.py                    程序入口（调用 core/server.py）
├─ 启动 PCB Copilot.vbs      启动脚本（隐藏启动服务 + 应用窗口）
├─ 停止 PCB Copilot.vbs      停止脚本
├─ README.md
├─ assets/                   应用图标与界面截图（icon.png / icon.ico / screenshot-overview.png）
├─ core/
│  ├─ config.py              路径、默认设置、AI 服务商预设
│  ├─ server.py              HTTP 服务与全部 API
│  ├─ ai.py                  OpenAI 兼容客户端（流式、工具调用、离线演示）
│  ├─ board.py               板图模型归一化、统计、规则预检
│  ├─ demo_board.py          内置合成演示板
│  ├─ jlc.py                 嘉立创 CLI 与会话封装
│  ├─ mcp.py                 嘉立创官方 MCP 客户端（纯标准库，托管 lceda-pro --mcp http）
│  ├─ easyeda_skill.py       内置 EasyEDA API Skill：画板约束文档索引 / 检索与启用开关（v0.3.6 起不含 Bridge）
│  ├─ inventory.py           库存工作区后端：清单导入/核对、库存台账、采购入库、导出、立创核验（v0.3）
│  └─ jlc_snapshot.js        在嘉立创会话中提取 PCB 快照的脚本
├─ skills/
│  ├─ easyeda-api/          嘉立创官方 EasyEDA API Skill 提示词与 API 文档（内置只读；不启动其 Bridge）
│  └─ lceda-pro-review/     立创EDA专业版工程审查 Skill（v0.3.14 内置只读提示词 + 参考脚本）
├─ static/                   前端（原生 HTML/CSS/JS，无构建步骤）
│  ├─ index.html
│  ├─ app.css
│  ├─ app.js
│  └─ favicon.*
├─ samples/
│  ├─ official-example/      嘉立创 EDA 官方示例工程（eprj3-example.eprj3）
│  └─ inventory/示例BOM.xlsx 库存工作区的示例 BOM（不碰真实数据，可放心试用）
└─ data/                     运行时数据（可清理）
   ├─ settings.json          AI / 嘉立创 / 界面设置（含 API Key，注意隐私）
   ├─ board_cache.json       上一次同步的真实板图缓存
   ├─ changes.json           受控写入的变更记录（状态、前后对比、备份、执行结果）
   ├─ ai_history.json        v0.3.19 按工程保存的 AI 副驾对话上下文（刷新 / 切换工程自动恢复）
   ├─ backups/               每次执行/撤销前的工程备份（<变更号>_<时间戳>/）
   ├─ runtime.json           当前服务端口与 PID
   ├─ captures/              v0.3.13 及以前生成的嘉立创原图截图（v0.3.14 起不再自动截图，可删除）
   ├─ exports/               导出的 BOM、报告、核对清单与库存台账
   ├─ tmp/                   临时文件（当前为空）
   ├─ browser_profile/       应用窗口使用的独立浏览器配置目录
   └─ inventory/             库存工作区数据（从原硬件物料核对工具迁移）
      ├─ 库存台账.json       库存台账、起订规则与变动流水
      ├─ settings.json       当前清单路径、工作表、表头行、列映射、上次套数
      ├─ 立创授权.json       立创 OAuth 令牌（含敏感令牌，勿外传）
      ├─ 核对进度/           每份 BOM 的勾选进度、立创命名、用料登记
      └─ boms/               导入文件副本（按内容哈希分目录）
```

---

## 7. 数据与隐私

- 所有数据都在项目目录下的 `data\` 中（运行时自动创建，已加入 `.gitignore`），不上传到任何自建服务器。
- 对外网络请求只有：**你配置的 AI 接口**（发送对话内容与当前板图摘要作为上下文）、嘉立创 EDA 自身的本地进程调用，以及**使用「立创核验」时**访问立创商城的官方 OAuth / MCP 接口。MCP 通道只监听 `127.0.0.1` 的随机空闲端口，使用每次启动随机生成的令牌，不接受外部连接；立创 OAuth 回调只监听本机 `127.0.0.1:39477`。EasyEDA API Skill 仅作为本地文档约束与只读检索使用，不启动 Bridge、不监听任何端口。
- 受控写入执行前会把工程备份到 `data/backups/`；`data/changes.json` 记录每次变更的提议原因、前后值与执行结果（不包含 API Key）。
- `data/settings.json` 中 API Key 为明文，`data/inventory/立创授权.json` 含立创 OAuth 令牌，请不要把这些文件发给别人；界面中只显示掩码。
- 重置方法：先运行「停止 PCB Copilot」，再删除 `data\settings.json`（重置 AI 设置）、`data\board_cache.json`（重置板图缓存）或 `data\changes.json` 与 `data\backups\`（清空变更历史与备份），重新启动即可回到默认演示状态。库存数据可单独重置：删除 `data\inventory\` 下的 `库存台账.json`、`核对进度\`、`boms\`、`settings.json`（以及 `立创授权.json` 重新授权），重启后回到空清单/空台账；重置前建议先在工作台里导出库存表备份，或在界面里用「清空台账 / 清空清单」。
- 导出文件位于 `data/exports/`，旧版嘉立创原图截图位于 `data/captures/`（v0.3.14 起不再新增）；导出文件可从界面里的链接直接查看或复制下载。

---

## 8. 常见问题

**Q：双击快捷方式没反应 / 很久没弹窗？**
先看 `data\runtime.json` 是否更新；或打开终端执行 `python app.py --port 8765` 查看报错。脚本找不到 `pythonw.exe` 时会弹窗提示安装 Python 3.10+。可设置环境变量 `PCB_COPILOT_PYTHONW` 指向你的 `pythonw.exe`。

**Q：提示无法连接 AI / 401 / 模型不存在？**
检查 Base URL 是否以 `/v1` 结尾、Key 是否有效、模型名是否在对应平台可用（可点「拉取模型」）。国内直连 OpenAI 可能需要自备代理网关，可选“自定义”。

**Q：AI 回答里没有出现工具调用？**
部分模型不支持 function calling，换用支持工具调用的模型（如 `deepseek-chat`）即可。离线演示中出现的工具标签只是本地演示效果，并未真正执行。

**Q：嘉立创显示已安装，但同步提示“这块 PCB 还是空的”？**
确认工程里有 PCB 且嘉立创编辑器已完成加载；如果同一工程已在另一个会话打开，工具会自动复用。也可以关闭多余的嘉立创窗口后重试。

**Q：AI 说改了板子，但嘉立创里没变化？**
v0.2 起 AI 不能直接改板：它只会生成待确认卡片。请点击卡片或「连接 → 最近变更」里的「确认执行」；只有点击后才通过 MCP 写入。若卡片显示「已失效」，说明生成后板图又变了，让 AI 重新生成即可。若提示“找不到位号”或“尚未连接会话”，请先同步嘉立创板图。

**Q：误点了「确认执行」怎么办？**
已执行的变更卡片上有「撤销修改」，点击后会把器件恢复到修改前状态（撤销前同样会先备份到 `data/backups/`）。也可以在 `data/backups/<变更号>_<时间戳>/` 里找到修改前的完整工程备份手动还原。

**Q：嘉立创 MCP 通道启动失败怎么办？**
先在「连接」页确认嘉立创 EDA 可执行路径正确，然后点击 MCP 卡片里的「刷新状态」重试。程序会优先使用 3030 端口，被占用时自动顺延；常见原因是 `lceda-pro.exe` 正在更新或被安全软件拦截子进程。

**Q：我的工程很大，同步会不会很慢？**
v0.2 为全量快照，常规双面板通常在数秒内完成。超大板（上千器件）可能需要多等几秒。受控写入每次只改一个器件的单个属性，速度与同步时间接近。

**Q：数据放在别的盘可以吗？**
整个文件夹可以整体移动，但移动后请重新创建桌面快捷方式（快捷方式里记录了脚本路径）。`data\` 可随时删除，程序启动会自动重建。

**Q：库存里点「导入物料表」没反应 / 提示缺少 openpyxl？**
读写 `.xlsx` 需要 Python 包 `openpyxl`。在终端执行 `python -m pip install openpyxl` 后重启服务即可；已安装 `openpyxl` 的情况下无需额外配置。

**Q：立创核验一直停在「等待授权」？**
首次核验会调用系统默认浏览器打开立创授权页，登录并点「同意授权」后页面提示成功即可回到工作台等它自动继续；若浏览器没弹出，确认本机 `39477` 端口没有被其他程序占用，或复制服务日志里的授权链接手动打开。授权过期后会自动续期；需要重新授权时删除 `data\inventory\立创授权.json` 再点「重试」。

**Q：清空清单会把库存也清掉吗？**
不会。「清空清单」只清除当前清单和它的打勾进度，库存台账不受影响；「清空台账」才会清空全部库存、起订规则与流水，且需要二次确认，建议先导出库存表备份。

**Q：原来桌面上的《硬件物料核对清单》还能用吗？**
能用，旧程序没有改动。但两边是独立数据：PCB Copilot 使用的是迁移到 `data\inventory\` 的副本，之后在旧桌面工具里改的库存不会自动同步回来；如需同步，请先停止服务再复制对应 JSON（见第 3 节）。之后建议统一在工作台的「库存」里使用。

**Q：导入的 BOM 表头识别错了怎么办？**
在导入弹窗的预览步骤里手动选择正确的「工作表」、修改「表头在第几行」（看黄底高亮行），必要时在「列对应」里手动指定各列，预览会立即刷新；确认无误再点「生成清单」。

---

## 9. HTTP 接口（开发参考）

本地服务只监听 `127.0.0.1`，所有接口返回 JSON（文件下载除外）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查，返回应用名、版本、端口、PID、数据目录 |
| GET | `/api/bootstrap` | 首屏数据：设置（脱敏）、当前板图、嘉立创状态与最近工程 |
| GET | `/api/settings` | 读取设置（API Key 掩码） |
| POST | `/api/settings` | 更新设置 |
| GET | `/api/board` | 当前板图快照与状态 |
| POST | `/api/board/demo` | 载入内置演示板 |
| POST | `/api/board/reset_focus` | 清除选中器件 / 高亮网络 |
| GET | `/api/jlc/status` | 嘉立创安装状态、会话、连接状态、写入开关与 MCP 通道状态 |
| GET | `/api/jlc/projects` | 可打开的本地工程（含内置示例） |
| POST | `/api/jlc/open` | 用嘉立创打开指定工程（同路径复用已有会话） |
| POST | `/api/jlc/attach` | 挂接到已运行的嘉立创会话 |
| POST | `/api/jlc/disconnect` | 断开当前工作台与嘉立创的挂接（不关闭编辑器进程） |
| POST | `/api/jlc/sync` | 从嘉立创同步板图快照 |
| POST | `/api/jlc/action` | 在嘉立创中执行定位操作（如选中器件、高亮网络、适应板框） |
| GET | `/api/changes` | 受控写入变更列表（最近 30 条，按创建时间倒序） |
| POST | `/api/changes/<id>/confirm` | 确认执行待确认变更（备份 → MCP 写入 → 保存 → 校验 → 重新同步） |
| POST | `/api/changes/<id>/cancel` | 取消待确认变更 |
| POST | `/api/changes/<id>/undo` | 撤销已执行变更（撤销前备份，反向写入并校验） |
| POST | `/api/mcp/start` | 启动托管的嘉立创 MCP 通道（已运行时直接返回状态） |
| POST | `/api/mcp/stop` | 停止托管的嘉立创 MCP 通道 |
| GET | `/api/skills/easyeda/status` | 内置 EasyEDA 画板约束技能状态（版本、文档规模、是否已启用 / 生效） |
| POST | `/api/skills/easyeda/toggle` | 启用 / 停用画板约束技能（`{"enabled": true\|false}`），持久化到设置并影响 AI 系统提示词与工具列表 |
| GET | `/api/skills/easyeda/constraint` | 读取画板约束：生效全文、内置只读全文、用户补充内容、`sections[]` 三块只读内置内容与 `is_custom` |
| POST | `/api/skills/easyeda/constraint` | 保存用户「我的补充约束」（`{"text": "..."}`，允许为空表示只使用内置内容，上限 60000 字符） |
| POST | `/api/skills/easyeda/constraint/revise` | AI 辅助修改「我的补充约束」（`{"text": "当前补充", "instruction": "..."}`），只返回补充约束修改稿，不改内置内容、不保存 |
| POST | `/api/ai/chat` | AI 对话（SSE 流式：思考、文本、工具调用、完成事件；单次提问最多 10 轮工具调用） |
| GET | `/api/ai/history?project_key=...` | 读取指定工程（缺省为当前板图工程）的 AI 对话上下文 |
| POST | `/api/ai/history` | 保存某个工程的 AI 对话上下文（`{"project_key": "...", "messages": [...]}`，传空数组可清空） |
| POST | `/api/ai/test` | 测试 AI 连接 |
| POST | `/api/ai/models` | 拉取模型列表 |
| GET | `/api/export/bom.csv` | 下载 BOM CSV |
| POST | `/api/export/report` | 导出审查报告（Markdown），返回访问地址 |
| GET | `/api/inventory` | 读取库存工作区完整快照（核对清单、库存台账、统计、立创核验运行状态） |
| GET | `/api/inventory/lcsc/status` | 轮询立创核验任务状态（running / done / error 与结果表） |
| POST | `/api/inventory/import/preview` | 上传物料表（`filename` + `data_base64`）或复用 `upload_id` 切换工作表/表头行，返回表头、列映射、前 8 行预览 |
| POST | `/api/inventory/import/apply` | 按 `upload_id` + `sheet` + `header_row` + `mapping` 生成核对清单 |
| POST | `/api/inventory/import/sample` | 载入内置示例 BOM（不碰真实数据，便于试用） |
| POST | `/api/inventory/toggle` | 勾选/取消勾选一项；首次打勾时返回 `prompt_usage: true` 提示登记用料 |
| POST | `/api/inventory/check_stock` | 按台账库存 > 0 给清单自动打勾，并提示登记用料 |
| POST | `/api/inventory/usage/plan` | 预览「登记本次用料」计划（`sets`、`auto_buy`），不写数据 |
| POST | `/api/inventory/usage/confirm` | 确认登记用料：`mode` 为 `deduct`（扣库存，缺料按起订量入库）/ `check`（仅核对）/ `skip`（不登记） |
| POST | `/api/inventory/reload` | 重新读取当前 BOM 文件（保留能对应上的勾选） |
| POST | `/api/inventory/clear` | 清空当前核对清单及其进度（不动台账） |
| POST | `/api/inventory/ledger/update` | 手动盘点：按 `key` 改库存、起订量、递增量（写一条手动调整流水） |
| POST | `/api/inventory/ledger/delete` | 从台账删除一个物料（`key`） |
| POST | `/api/inventory/ledger/clear` | 清空库存台账与变动流水 |
| POST | `/api/inventory/purchase/plan` | 预览「按当前 BOM 采购入库」计划（`sets`、`use_stock`），不写数据 |
| POST | `/api/inventory/purchase/confirm` | 确认采购入库（写库存并记采购入库流水） |
| POST | `/api/inventory/export/checklist` | 导出核对清单（`format`: `xlsx` 或 `csv`），返回文件 URL |
| POST | `/api/inventory/export/ledger` | 导出库存台账 Excel（含变动流水工作表），返回文件 URL |
| POST | `/api/inventory/lcsc/start` | 启动（或复用正在运行的）立创核验后台任务 |
| GET | `/api/exports/<file>` | 访问导出文件 |

---

## 10. 开发说明与路线

- 后端：Python 3 标准库（`http.server` + `urllib`），无第三方依赖（仅库存工作区读写 `.xlsx` 时用到 `openpyxl`）；线程安全的状态管理。
- 前端：原生 HTML / CSS / JavaScript，零构建、零框架；所有图形用 Canvas 2D 绘制。
- 修改前端后无需重启后端（刷新窗口即可）；修改 Python 代码后需要重启服务。
- 配置项集中在 `core/config.py`；AI 工具定义在 `core/ai.py` 的 `TOOLS` 中（`tools_for_settings` 按技能开关过滤 `easyeda_skill`，`EASYEDA_SKILL_PROMPT` / `EASYEDA_SKILL_DISABLED_PROMPT` 与 `builtin_skill_sections()` 负责内置规则 / 两个内置 Skill 提示词的只读拼装（两个 Skill 原文来自 `skills/easyeda-api/SKILL.md` 与 `skills/lceda-pro-review/SKILL.md`）；嘉立创在编辑器里执行的快照脚本是 `core/jlc_snapshot.js`；MCP 客户端在 `core/mcp.py`；受控写入的提议/校验/备份/确认/撤销逻辑在 `core/server.py`；库存工作区业务（清单导入核对、台账、采购、导出、立创核验与线程安全 `InventoryService`）在 `core/inventory.py`，HTTP 路由在 `core/server.py`，前端渲染与弹窗在 `static/app.js`（`inv*` 函数）与 `static/app.css`（`.inv-*` 样式）。内置 EasyEDA API Skill 的加载 / 文档检索 / 启用开关在 `core/easyeda_skill.py`（纯文档约束，不启动 Bridge），连接中心两列并排卡片、只保留矢量分析视图的板图 / AI 副驾面板顶部的「画板约束技能」开关与设置页只读内置 + 补充约束编辑在 `static/app.js`（`renderConnect` / `renderSettings` / `renderAiTools` / `renderBoardSide` / `toggleSkill`），样式为 `static/app.css` 的 `.jlc-unified-*` / `.connect-grid` / `.settings-builtin*` / `.ai-side-tools` / `.skill-toggle` / `.skill-switch`。

**v0.1.0 已实现**：5 个工作区、内置演示板、AI 流式对话 + 工具调用 + 离线演示、多服务商设置、嘉立创打开/挂接/同步/实时 DRC/定位/原图截图、BOM 与报告导出、启动/停止脚本与桌面快捷方式。

**v0.2.0 新增**：官方 MCP 客户端（托管 `lceda-pro --mcp http`，JSON-RPC 2.0，help/discover/call，只读命令白名单）、`jlc_api_doc` / `jlc_mcp` / `propose_component_change` 三个 AI 工具、受控写入闭环（move / set_value / set_designator；待确认卡片与板图预览高亮；执行前自动备份；MCP `invoke` 写入、读回校验、`save()`、`pcb/*.epcb2` 落盘指纹校验；自动重新同步；取消、撤销、失效检测、重启恢复；受控写入总开关）、连接中心 MCP 通道与最近变更队列。

**v0.3.0 新增**：内嵌「库存」工作区（左侧导航 物料 → 库存）：原「硬件物料核对清单」业务完整迁移到 `core/inventory.py`（线程安全 `InventoryService`）并接入 `/api/inventory/*`；支持 BOM 导入预览（工作表 / 表头行 / 6 列映射 / 前 8 行预览 / 拖拽 / 示例 BOM）、逐项打勾核对与进度自动保存、搜索筛选排序复制、登记本次用料（套数动态计划、仅核对 / 扣库存+缺料按起订量入库 / 跳过）、核对库存、重新读取、清空清单、库存台账（搜索、负库存标红、手动盘点、删除、清空、变动记录、按 BOM 采购入库）、导出核对清单 xlsx/csv 与库存台账 xlsx、立创核验（OAuth 2.0 PKCE + 后台任务轮询，按原工具口径命名且不改库存键）；原工具数据迁移到 `data/inventory/`，原桌面工具文件未改动。

**v0.3.1 修复与增强**：板图工作台左栏新增「API 余额」卡片，通过 `GET /api/ai/balance` 查询 DeepSeek `/user/balance`，显示总余额、充值/赠金拆分与更新时间，支持手动刷新和 5 分钟自动刷新；余额低于 5 元橙色预警、低于 2 元或不可用红色预警并弹出提示（非 DeepSeek 服务商优雅降级为「不支持查询」）。AI 副驾改为原位 DOM 更新，不再整条重建消息节点或重置打字动画，修复流式回答时回答框持续闪烁；点击停止后立即结束思考/工具/打字动画，思考状态显示「已暂停思考」，正在运行的工具标记为「已停止」。默认最大输出 tokens 提高到 32768（可设置范围 128–393216，旧配置 ≤2048 的思考型模型自动按 16384 生效），并区分 `finish_reason=length`，提示调大「最大输出 tokens」，不再误报「模型没有返回文本内容」。

**v0.3.2 库存台账精简**：库存台账「名称（器件类型）」列改为显示器件类型（如 10uH → 功率电感、100nF → 贴片电容(MLCC)、SS34 → 肖特基二极管），并优先采用立创核验结果，未核验的按原名称 / 数值 / 型号 / 封装本地推断；内部库存匹配键仍保留原名称，不会破坏已有库存。台账表精简为「序号 / 名称（器件类型）/ 规格型号 / 封装 / 厂家 / 库存状态 / 最近更新 / 操作」，删除数值列与起订 / 递增列；台账顶部只保留「最近更新」，台账页隐藏库存合计、物料种数、欠料、零库存等统计卡片；导出的库存表同步为新列结构。

**v0.3.3 内置 EasyEDA API Skill**：新增 `core/easyeda_skill.py` 把 `skills/easyeda-api/` 接入工作台：连接中心「CONNECTOR 04 · SKILL」卡片展示 Skill 版本、287 篇文档规模、Node.js / `ws` 依赖、Bridge 端口 / PID 与 EDA 扩展连接状态，并支持一键启动 / 停止 Bridge；AI 副驾工具 `easyeda_skill` 提供 `search` / `read` / `status` 只读检索，修改板图仍走受控提案；新增 `/api/skills/easyeda/status|start|stop` 接口。Bridge 启动后在 `127.0.0.1:49620–49629` 监听，需在嘉立创 EDA 专业版启用 `run-api-gateway.eext` 扩展后才会显示「EDA 已连接」。

**v0.3.4 连接中心合并为统一连接卡片**：把原本三张独立的「嘉立创 EDA 专业版（CLI 桥接）」「嘉立创 MCP 通道」「EasyEDA API Skill」卡片合并为一张「CONNECTOR 01 · JLCEDA」统一连接卡片；卡片内分栏展示基础连接 / 会话 / 本地工程 / 嘉立创原图，以及 CLI 桥接、MCP 通道、EasyEDA API Skill 三个通道的状态与启停按钮。AI 模型接口（CONNECTOR 02）与「最近变更」队列独立保留在下方两栏，原有 MCP 通道启停、写入开关、Skill Bridge 启停与 `easyeda_skill` 工具行为不变。

**v0.3.5 嘉立创连接再合并与 Skill 文档约束移入板图**：连接中心不再把「嘉立创 CLI 桥接」和「MCP 通道」拆成两个通道（两者本质是同一个 `lceda-pro` 程序的普通模式与 `--mcp http` 模式），统一合并为一张「嘉立创连接 · CLI + MCP 同一套连接」卡片，MCP 模式状态、PID / 端口、工具清单、启动 / 停止按钮与受控写入开关都并入该卡片，页面只保留 `CONNECTOR 01 · JLCEDA` 与 `CONNECTOR 02 · INTELLIGENCE` 两张卡；EasyEDA API Skill 的文档规模、四条文档约束（命名 / 检索 / 执行 / 改板）与 Bridge 启停移到板图工作区左侧栏的「API 文档约束」卡片（位于「API 余额」下方），可边看板图边查约束、直接启动 / 停止 Bridge 或点「问 AI」；`skillDocBlockHtml()` 统一渲染，`toggleSkill()` / `refreshJlc()` 在板图视图下自动刷新该侧栏卡片。

**v0.3.6 画板约束技能纯化**：明确 EasyEDA API Skill 的唯一用途是**约束 AI 画板与审查**，不再承担嘉立创连接：`core/easyeda_skill.py` 移除 Bridge 探测 / Node.js 依赖检测 / 子进程托管，改为纯本地文档索引、只读检索与启用开关；板图侧栏「画板约束技能」卡片去掉 Bridge 状态、启动 / 停止按钮与 `run-api-gateway.eext` 扩展提示，改为 **「是否启用这个技能」开关**（默认启用）与 **「用技能审查」** 按钮；设置项新增 `skills.easyeda_api.enabled` 并持久化，`POST /api/skills/easyeda/toggle` 取代原 start / stop 接口（`GET /api/skills/easyeda/status` 仅返回启用状态、版本与文档规模）。启用时 `core/ai.py` 向系统提示词注入画板与审查约束（依据文档、命名、坐标单位、改板走待确认变更、审查需证据与文档依据）并向 AI 提供 `easyeda_skill` 只读工具；停用后不注入约束、不提供该工具，直接调用会被拒绝。嘉立创连接仍然只走 CLI / MCP，不再需要启动任何 Bridge 或安装 EDA 扩展。

**v0.3.7 板图工作区布局整理**：把「API 余额」与「画板约束」从板图左侧栏移到 **AI 副驾面板顶部**（`#aiSideTools`，`renderAiTools()` 统一渲染），左侧栏只保留当前板图、图层与标记、网络与提示；AI 副驾的快捷提问与输入框上移到卡片下方、对话记录上方，快捷提问保持单行横向滚动；板图区在有嘉立创原图时默认按「嘉立创原图」显示（与嘉立创编辑器画面一致），仍可手动切回「分析视图」。余额刷新、技能开关、技能审查与连接中心相关提示文案同步适配新位置。

**v0.3.8 铺铜分铜区可视化与布局精简**：API 余额移回左侧栏「当前板图」下方压缩成紧凑卡片（总余额 + 状态徽标 + 服务商 + 充值 / 赠金 + 更新时间 + 刷新，高度约 58px），AI 副驾顶部「画板约束」只保留单行「是否启用这个技能」开关，删除 287 篇文档 / API 类枚举接口统计、四条规则与「用技能审查」按钮，AI 副驾对话区在 1600×1000 下高度约 713px（1366×768 约 481px）；分析视图新增真实铺铜渲染：后端采集 `Pour.complexPolygon` 边框与 `Poured.pourFills[].path` 复合多边形并自动处理 10× 坐标偏差，前端用 nonzero 填实心铜区并保留避让孔洞，底层先画、顶层后画，暖色顶层 / 蓝色底层，同层多块铜独立配色编号，画布标签（顶层铜区 1 / 2、底层铜区 1）与 `#pourLegend` 图例同步显示图层、网络、面积，隐藏顶层即可单独查看底层；同时修复连续点击技能开关卡在「切换中…」的问题（不再触发 `/api/jlc/status` 慢扫描）。

**v0.3.9 同步默认分析视图、副驾聊天布局与连接器真实外形**：`syncBoard()` 与 `boot()` 改为加载 / 同步后默认落到 `analysis` 视图，`captureNow()` 与手动切换「嘉立创原图」保持不变；AI 副驾 DOM 顺序调整为 标题栏 → 画板约束 → `#aiMessages`（欢迎卡片 / 对话记录，`flex:1` 可滚动）→ `.ai-composer`（快捷提问 + 输入框固定在底部，改顶部边框与阴影），1600×1000 下对话区约 714px、输入区 122px，1366×768 下对话区约 482px；同步新增真实封装包围盒采集（`core/jlc_snapshot.js` 的 `eda.pcb_Primitive.getPrimitivesBBox`），`core/board.py` 输出器件 `body{cx,cy,w,h}` 并修正通孔椭圆焊盘混合单位，前端 `compBBox()` 改用 `body.cx/cy` 定位，连接器按真实外壳绘制、检查器 / 悬浮提示显示「连接器 / 接头」；`P1` 实测 body 413.56×413.46mil（约 10.5×10.5mm）、焊盘 78.74×78.7mil（约 2mm 圆），`APP_VERSION` 升至 `0.3.9`。

**v0.3.10 补全实心填充铜皮（Fill）并与嘉立创原图对齐**：`core/jlc_snapshot.js` 新增采集 `eda.pcb_PrimitiveFill.getAll()`，快照输出 `fills[]`（`id / layer / net / fill_mode / line_width / complex_polygon`）与 `fills_count`；`core/board.py` 的 `_normalize_pour_geometry()` 新增 `raw_fills` 参数，把 Fill 实心铜皮归一化为 `source: "fill"` 铜区（独立 `rings`、`bounds`、`area_mm2`、`label_at`），`pours_count / stats.pours` 计入全部铜区；前端扩展顶层 / 底层调色板到 10 色，图例改名为「铺铜 / 铜皮分布」，tooltip 标明「实心填充铜皮」；连接器 `_drawBody()` 改为极淡透明底 + 琥珀色外壳 / 内框 / 进线侧条纹，避免不透明底盖住 P1 下方铜皮。实测 `MP4560-DCDC模块_copy` 共 **9 块铜区（顶层 7 块 + 底层 2 块）**：新增 Fill 6 个——顶层 VIN 3 块（e32 4.27 mm²、e33 4.27 mm²、e2408 25.91 mm²）、`$1N813` 1 块（e2691 31.87 mm²）、**`+3.3V` 1 块（e2694 101.26 mm²，异形 L 区域）**，底层 VIN 1 块（e2345 104.95 mm²）；数值校验 P1 1 脚（+3.3V，1749, 490.50 mil）落在 e2694 `+3.3V` 填充内，2 脚（GND，1749, 690.50 mil）落在 e95 `GND` 铺铜内，避让间隙与嘉立创原图一致；隐藏顶层后仅显示底层 GND（1180.24 mm²）与 VIN（104.95 mm²）两块铜区，1600×1000 / 1366×768 页面无控制台报错；`APP_VERSION` 升至 `0.3.10`。

**v0.3.11 连接中心主操作统一、同步板图归位板图页与文件选择框打开工程**：连接页（`renderConnect()`）移除「同步板图到工作台」主按钮以及会话行里的「同步 / 连接并同步」按钮，统一到板图工作区顶部「同步板图」；连接页的「启动嘉立创 EDA」与 MCP 启动按钮改为橙色 `.btn.primary`，按钮文案由「启动 MCP 模式」改为「连接嘉立创」（已连接时显示「断开连接」），提示文案同步更新；`attachSession()` 只挂接会话并提示去板图页点「同步板图」，不再在连接页自动同步；总览与板图左栏「切换」打开的「打开嘉立创工程」弹窗改用「选择工程文件…」按钮，移除手输路径输入框，按钮点击调用新接口 `POST /api/jlc/pick-project`，后端 `AppContext.pick_project_file()` 通过子进程运行 `core/pick_project.py` 弹出系统文件选择框（支持 `.eprj3 / .eprj2 / .epro2 / .eprj`，以 `python.exe` 启动、`CREATE_NO_WINDOW` 不弹黑窗，单行 JSON 返回所选绝对路径，取消返回空路径），选中后复用 `openProjectFromPath()` 打开并载入板图；弹窗列表按钮文案改为「打开」，文案同步去掉「手动输入路径」；`APP_VERSION` 升至 `0.3.11`。

**v0.3.12 统一「连接嘉立创」开关并固定按钮尺寸、移除会话行重复连接按钮**：`static/app.js` 用 `connectJlc()` / `disconnectJlc()` 取代原来的 `toggleMcp()` 与 `attachSession()`；点击「连接嘉立创」先 `POST /api/mcp/start` 启动 MCP，再拉取 `/api/jlc/status`，如尚未挂接则自动 `POST /api/jlc/attach` 挂接一个运行中的会话（优先 `headless=false` 的窗口会话）；点击绿色「已连接」时依次 `POST /api/mcp/stop` 与 `POST /api/jlc/disconnect` 完成统一断开，并同步刷新顶栏、总览与连接页；「运行中的会话」列表移除会话行里的「连接」按钮与 `connect-session` 分支，只显示状态徽标（已连接为绿色 `badge green`，未挂接为灰色 `badge gray` 运行中），栏目标题注明「由上方『连接嘉立创』统一连接」；按钮文案改为未连接橙色「连接嘉立创」、连接中「连接中…」、已连接绿色 `.btn.connected`「已连接」（`check` 图标，悬停提示点击断开）、断开中「断开中…」；`static/app.css` 为 `.jlc-unified-card .cc-actions` 设置 `grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto`，前两个主按钮始终等宽（1600×1000 实测均为 300.2×36px），新增 `.btn.connected` 绿色渐变样式与加载指示器，不再出现灰白「断开连接」导致宽度跳变；同步更新 `syncBoard` / 实时 DRC 提示与步骤说明。实测：已连接态点击「已连接」→ 变为橙色「连接嘉立创」，两个主按钮均 300.2px，会话徽标变「运行中」、顶栏变「嘉立创 · 待连接 1」；再点击「连接嘉立创」→ 自动启动 MCP 并挂接会话，按钮变绿色「已连接」（300.2px），会话徽标「已连接」、顶栏「嘉立创 · 已连接」，会话区无可点击连接按钮，控制台无报错。`APP_VERSION` 升至 `0.3.12`，`README.md` 同步更新。

**v0.3.13 连接页竖排整理、铜区逐块小眼睛与设置页画板约束编辑**：① 连接页删除「运行中的会话」整块列表与状态表里的「运行中会话」计数，`.connect-grid` 改为单列，嘉立创 EDA 专业版卡片与 AI 模型接口卡片上下竖排（1600×1000 实测两块宽度均 1420px，JLC 201–745px、AI 761–1553px，可同时看到两块卡片头部与关键字段）；② 分析视图 `#pourLegend` 的 9 块铜区每一行改为可点击按钮，右侧带小眼睛，点击或点眼睛即可单独排除 / 显示该铜区并重绘画布（`S.ui.hiddenPours` 记录 `layer:idx`，`_drawPours()` 跳过被排除铜区的填充、标签与边框，`layers-all-on` 与快照切换会清空排除状态；隐藏整层时图例同样显示层隐藏，点击顶层铜区行会同时恢复顶层）；③ 「当前板图」的 `info-grid` 删除「器件 / 焊盘」「走线 / 过孔」两格，只保留板框尺寸与层数；④ 检查器空状态改为「点选板图上的器件」，AI 定位提示移入 AI 副驾欢迎文案与输入框占位（「直接说『定位 R2』让我帮你定位并高亮器件」）；⑤ 左侧导航在「连接」下方新增「设置」，`renderSettings()` 展示当前画板约束全文（默认 667 字符）并支持手动保存、恢复默认、重新载入；`core/ai.py` 新增 `easyeda_skill_constraint()`（自定义 `skills.easyeda_api.constraint` 优先于 `EASYEDA_SKILL_PROMPT`）与 `revise_easyeda_skill_constraint()`（AI 返回完整修改稿、不自动保存），`core/server.py` 新增 `GET /api/skills/easyeda/constraint`、`POST /api/skills/easyeda/constraint`、`POST /api/skills/easyeda/constraint/revise` 并在 `update_settings()` 持久化约束文本；设置页支持「AI 辅助修改」自然语言生成修改稿。实测：修改保存后 `is_custom=true` 且 AI 接口读到自定义内容，恢复默认保存后回到 667 字符内置默认；AI 辅助修改实际调用 `deepseek-flash` 成功返回修改稿并填入编辑框；铜区点击后画布哈希变化、再次点击恢复；层隐藏联动、控制台无报错；1600×1000 与 1366×768 布局无横向溢出。`APP_VERSION` 升至 `0.3.13`，`README.md`、`CHANGELOG.md` 同步更新。

**v0.3.14 连接页恢复左右两列、只保留分析视图、设置页改为只读内置技能与补充约束**：① 连接页外层改为 `.connect-grid.connect-grid-main` 两列，嘉立创 EDA 专业版统一卡片在左、AI 模型接口卡片在右，两块并排顶部对齐（1600×1000 左列 124–882px / 右列 898–1544px；1366×768 宽 662 / 564px，≤1100px 回退单列），JLC 卡片内部列改为单列纵向排列，最近变更队列整行放下方；② 板图工具栏只保留「分析视图」与「同步板图」，删除「嘉立创原图」切换、「截图」按钮、`#captureImg` / `#captureEmpty`、「嘉立创原图」预览与「重新截取」，后端删除 `POST /api/jlc/capture`、`GET /api/captures/<file>`、`JlcBridge.capture()`、`auto_capture` 设置与同步自动截图，`sync_board()` 不再返回 `capture_url`；③ 删除板图底部 `#inspectorBar` 与 `renderInspector()`（「点选板图上的器件 / 查看审查」提示不再显示），定位、审查统一交 AI 副驾，画布在 1600×1000 下高约 875px；④ 新增 `skills/lceda-pro-review/`，`core/ai.py` 的 `builtin_skill_sections()` 把画板约束内置规则（667 字符）、`EasyEDA API Skill` 提示词原文（20161 字符）、`lceda-pro-review` 提示词原文（4714 字符）三块内置只读文本（合计 25705 字符）与用户补充约束拼接后注入 AI；设置页用深色淡字只读文本框展示三块内置内容（带「内置 · 只读」锁标），下方「我的补充约束」可编辑并可保存 / 清空补充 / 重新载入，「AI 辅助修改」只返回补充约束修改稿不自动保存；`GET /api/skills/easyeda/constraint` 返回 `text / builtin_text / custom_text / is_custom / chars / builtin_chars / custom_chars / sections[]`，`POST` 允许空补充。实测 1600×1000 与 1366×768 连接页并排无横向溢出、无原图 / 截图残留、9 块铜区图例正常、设置页三块只读区 667 / 20161 / 4714 字符且不可编辑、保存补充后 `total=25737`、清空后 `total=25705`、AI 只返回 22 字符补充稿、控制台无报错。`APP_VERSION` 升至 `0.3.14`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

**v0.3.15 修复「同步板图」一直转圈并补齐走线 / 铺铜受控修改**：① 根因是 `core/jlc.py` 的 `_run` 使用 `subprocess.run(capture_output=True)` 等待管道 EOF，而嘉立创 CLI 虽然立即退出并输出 JSON，后台 Electron 子进程仍持有 stdout/stderr 写端，导致每次 CLI 调用（`session list` / `invoke` / 状态检测）都卡到超时；改为 `Popen` + 守护线程读取输出 + `proc.wait(timeout)`（超时结束进程树），实测 `session list` 约 0.97 秒、`invoke` 约 1.03 秒，真实工程「考核2」同步约 3.4 秒；同时 `static/app.js` 在同步成功后补调 `syncBoardLoadingUI()` 解除按钮 `loading / disabled`，避免同步完成后仍显示转圈。② AI 副驾此前提示“走线跟铺铜改动不在支持范围之内”，是因为提示词与工具只实现了器件级变更；本版新增 `list_board_primitives` 只读工具与 `propose_primitive_change` 受控变更工具，`core/server.py` 支持走线 / 铺铜的 add / update / delete：校验网络、铜层、板框坐标、线宽、铺铜轮廓（≥3 点且不自交、面积 ≥0.5 mm²）、名称唯一等；确认后通过 MCP 调用 `PCB_PrimitiveLine.create/modify/delete` 或 `PCB_PrimitivePour.create/modify/delete`，自动 `rebuildAllCopperRegions()` 重建覆铜并保存，再读回校验；修改走线只发送真正变化的字段避免 EDA 自动分段导致 id 丢失，若 id 变化会自动记录新 id；铺铜修改轮廓后支持撤销（撤销删除时按原参数重建并重建覆铜）；实测嘉立创 `PCB_PrimitivePour` 的 `lineWidth` 在创建与修改时都不会持久化（读回固定 0.2 mm），因此明确拒绝自定义铺铜边框线宽并在界面中如实说明；③ 变更卡片与预览：新增 6 种动作标签、目标显示为「对象 走线/铺铜 …」，「在板图定位」可飞至走线青色预览或铺铜前后轮廓对比；④ 云端 / 团队工程没有本地工程路径时不再因“无法备份”中止确认执行，改为跳过文件级备份并在结果中提示；⑤ 实测：隔离示例副本 26/26 项闭环测试通过（走线新增/线宽修改/端点移动/删除 + 撤销，铺铜新增/轮廓修改/删除 + 撤销、重建覆铜、填充数量校验），真实工程「考核2」同步 3.35 秒（41 器件 / 451 段走线 / 3 块铺铜）；模拟 AI 工具调用 UI 测试确认工具标签、变更卡片、定位预览正常，同步按钮 3.6 秒后解除转圈并提示成功，浏览器控制台无异常。`APP_VERSION` 升至 `0.3.15`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

**v0.3.16 修复「连接嘉立创」误报未打开 / 状态轮询误判断开**：① 根因有三个叠加：嘉立创 CLI 有时已经输出完整 JSON，但 Electron 壳进程迟迟不退出，`core/jlc.py` 的 `_run()` 仍等进程退出而触发 10 秒超时，导致 `session list` 返回“没有会话”；状态轮询（连接页每 15 秒一次）与点击「连接嘉立创」会并发调用 CLI；`jlc_status()` 在 CLI 临时失败时直接清空 `attached_session`，把“已连接”误判成“未连接”。② `core/jlc.py` 新增 `_is_complete_json_output()` 与 `_cli_lock`：`_run()` 同时监听进程退出与完整 JSON，读到完整 JSON 就立刻结束等待并只清理该 CLI 自己的进程树，所有 CLI 调用串行执行避免争用。③ `core/server.py` 的 `jlc_status()` 仅在 CLI 正常返回会话列表时才清理失联会话，CLI 临时超时不再清空已挂接会话。④ `static/app.js` 的 `connectJlc()` 状态查询失败自动重试一次，临时失败时保留上次已知会话列表，并优先挂接非 headless 的窗口会话；`syncBoard()` 自动挂接也改为优先窗口会话；失败提示区分实际 CLI 错误与真正没有会话。实测停止 MCP 并断开连接后重新走「连接嘉立创」流程可挂接「考核2」（MCP 约 1.25 秒、状态查询约 1 秒、挂接约 1.7 秒）；伪造“输出 JSON 后挂住 30 秒”的 CLI 进程时 `_run()` 0.58 秒返回；并清理了旧服务残留的 3030 端口 MCP 进程与 3 个测试用 headless 会话。`APP_VERSION` 升至 `0.3.16`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

**v0.3.17 修复连接后仍提示“板图快照已过期（缓存态）”导致 AI 无法提议改板**：① 根因：服务重启后从 `board_cache.json` 恢复的板图会被标成 `stale=true`；“考核2”是云端 / 团队工程没有本地 `project_path`，旧 `_auto_attach()` 只按工程路径匹配，不会自动挂接；手动点击「连接嘉立创」调用的 `attach_session()` 又只设置 `attached_session` 不刷新板图，于是状态变成“已连接但仍是缓存态”；运行实时 DRC 只更新 DRC 结果不会刷新几何快照，AI 反复调用 `propose_primitive_change` 都会被 `_write_block_reason()` 以“板图快照已过期（缓存态）”拒绝。② `core/server.py` 新增 `_session_title_key()` / `_snapshot_matches_session()`：本地工程比对路径，云端工程（无路径）退化为比对会话标题前缀（如 `考核2` 对 `考核2 | 嘉立创EDA(专业版)`）；`_auto_attach()` 匹配到会话后自动调用 `sync_board()`，启动即恢复“已连接 + 最新板图 + stale=false”。③ `attach_session()` 默认在挂接后自动同步一次最新板图（`sync` 参数默认 `true`，`syncBoard()` 自动挂接路径显式传 `sync:false` 避免重复同步），`/api/jlc/attach` 有同步时一并返回 `board` 数据；前端 `connectJlc()` 收到后立即 `applyBoardPayload()` 刷新画布、总览与芯片栏，并提示“已连接嘉立创，并已同步最新板图”，同步失败时明确提示手动重试。④ 实测 v0.3.17 重启后 1.5 秒健康检查通过，自动挂接「考核2」并完成同步：`connected=true`、`stale=false`、`synced_at=2026-12-26T14:09:10+08:00`、41 器件 / 456 走线 / 3 铺铜；手动断开后重新 `attach` 默认 6.49 秒返回 `ok=true`、`connected=true`、`has_board=true`、`sync_error=""`、`snapshot.stale=false`；`sync:false` 路径 5.33 秒返回 `connected=true`、`has_board=false`。`APP_VERSION` 升至 `0.3.17`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

**v0.3.18 修复云端 / 团队工程修改卡片误报“未检测到工程文件落盘变化”**：① 根因：云端 / 团队工程（如「考核2」）没有本地 `project_path`，执行修改时 `fp_before` 为空、`_wait_disk_change()` 返回 `False`，确认 / 撤销结果里仍写入 `disk_verified: false`；服务端 `out["warning"]` 虽然只在 `fp_before` 非空时才追加落盘警告，但前端 `changeCardHtml()` 只看 `disk_verified === false` 就显示“修改已写入编辑器并调用保存，但未检测到工程文件落盘变化，请确认工程已真正保存？”，导致所有云端工程已成功保存的修改卡片都误报。② `core/server.py` 在 `confirm_change()` / `undo_change()` 中仅当存在本地工程文件与落盘指纹时才做磁盘校验，其他情况把 `disk_verified` 记为 `null`（不适用）；`_load_changes()` 启动时自动把无本地工程路径的历史记录中 `disk_verified: false` 迁移为 `null` 并保存。③ `static/app.js` 的修改卡片 / 撤销卡片仅在 `c.board.project_path` 非空时显示落盘警告，历史云端工程卡片不再误报。④ 实测重启 v0.3.18 后 2 秒健康检查通过，`chg0003`–`chg0010` 的 `disk_verified` 全部迁移为 `None`；板图快照已包含刚确认的 VIN 补线（`a040be05030ef712`、`a1e538f14ff9ce21`、`c6b83b8c581f9915`、`ba0fccbe940662b6` 均在 455 条走线中，`snapshot.synced_at=14:16:42`），服务保持 `connected=true`、`stale=false`。`APP_VERSION` 升至 `0.3.18`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

**v0.3.19 AI 副驾按工程记忆上下文，单次提问工具调用上限提升到 10 轮**：① 工程级上下文（`core/server.py` / `core/config.py` / `static/app.js`）：新增 `data/ai_history.json`；`AppContext.project_key()` 按板图 `pcb_uuid` 生成上下文键（云端 / 团队工程同样有效；无 UUID 时退化为本地工程路径哈希或工程标题 + 板名哈希；演示板单独为 `demo`），`state_dict()` 返回 `project_key` / `project_title`，`/api/bootstrap` 附带当前工程的 `ai_history`；新增 `GET /api/ai/history?project_key=...` 与 `POST /api/ai/history`（按工程保存 / 读取，单工程保留最近 80 条、总大小约 700 KB 以内、最多保留 40 个活跃工程，写入前清理流式占位与超大字段）。前端 `S.ui.chatProjectKey` 绑定当前工程，`sendChat()` 发送后立即落盘用户消息、`finishAssistant()` 防抖落盘完整回答（含思考摘要、工具卡片与关联变更卡片）；刷新页面从 bootstrap 恢复当前工程对话；`applyBoardState()` / `afterSnapshotChange()` / `applyBoardPayload()` 检测到 `project_key` 变化时先保存旧工程、再加载新工程自己的对话，实现工程切换隔离；`refreshMessage()` 增加工程键守卫避免旧工程流式回答串入新工程。请求 AI 时历史窗口由 12 条扩到 30 条，后端 `_clean_messages_for_api()` 由 16 条 / 12000 字符扩到 32 条 / 16000 字符。② 放宽工具轮次（`core/ai.py`）：将 `max_rounds = 5` / `tool_rounds >= 4` 改为 `max_tool_rounds = 10`、`max_rounds = 12`，达到上限时提示改为「本次工具调用已达上限（10 轮）」。③ 实测：无头浏览器注入当前工程测试对话后刷新，用户消息、助手正文、思考块、工具标签与 `chg0003` 变更卡片全部恢复；切到演示板后只显示演示板对话，刷新仍为演示板对话；再同步「考核2」后自动恢复考核2对话且演示板内容未串入；真实发送一条 AI 消息后服务端 `ai_history` 落盘 2 条，刷新页面恢复用户与助手消息；切换全程无控制台报错；单测模拟连续工具调用确认执行 10 轮后在第 11 次请求输出 10 轮上限提示（不再 4 轮截断）；测试对话已清理，服务恢复 `connected=true`、`stale=false`（41 器件 / 458 走线 / 11 铺铜区）。`APP_VERSION` 升至 `0.3.19`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

**v0.3.20 AI 副驾支持读取与受控修改过孔（解决「未连接网络」过孔无法处理的问题）**：① 原因：旧版 `list_board_primitives` 只返回走线与铺铜、`propose_primitive_change` 只支持 `track` / `pour`，AI 无法读取过孔网络或删除残留过孔；② `core/server.py`：`list_board_primitives` 新增 `target=via`（过孔可按 `net` / `id` 过滤，返回 `id / net / x_mm / y_mm / diameter_mm / hole_mm`，`all` 也附带 vias）；`propose_primitive_change` 新增 `target=via` 的 `add_via / update_via / delete_via` 校验（网络必须在板图网络表、坐标在板框内、外径 0.2–5.0 mm、孔径 0.1–4.0 mm 且环宽 ≥0.05 mm、修改/删除需 id 与当前状态一致），确认/撤销通过 `PCB_PrimitiveVia.create / modify / delete` 写入并保存、读回校验，生成 diff 与对象标题；③ `core/ai.py`：工具 schema / 提示词 / 板图上下文同步更新，明确 `obj1_type=Via` 的 DRC「未连接网络」应先用 `list_board_primitives(target="via", id=obj1)` 查过孔网络、坐标，再判断是删除残留过孔还是补走线，不再虚构“读不到过孔网络”；④ `static/app.js`：新增 `add_via / update_via / delete_via` 动作标签、工具标签「过孔」、板图定位与过孔前后圆环 / 钻孔预览；⑤ 实测：隔离示例工程副本上 24/24 项闭环通过（读取过孔、新增 + 撤销、修改坐标 / 外径 / 孔径 + 撤销、删除 + 撤销、清理）；真实板图「考核2」的两个过孔 `b7bfe8627656c58e` @ (24.26, 53.98) mm 与 `0e3786c66502f48c` @ (19.69, 53.98) mm 均为 `VIN` 网络、外径 0.61 mm / 孔径 0.305 mm，二者仅在顶层接了 VIN 支路、底层无走线/无铺铜，属于单端悬空过孔，因此嘉立创 DRC 报「未连接网络」。`APP_VERSION` 升至 `0.3.20`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

**后续可以接着做**：

1. 更多受控写入动作（如批量改位号、替换封装/器件、增删器件 / 焊盘、层叠设置）与更细的权限白名单；
2. 更丰富的规则预检（线宽/间距/丝印/孔径/拼板）与自定义规则；
3. 库存工作区与板图 BOM 直接联动（例如把当前板图的 BOM 一键导入核对清单、按位号查看库存状态）；
4. 在线嘉立创云端工程支持；
5. 跨工程的变更审批历史与更细的工程记忆摘要（当前已完成按工程保存对话上下文，v0.3.19）；
6. 报告导出 PDF、批量审查、命令行模式。

---

*PCB Copilot 是本地效率工具，与嘉立创、各 AI 服务商无官方关联。AI 生成的任何结论仅供参考，投产前请由工程师人工复核。*
