# 更新记录 / 连续开发记录

> 项目：PCB Copilot · AI PCB 本地工作台
> 仓库：https://github.com/B612-shelter/PCB_Copilot
> 本文件按版本持续记录迭代内容，配合 GitHub 提交历史作为连续开发记录。

## 2026-12-27 · v0.3.29 — 板图三栏可拖拽调整宽度（左栏 / 板图区 / AI 副驾）

- **需求背景**：用户希望「板图」工作区分为左栏、中间板图区、右栏 AI 副驾三块后，左右两边都能拖动分隔位置改变大小，中间板图区自适应；保留「与嘉立创 EDA 并行、辅助加速而非替代」的产品定位。
- **结构与样式（`static/index.html`、`static/app.css`）**
  - `#view-board` 左栏 `#boardSide` 与中间 `.board-stage` 之间新增 `#boardSplitLeft`，中间 `.board-stage` 与右栏 `#aiPanel` 之间新增 `#boardSplitRight`；两条均为 7px 宽、贯穿全高的分隔条，带 `role="separator"`、`aria-orientation="vertical"`、`aria-valuemin/max/now`、`tabindex="0"`、居中抓手小条及中文 title「拖动调整左侧面板宽度 / AI 副驾宽度 · 双击恢复默认」。
  - `.view-board.active` 网格列改为 CSS 变量 `var(--board-side-w) 7px minmax(0, 1fr) 7px var(--board-ai-w)`，默认 252px / 372px；≤1380px 为 232 / 344px，≤1200px 为 208 / 318px，≤1020px 为 `var(--board-side-w) 7px minmax(0, 1fr)` 并隐藏右分隔条与 `.ai-panel`。左栏去除右边框、AI 副驾去除左边框，由分隔条视觉承载；`.board-side` 与 `.ai-panel` 加 `min-width: 0`。
  - 分隔条默认淡灰竖线 + 半透明抓手；hover / focus-visible / dragging 时竖线变橙色发光、抓手拉长变橙并加外圈；`body.board-split-dragging` 全局 `col-resize` 光标并禁止选中文字。
- **拖拽交互与持久化（`static/app.js`）**
  - 新增 `boardSplit` 状态、`boardSplitDefaults()`、`computeBoardSplitLayout()`、`applyBoardSplit()`、`startBoardSplitDrag / onBoardSplitMove / endBoardSplitDrag`、`nudgeBoardSplit()`、`resetBoardSplit()`、`initBoardSplitters()`；在 `bindGlobalEvents()` 初始化，`setView('board')` 与 `requestAnimationFrame` 中应用，窗口 `resize` 时在板图页自动重新夹紧。
  - Pointer Events 拖拽：`pointerdown` 记录起始宽度、`setPointerCapture`，`pointermove` 按位移更新左栏（向右增大）或 AI 副驾（向左增大）并实时写入 CSS 变量，`pointerup / pointercancel` 收尾；拖拽期间不修改另一侧宽度。支持触屏 / 触控笔（`touch-action: none`）。
  - 宽度约束：左栏最小 176px，AI 副驾最小 276px，中间板图区最小 `max(320, min(520, 可用宽度 × 30%))`；≤1020px 窄屏左栏最小 160px、中间最小 `max(250, min(可用宽度 × 50%, 420px))`；任何情况下不产生横向溢出。`aria-valuemin/max/now` 随布局同步更新。
  - 持久化：自定义宽度保存在 `localStorage['pcb_copilot_board_split']`（`{left, right}`，仅保存自定义的一侧）；刷新 / 重开 / 切换工作区后恢复；两侧均恢复默认时移除该键。双击分隔条只还原对应一侧并 toast 提示；聚焦分隔条后 `← / →` 每次微调 16px。
- **版本**：`core/config.py` 的 `APP_VERSION` 升至 `0.3.29`。
- **实测（无头 Chrome 151 + CDP 真实鼠标 / 键盘事件，1600×900 / 1366×768 / 1180×800 / 1000×800）**
  - 1600×900 初始：`#boardSide 252px · splitL 7px · board-stage 886px · splitR 7px · aiPanel 372px`，网格连续无重叠、分隔条贯穿全高（842px）、`overflowX=0`、`viewOverflowX=0`。
  - 拖左分隔条 +80px：左栏 252 → 332，板图区 886 → 806，AI 保持 372；拖动中 `body.board-split-dragging`、`#boardSplitLeft.dragging`、全局 `cursor=col-resize` 均生效，截图可见橙色分隔线与高亮抓手。再拖右分隔条向左 70px：AI 372 → 442，板图区 806 → 736，左栏保持 332；`localStorage` 记录 `{"left":332,"right":442}`。
  - 刷新页面后恢复 332 / 442；双击左分隔条恢复 252 并保留 right 442（toast「已恢复左侧面板默认宽度」）；双击右分隔条恢复 372 并移除 `localStorage` 键（toast「已恢复 AI 副驾默认宽度」）。
  - 边界夹紧：左栏最大 681 / 最小 176，AI 副驾最大 801 / 最小 276，对应板图区最小 457px（30% 屏宽），全程无横向溢出；键盘 `← / →` 每次 16px 生效；切到总览再切回板图布局保持。
  - 响应式：1366×768 默认 232 / 344 / 板图区 700px，拖动左栏 +40 生效；1180×800 自定义左栏 272 保留、右栏自动取 318、板图区 500px；1000×800 隐藏 AI 与右分隔条，仅左栏 200 + 分隔条 7 + 板图区 717，窄屏拖动 +40 生效；回到 1600 恢复 252 / 372。全过程控制台 `errors=[]`。
  - 测试完成后关闭无头 Chrome，服务重启为 v0.3.29（`/api/health` 返回 `version: 0.3.29`）；`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-27 · v0.3.28 — 工程内多版图切换与工程级 AI 上下文

- **需求背景**：用户希望工作台“不仅感知当前一块版图，而是感知整个工程”：以 `2027Z智能车（鲤鱼跃龙门）` 为例，工程内有多块 PCB，打开工程后「板图」工作区应列出全部版图并支持来回切换；AI 对话上下文也应按工程保留，而不是切一次板图就换一份上下文。
- **后端：工程级上下文与文档清单缓存（`core/server.py`、`core/ai.py`）**
  - `project_key()` 改为优先按 `project_uuid` 生成 `project:<uuid>`（本地工程路径回退 `path:<sha1>`，再回退 `pcb:<uuid>`）；同一工程的多块 PCB 共用同一份 AI 对话上下文。旧版按 `pcb:<uuid>` 保存的历史在新键为空时自动迁移当前板旧记录。
  - `project_docs()` 为嘉立创工程文档清单增加缓存：按 `session_id + project_uuid + title` 作键，TTL 120 秒；`force=True`（`GET /api/project/docs?fresh=1`）时重读 `list_docs` 并刷新缓存；切换板图时复用原始列表，仅按当前快照重算 `current_pcb_uuid`。实测首次读取 1339 ms，缓存后 1–16 ms。
  - 新增 `project_docs_for_ai()` 轻量版（优先缓存，绝不因嘉立创 CLI 慢而阻塞提问）；`select_pcb()` 校验目标 UUID 属于当前工程（不存在返回 `PCB_NOT_FOUND` 中文提示），实时模式调用 `sync_board(pcb_uuid=target)` 让嘉立创打开目标 PCB，离线模式调用 `load_local(..., pcb_uuid=target)`，返回 `{ok, board, docs}`；`_handle_chat` 把工程文档清单传入 `run_agent_chat`。
  - `core/ai.py` 新增 `build_project_context(snapshot, project_docs)` 并注入系统提示词：列出工程名、全部 PCB 版图（版图名 + 文档名，标记「当前正在分析的板图」）、原理图 / 图页数量；明确其余版图只列名称不展开数据，AI 不得臆测未展开内容或声称已切换。
- **前端：工程版图卡片与切换交互（`static/app.js`、`static/app.css`）**
  - `S.docs` 保存当前工程文档清单；启动、连接嘉立创、同步板图、离线打开、新建工程、断开连接时自动刷新；`syncDocsWithSnapshot()` 在工程切换时丢弃旧清单、同一工程内同步当前板图标记；`applyDocsFromResponse()` 直接采用 `/api/board/select`、`/api/local/open`、`/api/project/new` 返回的文档列表。
  - 板图工作区顶部新增「工程版图」卡片：展示工程名、`本工程共 N 块版图 · X 个原理图 / Y 个图页`、来源徽标（嘉立创实时 / 离线工程 / 缓存快照）与刷新按钮；下方版图卡片显示版图名 + `PCB 文档 PCBx`，当前块橙色高亮并标「当前」，其余带箭头可点击；切换中目标卡片显示 spinner「切换中」并禁用全部卡片，同时显示「正在切换到「xxx」…」遮罩。
  - 左侧「当前板图」标题追加 `· 工程 N 块`，项目信息行显示 `当前序号 / 总数`；缓存快照 / 未连接嘉立创时点击其他版图提示先连接；AI 流式回复、正在同步或打开工程期间阻止切换并提示原因；切换成功后自动更新顶栏、统计卡、网络列表、选中状态并刷新嘉立创实时选中。
  - 样式新增 `.project-docs-card` / `.project-docs-head` / `.project-pcb-grid` / `.pcb-card` / `.docs-refresh-btn` / `.info-doc-pos` 等及 1200px 以下响应式规则。
- **实测**
  - 实时接口（当前工程 `2027Z智能车（鲤鱼跃龙门）`）：`GET /api/project/docs` 返回 4 块 PCB（`FOC电机驱动板 / PCB2`、`TC387主板 / PCB4`、`电源板 / PCB3`、`电磁感应 / PCB5`）、4 个原理图 / 5 个图页；`project_key` 为 `project:97c3f57f66f148d1a3b0fbc4729829ce`；AI 工程上下文包含 4 块版图列表、当前标记与原理图统计。
  - 无头 Chrome 151 端到端（1600×900 与 1366×768）：工程版图卡片正确展示 4 块版图；点击「TC387主板」后遮罩显示切换提示、4 张卡片全部禁用、目标卡片显示「切换中」，成功后顶栏 / 左栏 / 序号变为 `TC387主板 / 2 / 4`；再点击「FOC电机驱动板」恢复 `1 / 4`；切换前后 `project_key` 保持不变；刷新按钮生效；1366×768 下 4 张版图卡片同排显示、无横向溢出，页面控制台 `errors=[]`。
  - 说明：实测当前工程除 FOC 板外其余 3 块 PCB 均为空白/极简板（同步结果 0 器件 / 0 网络、25.4 × 25.4 mm，无警告），这是项目当前内容；枚举、切换与恢复链路均已走通。测试完成后已切回原 `FOC电机驱动板 / PCB2`，服务重启为 v0.3.28。`APP_VERSION` 升至 `0.3.28`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-27 · v0.3.27 — AI 副驾新增本地离线语音输入（SenseVoice + sherpa-onnx）

- **需求背景**：用户反馈在 AI 副驾打字太费事，希望增加语音输入。要求与本机工作台一致：不额外购买 / 配置语音 API，录音不上传云端，识别后填入 AI 副驾输入框供核对发送。
- **后端：本地离线语音识别（`core/speech.py` 新增，`core/server.py`）**
  - 新增 `core/speech.py`：使用 `sherpa-onnx` 的 `OfflineRecognizer.from_sense_voice` 加载 `models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17`（SenseVoice Small int8，支持中文 / 英文及中英混说 / 日 / 韩 / 粤语，自动标点与 ITN）。模型懒加载 + 独立解码锁，首次识别约 1 秒，之后 5 秒语音约 0.15–0.3 秒；全程本地 CPU 推理，音频只在内存处理、不落盘、不上传外网。
  - WAV 解码：支持 PCM 8 / 16 / 24 / 32 bit、单 / 多声道、任意采样率（自动线性重采样到 16 kHz 单声道）；限制 0.2–60 秒；清理 SenseVoice 输出的语言标签并合并中文间多余空格；返回 `text / empty / lang / emotion / event / duration_sec / elapsed_ms / decode_ms / engine`。
  - `core/server.py`：新增 `GET /api/ai/voice/status`（返回引擎 / 模型 / numpy 是否就绪、说明与 `python scripts/setup_voice_model.py` 安装命令）与 `POST /api/ai/transcribe`（支持原始 WAV 二进制 `Content-Type: audio/wav` 与 JSON `audio_base64` 两种调用；上限 16 MB；无效 WAV、过短、过长、缺少引擎 / 模型均返回带中文提示的结构化错误码 `INVALID_AUDIO` / `AUDIO_TOO_SHORT` / `AUDIO_TOO_LONG` / `VOICE_ENGINE_MISSING` / `VOICE_MODEL_MISSING`）。
  - 新增 `scripts/setup_voice_model.py`：从 ModelScope 镜像下载 SenseVoice int8 模型压缩包（约 153 MB，解压约 229 MB）并只解压所需文件到 `models/`，失败时回退 GitHub Release；`models/` 加入 `.gitignore`（不随仓库提交）；`requirements.txt` 增加 `numpy>=1.24`、`sherpa-onnx>=2.0.4`。
- **前端：麦克风按钮与录音转写交互（`static/index.html` / `app.css` / `app.js`）**
  - AI 副驾输入框左侧新增麦克风按钮 `#btnMic`（新增 `i-mic` 图标）；点击开始录音：按钮红色渐变脉冲、输入框占位改为「正在聆听… 说完再点一下麦克风结束」、底部说明区 `#composerTip` 显示「● 正在聆听 00:01 · 再点麦克风结束（最长 60 秒）」并每 250ms 刷新计时，60 秒自动停止。
  - 再点一次（或按 Enter / 点发送按钮）结束录音并进入「正在识别语音…」：按钮橙色脉冲、输入框禁用发送、底部显示识别状态；识别成功后结果填入输入框（已有文字时智能追加，中英文之间按需加空格），发送按钮启用，底部短暂显示绿色「已识别并填入输入框：…」，焦点与光标移到末尾；不自动发送。
  - 采集链路：`getUserMedia`（单声道、回声消除、降噪、自动增益）→ `AudioContext` + `AudioWorklet`（Blob 内联 PCM 采集处理器，降级 `ScriptProcessor`）→ `OfflineAudioContext` 重采样到 16 kHz（降级线性插值）→ 前端编码 16-bit PCM WAV → `POST /api/ai/transcribe`。
  - 状态与容错：`S.ui.voice` 管理 idle / starting / recording / transcribing 与提示；静音（peak / RMS 阈值）和过短录音本地拦截并提示；麦克风权限被拒绝（`NotAllowedError`）、未检测到设备（`NotFoundError`）、被其他程序占用（`NotReadableError`）、不支持录音等均有中文 toast + 底部提示；离开板图工作区自动取消录音并释放麦克风；`beforeunload` 释放资源；页面启动时 `refreshVoiceStatus()` 检查 `/api/ai/voice/status`，不可用时点击按钮提示安装步骤。
  - 样式：新增 `.mic-btn`、`.mic-btn.recording`、`.mic-btn.transcribing`、`.voice-dot`、`#composerTip` 状态颜色与 `micPulse / micBusy / voiceBlink` 动画；输入框盒子 `padding` 调整为 7px，1600×900 与 1366×768 下麦克风、输入框、发送按钮同一行对齐。
- **实测**：
  - 模块 / API：`voice_status()` 返回 ready；示例中文语音（`开饭时间早上9点至下午5点。`，5.62 秒）首次原始 WAV 请求 1311 ms（含模型加载 1106 ms），第二次 JSON Base64 请求 171 ms，识别结果一致；无效 WAV 返回 `INVALID_AUDIO` 中文错误。
  - 浏览器端到端（Chrome 151 无头 + `--use-fake-device-for-media-stream` + 中文示例 WAV 作为假麦克风输入）：1600×900 页面启动后麦克风按钮标题显示「本地离线转写，不上传音频」；点击后进入 recording（`mic-btn recording`，占位与提示更新，计时 00:01 → 00:06）；再点进入 transcribing（按钮禁用、提示「正在识别语音…」）；约 0.3 秒后返回 idle，输入框填入「开饭时间早上9点至下午5点。」，发送按钮由禁用变可用，底部绿色提示「已识别并填入输入框：开饭时间早上9点至下午5点。」；已有「检查一下」时第二次语音追加为「检查一下开饭时间早上9点至下午5点。」。
  - 布局：1600×900 下 AI 面板宽 372px、输入框 349×49px，麦克风 / 发送按钮均 33×33px 与输入框左 / 右对齐；1366×768 下 AI 面板宽 344px、输入框 321×49px，无横向溢出；两次端到端循环控制台 `errors=[]`。服务重启后 `/api/health` 版本 `0.3.27`。
  - 已清理：测试未写入用户工程与对话历史，测试用假麦克风 WAV / 截图仅保存在 `%TEMP%\pcb_voice_test`（非交付）；真实模型保留在 `models/` 供直接使用；测试完成后关闭无头 Chrome 与测试标签页。

## 2026-12-27 · v0.3.26 — 删除板图 PCB / 原理图预览，新增嘉立创选中实时联动与 AI 上下文注入

- **需求背景**：用户明确工作台定位为与嘉立创 EDA 并行、帮助加速使用嘉立创的辅助工具而非替代品：① 删除板图工作区里的 PCB 画布预览与原理图预览（用户称“快照功能”），但保留「同步板图」并确保 AI 仍能读取整块板图（器件、焊盘、网络、走线、过孔、铺铜、DRC）；② 在嘉立创 EDA 中点击 / 框选 / 高亮器件、焊盘、走线、过孔或铺铜后，工作台与右侧 AI 副驾实时识别“当前选中的对象”，可直接围绕它提问。
- **后端：只读读取嘉立创当前选中**
  - 新增 `core/jlc_live_selection.js`：调用 `eda.dmt_SelectControl.getCurrentDocumentInfo()` 判断当前活动文档类型（仅 `EDMT_EditorDocumentType.PCB = 3` 时读取），不调用 `openDocument` 切换用户标签页；在 PCB 下通过 `eda.pcb_SelectControl.getAllSelectedPrimitives()` 读取选中图元并截取 `primitiveType / primitiveId / designator / padNumber / net / layer / x / y / x1..y2 / lineWidth / diameter / holeDiameter` 等标量字段。
  - `core/jlc.py`：`_run / _call / invoke` 新增 `busy_timeout` 非排队锁获取（CLI 忙时抛 `JlcError(..., "BUSY")`，高频选中轮询不阻塞同步与 AI 改板）；新增 `get_selection(session_id, busy_timeout=0.05)`、`select_primitive(session_id, primitive_id)`；新增 `normalize_live_selection(raw, snapshot)` 把图元按 id 映射到快照（Component → components[id]；Pad / ComponentPad → 器件焊盘或独立焊盘，支持最长器件 id 前缀回溯；Line → tracks；Via → vias；Pour / Fill / Poured / Region → pours / fills），输出 `kind / kind_label / primitive_id / label / summary / designator / net / layer_label / x_mm / y_mm / length_mm / width_mm / x1..y2 / diameter_mm / hole_mm / pour_id / fill_count / area_mm2` 等，以及 `available / reason / pcb_uuid / pcb_name / items / count / summary / nets / designators / selected_component / seq / ts`。
  - `core/server.py`：`AppContext` 新增 `live_selection` 状态与后台单飞刷新 `refresh_live_selection / trigger_live_selection_refresh`（默认非排队 `busy_timeout=0.03`，节流 0.55s，CLI 忙静默跳过，仅 fingerprint 变化时 `seq += 1`、更新 `selected_component` 与 `live_selection`）；同步前校验活动 `pcb_uuid` 与快照 `pcb_uuid`，不一致返回 `reason=pcb_mismatch` 防止 AI 误映射；新增 `GET /api/jlc/selection` 与 `POST /api/jlc/action` 的 `select_primitive`；`_handle_chat` 发送前阻塞刷新当前选中（上限 1.2s）并把 `live_selection` 传给 AI。
  - `core/ai.py`：新增 `build_selection_context(selection)` 注入系统提示词（活动文档非 PCB / PCB 不一致 / 空选择 / 选中项逐条详情，最多 12 项），要求 AI 必须先说明识别到的对象，不得臆测；修改仍必须走 `propose_*` 生成待确认变更卡片。
- **前端：移除预览画布，改为选中联动面板**
  - `static/index.html`、`static/app.css`、`static/app.js`：删除板图页的原理图 / PCB 分段切换、原理图预览、PCB Canvas、缩放按钮、图层开关、铺铜图例、文档下拉与 `BoardViewer` / `SchematicViewer` 及文档刷新逻辑；中间区域改为 `.observe-stage`，包含「嘉立创 EDA 当前选中」与「AI 已读取的板图数据」两张卡片（器件 / 焊盘、网络、走线总长、过孔、铺铜边框与铜区数、DRC 违规数、同步时间与说明）。
  - 选中卡片实时展示嘉立创当前选中对象（类型徽标、标题 / 值 / 封装 / 层 / 网络 / 坐标 / 旋转 / 长度 / 线宽 / 过孔尺寸 / 铜皮数与面积），器件焊盘网络胶囊可点击在嘉立创高亮；提供「问 AI 这是什么」「让 AI 检查选中对象」快捷提问；设备状态覆盖未连接、本地离线只读、演示板、读取失败、活动标签页非 PCB、PCB 与快照不一致、空选择。
  - 轮询：`pollJlcSelection` 每约 1.8s 在板图页可见且非生成 / 同步 / 项目打开 / 连接中时调用 `/api/jlc/selection`，按 `seq / available / reason / selected_component / 图元列表` 签名变化才重绘；页面聚焦 / 切回板图 / 同步完成时立即刷新。`renderAiChrome` 的 `aiSub` 与 `ctxChip` 显示「已选 C1 / 铺铜 GND / 选中 N 项」等上下文。
  - 其他清理：删除 `sideLayerRows`、`renderPourLegend`、`updateCanvasChrome` 等预览周边函数；变更卡片按钮改为「在嘉立创定位」，图元变更调用 `select_primitive`，器件变更调用 `select_component`；DRC 无位号项改为提示坐标在嘉立创查看；新建工程 / 离线打开 / 同步板图 / 断开连接的逻辑去掉文档预览依赖。
- **实测**：
  - 使用隔离 headless 嘉立创示例会话（`eprj3-example.eprj3`，12 器件 / 2 网络 / 2 走线 / 2 铺铜）：选中 C1 时页面显示器件卡（180pF、C0402、顶层、7.34/17.07 mm、270°、1→GND、2→VCC），`aiSub` 为「已选 C1」；通过 API 切换 C2 后约 3 秒页面自动更新为 C2；选中走线 `62c924ee718e4734` 显示 GND / 顶层 / 5.343 mm / 0.254 mm；选中铺铜 `ac977897d05771d3` 显示 GND / 顶层 / 2 块铜皮 / 681.02 mm²。
  - 点击「问 AI 这是什么」真实调用 DeepSeek：AI 首先识别「你选中的是电容 C1（图元 id af904f310668056e，不是焊盘/走线/过孔/铺铜）」并围绕 C1 的 180pF / C0402 / GND 与 VCC 连接作答，确认选中上下文注入生效。
  - 点击「同步板图」成功（toast 已同步 Board1：12 个器件 / 2 个网络），加载遮罩正常退出，随后选中卡片恢复实时联动；断开连接后卡片回到「未联动 / 等待连接嘉立创」，`aiSub` 清空已选；离线只读模式（`/api/local/open` 示例工程）显示「离线只读模式 / 本地工程 · EPRJ3 离线只读」；1600×900 与 1366×768 截图布局正常，页面控制台 `errors=[]`。
  - 测试完成后已恢复用户真实工程的 `data/board_cache.json` 并重启服务。`APP_VERSION` 升至 `0.3.26`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.25 — 新增「新建工程」（本地目录 + 嘉立创同名空白工程），实时原理图改用工程导出精确解析

- **需求背景**：用户希望在「当前板图」上方新增「新建工程」入口，点击后工作台同时创建本地工程目录与嘉立创 EDA 同名新工程（空白工程也可）；同时指出左侧只读实时原理图准确度太低（只是引脚拼出的占位框、文字重叠、图形缺失），需要显著提高准确度。
- **新建工程（后端）**：
  - 新增 `core/jlc_new_project.js`：在嘉立创编辑器内先尝试保存当前文档，调用 `dmt_Project.createProject(name, …, description)` → `openProject(uuid)` → `waitForReady(uuid, 30000)`；新建后每 500ms 轮询 `dmt_Board.getAllBoardsInfo()` 最多 18 次，等待嘉立创自动生成默认 `Board1 / Schematic1 / PCB1`，仅在仍为空时才显式 `dmt_Board.createBoard()`，避免多出 `Board2`；打开首个原理图图页并导出空白工程 `.epro2` 备份（按 3 字节整数倍分块做 base64，修复工程导出 ZIP 在块边界损坏的问题）。
  - `core/jlc.py` 新增 `create_project(session_id, name, description="")`；`core/config.py` 新增 `NEW_PROJECTS_DIR`（Windows E 盘存在时默认 `E:\豆包生成文件\PCB_Projects`，可用环境变量 `PCB_COPILOT_PROJECTS_DIR` 覆盖）。
  - `core/server.py` 新增 `POST /api/project/new`（body：`name`、`parent_dir`、`description`）与 `AppContext.create_new_project()`：校验工程名（非空、≤50 字符、禁止 `\ / : * ? " < > |`、禁止点或空格结尾、禁止 Windows 保留名）；默认目录或用户指定父目录下建立同名本地工程目录，目录已存在且非空返回 `LOCAL_DIR_EXISTS`；优先复用当前已挂接会话，否则选窗口会话，再否则新开可见嘉立创会话；成功后写入 `project.json` 工程清单（`schema: pcb-copilot.project-manifest/v1`，记录嘉立创工程 / 板 / PCB / 原理图 / 图页 UUID 与备份文件名）、保存空白 `.epro2` 备份、把本地父目录加入设置中的本地工程目录并刷新文档清单、同步空白板图；`GET /api/jlc/status` 增加 `new_project_dir`。
  - `core/jlc_snapshot.js` / `core/board.py`：空 PCB 不再抛错，返回 `empty: true` 与 25.4 × 25.4 mm 回退边界，保证新建空白工程后仍能正常同步与显示。
- **新建工程（前端）**：`static/app.js` 在左侧栏「当前板图」上方新增橙色渐变「新建工程 · 本地目录 + 嘉立创 EDA 同步创建」入口；新增 `openNewProjectModal / renderNewProjectModal / submitNewProject` 弹窗（工程名称、本地保存位置、实时路径预览、会同时创建的两项内容提示、Ctrl+S 保存提醒、创建中状态、错误提示、Enter 提交、遮罩/取消关闭），调用 `POST /api/project/new`，成功后更新工程文档、切到新工程空白板图与原理图并弹出成功提示；`static/app.css` 新增 `.newproj-*` 样式。
- **实时原理图精确解析**：
  - 新增 `core/jlc_live_schematic.js`：在编辑器打开目标图页，通过 `sys_FileManager.getDocumentSource()` 读取图页 DOCHEAD 源码，再通过 `sys_FileManager.getProjectFile()` 导出完整 `.epro2`（含 `.epru` 中的 SYMBOL / DEVICE / FOOTPRINT 库）并 base64 回传；`core/jlc.py` 新增 `capture_live_schematic(session_id, page_uuid)`。
  - 重写 `core/schematic.py` 的 `_V3Symbol` 与 `_parse_v3_schematic_page`，新增 `parse_live_v3_schematic(page_source, export_bytes, sheet, meta)`：按 `partId` 解析真实符号图形（RECT / POLY / CIRCLE / ARC / PIN）与 90° 旋转引脚，从引脚子属性读取 Pin Name / Pin Number；通过 DEVICE → Symbol / Footprint 映射真实符号与封装名，补全 value 为空的可见属性（Value / Tolerance / Manufacturer Part / Supplier Footprint 等来自 device 属性）；解析全局电源网络标签 `Global Net Name`；按导出 SYMBOL 渲染真实 A4 图框与标题栏（含 Company / Version / Page Size / Project Name / Page Name / Page No. / Page Count 等静态与动态文字）；页面 `TEXT.value` 的多行注释按真实坐标与 `\n` 分行绘制；隐藏（`valueVisible: false`）的 NET 标签不再绘制，避免重叠；无导出时降级为 `v3-source`，完全失败时回退旧版 `capture_schematic + normalize_live_schematic`。
  - `core/server.py` 的 `AppContext.schematic_page` 优先使用上述精确解析；`static/app.js` 的 `SchematicViewer.draw` 文字渲染升级：按 `ref > net > text > pin > value > attr > frame` 优先级绘制、按缩放比例隐藏次要文字（图框 <0.34、属性 <0.43、引脚 <0.4、数值 <0.3、位号/网络 <0.18）、支持 LEFT / RIGHT / CENTER 与 TOP / MIDDLE / BOTTOM 对齐、按 `\n` 多行绘制、屏幕包围盒碰撞跳过（位号 / 网络 / 说明文字不跳过）、字号 `max(5.4, min(24, size*s*1.05))`；真实图框已渲染时不再画旧虚线框。
- **实测**：
  - 新建工程端到端（隔离 headless 会话，避免切换用户当前窗口工程）：`POST /api/project/new` 耗时 22.99s 成功，嘉立创返回 `Board1 / PCB1 / Schematic1 / P1`（工程 UUID `fd5e2e2ce59a424b90e2fe6acda0363d`）；本地生成 `project.json` 与 10,906 字节 `.epro2`（ZIP 校验通过，含 77,874 字符 `.epru`）；空白板同步为 0 器件 / 25.4 × 25.4 mm / `empty=true`，空白原理图解析成功且真实图框已渲染；重复创建同名目录返回 `LOCAL_DIR_EXISTS`；前端非法名称（`bad/name`）即时提示且不发起请求。
  - 实时原理图（用户当前工程 `MP4560-DCDC模块_copy`，Schematic1 · P1）：`engine=v3-export`，52 元件 / 68 导线 / 90 引脚 / 195 文本 / 真实 A4 图框 1170 × 825 mil；1600×1000 全宽与 195% 放大截图核对：U1 MP4560DN-LF-Z 真实符号与引脚名（SW / EN / COMP / FB / GND / FREQ / VIN / BST / PGND）、R / C / L / D 的阻容感值与 ±1% / R0805 / C0805 等属性、GND / VIN / +3.3V 电源标签、多行注释「输入5~55V；小于等于5V输入时推荐焊接D1；输出3.3V；最大输出电流2A」、图框与标题栏（Schematic1 / P1 / MP4560-DCDC模块_copy / 嘉立创EDA）均正确绘制；1600 分屏、1366×768 分屏、新建工程弹窗与非法名称提示截图核对通过，控制台 `errors=[]`。
  - 已知说明：新建工程会真实切换嘉立创当前工程并尝试保存当前文档，弹窗已提示先在嘉立创按 Ctrl+S 保存未保存修改；隔离测试在嘉立创账号云端留下测试工程 `PCB_Copilot_新建测试_20261226`（`fd5e2e2ce59a424b90e2fe6acda0363d`）与此前的 `PCB_Copilot_新工程接口测试`（`baffe48482eb4107b96c04e9fcff8eec`），`dmt_Project.deleteProject` 在接口中返回 false，未能自动清理，可在嘉立创工程列表手动删除。`APP_VERSION` 升至 `0.3.25`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.24 — 分析视图更名 PCB，新增左侧原理图只读对照与多原理图 / 多 PCB 切换

- **需求背景**：用户希望工作台与嘉立创 EDA 并行、帮助加速使用嘉立创而不是替代它。板图工作区的「分析视图」更名为「PCB」，并在左侧新增「原理图」只读对照界面；同一工程可能存在多个原理图、多个图页和多个 PCB，需要都能切换查看。
- **原理图解析（新增 `core/schematic.py`）**：
  - `list_local_documents(project_path)`：`.eprj3` 读取工程描述 JSON 的 `profile.pcbs / schematics / sheets` 并定位 `sch/<原理图>/<图页>.esch2`；`.eprj2` 只读打开 SQLite `projects.boards`、`schematics`、`documents`，兼容旧版 V2 数组日志与 V3 日志。
  - `load_local_sheet(project_path, sheet_uuid)`：V3 `.esch2` 解析 `SCH_PAGE / COMPONENT / ATTRIBUTE / LINE / WIRE / SYMBOL / RECT / POLY / ARC / PIN`；旧版 V2 解析页面 `COMPONENT / WIRE / ATTR / TEXT / POLY` 并读取 `components` 表中 `docType=2` 的 SYMBOL 图形；统一输出只读 2D 页面数据（bounds、wires、shapes、pins、texts、components、stats）。V2 页面说明文字按左对齐绘制，避免说明文字覆盖电路。
  - `normalize_live_schematic(raw, sheet)`：把嘉立创实时捕获数据归一化为同一结构；`empty_schematic()` 提供无数据占位与中文提示。
- **离线多 PCB（`core/local_project.py`）**：`_load_eprj3` / `_load_eprj2` / `load_local_project` 新增可选 `pcb_uuid`，按所选 PCB 重新解析，保留当前工程其它 PCB 文档。
- **嘉立创实时文档与原理图（`core/jlc.py`、`core/jlc_docs.js`、`core/jlc_schematic.js`、`core/jlc_snapshot.js`）**：
  - 新增 `list_docs(session_id)`：通过 `dmt_Pcb.getAllPcbsInfo()`、`dmt_Schematic.getAllSchematicsInfo()`、`dmt_Schematic.getAllSchematicPagesInfo()` 读取实时工程的全部 PCB、原理图与图页（均为只读，对 BETA 接口做安全包装）。
  - 新增 `capture_schematic(session_id, page_uuid)`：打开指定图页后读取 `sch_PrimitiveComponent / Wire / Text / Rectangle / Circle / Polygon / Arc` 及引脚；兼容嘉立创 `Wire.getState_Line()` 返回扁平坐标数组 `[x1,y1,x2,y2,...]`，并识别无位号电源 / 网络标签（VIN、GND、+3.3V 等）为符号 + 文本而非元件框；引脚按外端点向主体方向收回绘制。
  - `sync_board()` 支持 `pcb_uuid`，通过 `jlc_snapshot.js` 顶部 `PREFERRED_PCB_UUID` 选择指定 PCB。
- **服务端接口（`core/server.py`）**：新增 `AppContext._normalize_live_docs / project_docs() / schematic_page(page_uuid) / select_pcb(pcb_uuid)`；`load_local()` 支持 `pcb_uuid`；新增 `GET /api/project/docs`、`GET /api/schematic?sheet=<uuid>`、`POST /api/board/select`；`POST /api/local/open` 接受可选 `pcb_uuid` 并返回 `docs`。
- **前端双文档工作区（`static/index.html` / `static/app.css` / `static/app.js`）**：
  - 板图工作区顶部新增分段切换「原理图 / PCB」（默认 PCB）；PCB 模式为左「原理图」右「PCB」分栏（约 44% / 56%），工具栏新增「收起原理图 / 展开原理图」按钮；「原理图」模式为全宽单页查看。
  - 新增 `SchematicViewer`：支持适配窗口、滚轮缩放、拖拽平移、双击重新适配、屏幕坐标渲染图页边框 / 符号 / 导线 / 引脚 / 文字；缩小时自动隐藏次级文字避免重叠；切换模式或改变分栏宽度时自动重新适配。
  - 原理图面板顶部下拉按原理图分组列出图页（多原理图显示多个 `optgroup`），刷新按钮重新读取当前图页；PCB 面板顶部下拉列出工程全部 PCB，多 PCB 时可切换，离线工程调用 `/api/board/select` 重新解析所选 PCB，实时工程由工作台在嘉立创中打开并同步所选 PCB；单 PCB 时下拉禁用并显示「1 块 PCB」。
  - 同步板图、重新读取本地工程、切换工程后自动刷新文档清单与原理图；打开板图时显示「正在读取原理图…」加载态；`updateCanvasChrome` 文案由「分析重绘」改为「PCB 分析」。
- **实测**：
  - 真实嘉立创会话（MP4560-DCDC模块_copy）：`/api/project/docs` 返回 1 块 PCB、1 个原理图 Schematic1 的 P1；`/api/schematic` 实时捕获 26 元件 / 102 导线 / 64 引脚 / 53 文本，铺铜与 PCB 分析视图正常，页面控制台 `errors=[]`；1600×1000 下分栏、原理图全宽、PCB 收起侧栏均通过截图核对。
  - 官方 `eprj3-example.eprj3`（3 图页 P1/P2/P3）：界面下拉正确分组列出 P1/P2/P3 并逐页切换，P2 正确绘制 VCC / R5 / R6 / C3 / L3 / GND 真实符号。
  - `.eprj2` 快速入门示例：58 元件 / 97 导线原理图可打开并与离线 PCB 分屏显示；旧版说明文字按左对齐不再压住电路。
  - 合成验证工程：2 个原理图（Schematic1 3 图页 + Schematic2 1 图页）下拉显示 2 个分组；2 块 PCB 下拉可切换并重新解析，`/api/board/select` 返回所选 PCB 且文档清单同步更新。
  - 已知边界：当前真实工程只有 1 块 PCB，实时「多 PCB 切换」与 `dmt_Schematic` / `sch_Primitive*` 多图页行为尚未在真实多文档工程中逐一实测；接口均做失败降级，不影响当前 PCB 分析。实时原理图以工作台可读的图元近似绘制（器件体、引脚、导线、网络标签、说明文字），不替代嘉立创 EDA 原始符号库与交互编辑。`APP_VERSION` 升至 `0.3.24`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.23 — AI 副驾接入立创商城 MCP：实时查价、库存状态、参数、替代料与规格书

- **需求背景**：用户此前已把立创商城接在库存工作区「立创核验」里，但右侧 AI 副驾还不能直接调用立创商城 MCP。本版复用现有 OAuth 授权，把立创商城 4 个只读工具挂到 AI 副驾工具链，聊天里即可查价格、库存状态、封装、关键参数、替代料和规格书。
- **新增立创工具层（`core/lcsc_ai.py`）**：复用 `core/inventory.py` 的 `lcsc_api` / OAuth 授权文件 `data/inventory/立创授权.json`，实现四个只读工具：
  - `lcsc_search_components`：按型号 / 立创编号 / 参数 / 封装搜索，支持 `package`、`brand_origin`（国产 / 国际）、价格区间、排序、购买数量、现货 / 在售筛选；返回立创编号、型号、品牌、封装、库存状态、起订量、当前返回档位起售价、商品链接；最多展示前 10 条，并附立创搜索页链接。
  - `lcsc_get_component_detail`：按 C 编号读取商品详情、在售状态、SMT 标记、最小包装、参数表（`parameterName` / `parameterValue`）、规格书直链。
  - `lcsc_find_alternatives`：按 C 编号查询全部 / 国产 / 国际 / 同品牌替代料（每组最多展示前 10 条），返回相似度、替代标签、库存状态、起订量、价格与商品页链接。
  - `lcsc_get_datasheet_info`：按 C 编号返回规格书 / 认证资料文件列表（文件名、类型、下载链接）与平台预生成简介（应用领域 / 功能特性 / 产品简介）。
  - 数据归一化：价格统一为人民币当前返回档位起售价；库存只保留状态文本（有货 / 无货 / 充足），不返回库存数量；立创域名链接统一追加 `asst=lcsc_agent`，其它域名原样保留；工具结果压缩到紧凑结构（默认 10 条，替代料实测最大约 8.5K 字符）。
  - 异常兜底：未授权 / 刷新令牌失效返回 `LCSC_AUTH_REQUIRED` 与中文操作指引（到「库存」点「立创核验」重新授权）；非法参数返回 `LCSC_BAD_ARGS`；MCP 错误返回 `LCSC_ERROR`；任何错误与返回值都不暴露令牌。
- **AI 副驾（`core/ai.py`）**：`TOOLS` 追加 4 个 `lcsc_*` 工具 schema；`TOOL_LABELS` 增加「立创商城搜索 / 立创商品详情 / 立创替代料 / 立创规格书」；系统提示注入 `LCSC_SYSTEM_PROMPT`，要求先搜索拿 C 编号、只写库存状态不写数字、只展示当前返回档位起售价、链接原样使用、替代料需提醒核对规格书与样机，并在使用立创数据的回答末尾附固定免责声明；`run_agent_chat()` 对 `lcsc_*` 工具结果放宽内容截断到 14000 字符（其它工具仍为 6000）。
- **服务端（`core/server.py`）**：`AppContext.execute_tool()` 将 `lcsc_*` 路由到 `lcsc_ai_tool()`；`GET /api/bootstrap` 增加 `lcsc` 授权状态；新增 `GET /api/lcsc/status` 只读返回 `{authorized, access_valid, can_refresh, usable}`（不返回任何令牌）。
- **前端（`static/app.js`）**：`toolChipHtml` 支持 4 个 `lcsc_*` 工具的参数摘要（搜索显示关键词，详情 / 替代料 / 规格书显示立创编号）；连接页 AI 模型接口卡片说明补充「可通过立创商城 MCP 查询元器件价格、库存状态、参数、替代料与规格书」。
- **实测**：① 直接调用 4 个工具：搜索 `TPS5450DDAR` → `C114425`，¥12 起 / 库存充足；详情 13 项参数、SOP-8-EP-150mil、在售、SMT扩展库、规格书直链；替代料国产 4 / 同品牌 3；规格书 5 个文件 + 预生成简介；参数筛选搜索「0805 5Ω ±1% 电阻」返回 5 款；② 缺失授权文件模拟返回 `LCSC_AUTH_REQUIRED` 及中文指引；③ 真实 `/api/ai/chat` 实测模型自动依次调用搜索 → 详情 → 替代料 → 规格书，回答包含价格、库存状态、参数表、国产替代、规格书链接与免责声明；④ 无头 Chrome（1600×1000）发送问题后，AI 副驾正确出现「立创商城搜索 TPS5450DDAR」「立创替代料 C114425」等工具卡片与结果摘要，页面控制台 `errors=[]`；⑤ `/api/lcsc/status` 与 `/api/bootstrap` 均返回授权可用且不含令牌。`APP_VERSION` 升至 `0.3.23`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.22 — AI 副驾精简为纯对话界面：删除欢迎卡片、示例问题与快捷指令条

- **需求背景**：用户希望 AI 副驾只保留「对话区域 + 输入框」，删除顶部「你好，我是你的板图 AI 副驾」欢迎卡片及其四条示例按钮（审查这块板 / 解释 U3 / 检查电源与地 / 找出未连接），同时删除输入框上方的快捷指令条（全面审查 / 电源与地 / 未连接网络 / 解释选中器件），让副驾像正常聊天窗口一样干净。
- **前端（`static/app.js`）**：删除 `renderWelcome()` 及 `boot()` / `afterSnapshotChange()` / `applyBoardPayload()` / 切换工程时的调用；删除 `#chatWelcome` 容器与 `.welcome-card` / `.suggest-grid` 渲染；删除 `renderQuickPrompts()`、`#quickPrompts` 点击监听与 `S.ui.quickPrompts` / `promptSeq` 状态；`renderAiChrome()` 只保留上下文摘要、模型徽标与发送按钮状态同步；`boot()` 仅初始化 `#chatList`。
- **模板与样式（`static/index.html` / `static/app.css`）**：删除 `#quickPrompts` 快捷条容器，输入框占位改为中性文案「输入问题，向 AI 副驾提问…」；清理 `.welcome-*`、`.suggest-*`、`.quick-prompts` / `.quick-chip` 及窄屏隐藏规则等无用样式。
- **保留内容**：AI 副驾标题栏、上下文摘要、模型徽标、画板约束开关、对话记录区（按工程恢复历史消息、思考块、工具卡片、变更卡片）与底部输入框 / 停止按钮；总览页的「AI 快捷指令」卡片与审查页快捷入口不变。
- **实测**：无头 Chrome（1600×1000 / 1366×768）下 `#chatWelcome`、`#quickPrompts`、`.welcome-card`、`.quick-chip`、`.suggest-btn` 均不存在；`#aiPanel` 文本不含「你好，我是你的板图 AI 副驾 / 审查这块板 / 解释 U3 / 检查电源与地 / 找出未连接 / 全面审查 / 电源与地 / 未连接网络 / 解释选中器件」；输入框输入后发送按钮启用、清空后禁用；对话区 1600×1000 高 746px、1366×768 高 514px，输入区固定底部；控制台 `errors=[]`。`APP_VERSION` 升至 `0.3.22`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.21 — 离线打开本地 `.eprj3` / `.eprj2` 工程，不连接嘉立创也能看板图、用只读 AI 分析

- **需求背景**：用户希望工作台能自己读懂嘉立创工程文件，不启动、不连接嘉立创 EDA 也能「一键离线使用」——直接看到 PCB 板图、器件、焊盘、网络、走线、过孔、铺铜分铜区，并继续使用工作台分析视图与只读 AI 工具。
- **新增离线解析器（`core/local_project.py`）**：纯 Python 标准库。`.eprj3` 读取工程描述 JSON，从 `profile.pcbs` 定位 `pcb/*.epcb2` 并优先按 uuid 匹配主 PCB，解析 V3 日志文档（按 `(type,id)` 的 `ticket` 重放最终状态，空数据行视为删除），提取图层、板框 `POLY`、器件与封装 `PAD` / 独立 `PAD` / `PAD_NET`、`LINE` 走线、`VIA` 过孔、`POUR` 边框、`POURED` 实际铺铜（同一 `POUR` 的多个 `pourFill` 合并为一个 fill）、`FILL` 实心铜皮与 `NET`；`.eprj2` 以 SQLite 只读打开，PCB `dataStr` 为 V3 日志时复用同一 V3 解析，旧版 V2 位置数组日志也支持（提取 `COMPONENT` / `ATTR` / `PAD_NET` / 封装 `PAD` / `LINE` / `VIA` / `POUR` / `FILL` / `POLY` / `LAYER` / `NET`），并从 `components` / `devices` / `attributes` 表补全 V3 封装、器件文档与属性。输出统一经 `normalize_jlc_raw` / `finalize_snapshot`，标记 `source=local`、`offline=true`、`local_readonly=true`、`local_format`、`project_path`，DRC 为空态 `state=unknown,total=0`。
- **服务端（`core/server.py`）**：新增 `POST /api/local/open`（body `{"path": "..."}`，返回 `board` 与 `jlc` 状态；不存在的路径返回 `NOT_FOUND`，`.epro2` / `.eprj` 等返回 `UNSUPPORTED_FORMAT` 与中文提示）；新增 `load_local()` 切换本地只读快照并断开嘉立创挂接、重置选中 / 高亮 / 预览；启动时加载本地缓存保留 `source=local` 且不标 stale，`_auto_reload_local()` 在工程文件仍存在时自动重读、缺失时标 stale 并追加提示；本地模式下 `sync_board` 重读 `project_path`（不挂接 EDA）；`run_drc` 明确返回「离线板图没有实时 DRC 数据」；`_write_block_reason` / `_jlc_control` 对本地快照返回只读提示；`select_component` / `highlight_net` / `clear_focus` 继续在本地工作台生效。
- **AI（`core/ai.py`）**：系统提示词与 `build_board_context` 增加「本地工程文件离线解析快照」分支，明确其可做只读分析、不可声称改板 / 保存 / 运行实时 DRC，`drc.state=unknown` 不代表 DRC 通过。
- **前端（`static/app.js`）**：「打开本地工程」弹窗默认「离线查看板图」模式，可切「用嘉立创 EDA 打开」；`.eprj3` / `.eprj2` 工程行在连接页同时提供橙色「离线查看」与「嘉立创」入口，文件选择框在离线模式下走 `openLocalFromPath()`；顶栏 / 左栏 / 概览 / AI 欢迎卡 / 连接页显示「本地工程 · EPRJx 离线只读」及只读说明；本地快照下板图工具栏同步按钮显示「重新读取」；运行实时 DRC 直接提示离线不含实时 DRC，不请求 EDA。
- **实测**：① 官方 `samples/official-example/eprj3-example.eprj3` → 12 器件 / 25 焊盘 / 2 网络 / 2 走线 / 0 过孔 / 2 块铺铜（顶层 681.02 mm²、底层 847.18 mm²），24 个器件焊盘 + 1 个独立焊盘的位置 / 尺寸 / 旋转 / 层 / 网络与嘉立创实时校准快照 0 差异；② 真实「考核2」V3 日志备份（`.epru`，仅用于内部验证 V3 解析）40/41 器件位置旋转一致、216/216 个对应焊盘位置尺寸旋转网络 0 差异；③ `.eprj2` 官方快速入门示例 → 33 器件 / 83 焊盘 / 17 网络 / 98 走线 / 0 过孔 / 4 块 `FILL` 填充铜皮，97/97 贴近焊盘的走线端点网络吻合；`示例工程_FPC补强设计.eprj2`、`示例工程_彩色丝印设计.eprj2`（2 过孔）加载成功，无 PCB 的 3D 外壳 / 面板打印示例返回明确错误；④ 无头浏览器（Chrome headless 9226，1600×1000）实测两种格式均能在分析视图正确渲染，弹窗模式切换、连接页「离线查看」入口、内置示例切换均正常，整轮 `errors=[]`；⑤ API 实测离线 `select_component C1` / `highlight_net GND` 成功、`run_drc` 返回离线只读提示、`/api/jlc/sync` 在本地模式成功重读、重启后本地缓存自动恢复。已知边界：`.epro2` / `.eprj` 暂不支持离线解析；旧版 V2 `.eprj2` 文件未保存 `POURED` 填充的铺铜只显示边框；已保存的实际铺铜按文件数据如实绘制（不重新计算避让环）；`.eprj2` 新版 V3 的 SQLite 文档结构以现有样本与兼容分支验证，尚未用真实新版 `.eprj2` 逐一实测。`APP_VERSION` 升至 `0.3.21`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.20 — AI 副驾支持读取与受控修改过孔，解决「未连接网络」过孔无法处理的问题

- **问题背景**：用户板图中两个过孔被检测为「未连接网络」，旧版 AI 副驾回答“受控修改只支持走线和铺铜，不能删除过孔，也读不到过孔的网络，请在嘉立创 EDA 里框选这两个过孔”，但实际板图快照已包含过孔网络，只是工具未向 AI 暴露过孔读取与修改能力。
- **过孔读取（`core/server.py`）**：`list_board_primitives` 的 `target` 新增 `via`（默认 `all` 同时返回走线、铺铜、过孔）；过孔按 `id` / `net` 过滤（贯通孔不受 `layer` 限制），返回 `id / net / x_mm / y_mm / diameter_mm / hole_mm`，summary / info / total_vias / truncated 同步更新；AI 可直接用 `obj1_type=Via` 的 DRC 条目 id 查到对应过孔网络与坐标。
- **过孔受控修改（`core/server.py`）**：`propose_primitive_change` 支持 `target=via` 的 `add_via / update_via / delete_via`：新增需 `net / x_mm / y_mm / diameter_mm / hole_mm`，修改只传变化字段；校验网络在板图网络表内、坐标在板框内、外径 0.2–5.0 mm、孔径 0.1–4.0 mm 且环宽 ≥0.05 mm；`_is_primitive_change` / `_primitive_state_matches` / `_primitive_diff` / `_primitive_stale_reason` / `_primitive_target_label` 全部支持过孔，变更卡片展示网络、坐标、外径、孔径差异。
- **确认 / 撤销执行（`core/server.py`）**：`_build_primitive_transition_js` 新增 `add_via / update_via / delete_via` 分支，通过 `eda.pcb_PrimitiveVia.getAll / create / modify / delete` 写入、读回校验（`viaState` / `viaPatch` 负责 mm 与编辑器 raw 单位换算，修改同样只发送变化字段，id 变化时按目标状态匹配替代图元）；保存、备份、自动同步沿用原受控流程，新增 / 删除 / 修改均可撤销（撤销删除按原网络与坐标重建）。
- **AI 提示词与工具（`core/ai.py`）**：`TOOL_LABELS`、`TOOLS` schema、SYSTEM_PROMPT、`jlc_mcp` / `easyeda_skill` 说明与板图上下文统一改为「走线 / 铺铜 / 过孔」；明确 DRC 里 `obj1_type=Via` 的「未连接网络」应先用 `list_board_primitives(target="via", id=obj1)` 读网络，再决定生成 `delete_via` 或补走线，禁止在未查询前声称读不到过孔网络。
- **前端（`static/app.js`）**：`CHANGE_ACTION_LABELS` 增加 `add_via / update_via / delete_via`；`toolChipHtml` 的 target 文案支持「过孔」；`flyToPrimitivePreview` 支持按过孔坐标定位；`_drawPrimitivePreview` 绘制过孔 before 虚线白圆 / after 青色圆环与钻孔，并标注「待确认：新增 / 修改 / 删除过孔」。
- **实测**：① 隔离示例工程副本（临时 headless 会话）24/24 项真实 EDA 闭环通过：读取过孔列表、新增过孔 + 确认 + 读回 + 撤销、再次新增、修改坐标 / 外径 / 孔径 + 读回 + 撤销恢复、删除 + 撤销恢复、清理测试过孔，所有写入均由 `PCB_PrimitiveVia` 成功落盘并同步；② 真实板图「考核2」两个 DRC 报「未连接网络」的过孔：`b7bfe8627656c58e` @ (24.26, 53.98) mm 与 `0e3786c66502f48c` @ (19.69, 53.98) mm，均为 `VIN` 网络、外径 0.61 mm、孔径 0.305 mm；两者顶层各有 VIN 支路走线连接、底层无走线或铜皮，所以是单端悬空过孔（可删除，或补底层 VIN 走线接入主干）；③ 单元验证过孔读取过滤、新增/修改/删除提议、非法网络与孔径拒绝，浏览器页面加载无控制台报错。`APP_VERSION` 升至 `0.3.20`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.19 — AI 副驾按工程记忆上下文，单次提问工具调用上限提升到 10 轮

- **工程级上下文持久化（`core/server.py` / `core/config.py` / `static/app.js`）**：新增数据文件 `data/ai_history.json`；`AppContext.project_key()` 按当前板图 `pcb_uuid` 生成独立上下文键（无 UUID 时退化为本地 `project_path` 哈希或工程标题 + 板名哈希，演示板固定为 `demo`），`state_dict()` 返回 `project_key` / `project_title`，`/api/bootstrap` 附带当前工程的 `ai_history`。新增 `GET /api/ai/history?project_key=...` 与 `POST /api/ai/history`（保存 / 读取指定工程对话；单工程最多保留最近 80 条、总大小约 700 KB 内、最多 40 个活跃工程；写入前清理流式占位与超大字段，传空数组可清空）。
- **前端按工程恢复与隔离（`static/app.js`）**：`S.ui.chatProjectKey` 绑定当前工程；`sendChat()` 发起请求时立即落盘用户消息（含思考中刷新也不丢），`finishAssistant()` 防抖保存完整回答（正文、思考摘要、工具卡片、关联变更卡片）；首次加载从 `/api/bootstrap` 的 `ai_history` 恢复当前工程对话；`applyBoardState()` / `afterSnapshotChange()` / `applyBoardPayload()` 检测 `project_key` 变化时先保存旧工程、再调 `/api/ai/history` 加载新工程自己的上下文；`refreshMessage()` 增加工程键守卫，避免切换工程时旧工程流式响应串入新工程。每次请求 AI 发送最近 30 条消息（旧 12 条），后端 `_clean_messages_for_api()` 保留最近 32 条、每条 16000 字符（旧 16 条 / 12000 字符）。
- **放宽工具调用轮次（`core/ai.py`）**：`run_agent_chat()` 将 `max_rounds = 5` / `tool_rounds >= 4` 调整为 `max_tool_rounds = 10` / `max_rounds = 12`；达到上限时提示改为「本次工具调用已达上限（10 轮），先给出以上分析。」，复杂改板流程不再在第 4 轮被截断。
- **实测**：① 无头浏览器注入当前工程测试对话后刷新：恢复用户消息、助手正文、思考折叠块、工具标签「运行 DRC」和关联的 `chg0003` 变更卡片；② 切到演示板后只显示演示板对话，刷新仍恢复演示板对话；再点「同步嘉立创板图」回到「考核2」后自动恢复考核2 的对话，演示板内容未串入；③ 真实发送「只回复这六个字：上下文测试OK」后 `ai_history.json` 落盘 2 条（user / assistant），刷新页面完整恢复两条消息；④ 单测让模型连续返回工具调用，确认执行 10 轮工具、第 11 次请求输出 10 轮上限提示；⑤ 全部测试对话已清理，页面无控制台报错，服务恢复 `version=0.3.19`、`connected=true`、`stale=false`（41 器件 / 458 走线 / 11 铺铜区）。`APP_VERSION` 升至 `0.3.19`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.18 — 修复云端 / 团队工程修改卡片误报“未检测到工程文件落盘变化”

- **根因（`core/server.py` / `static/app.js`）**：云端 / 团队工程没有本地 `project_path`，`confirm_change()` / `undo_change()` 里 `fp_before` 为空，`_wait_disk_change()` 返回 `False`，结果仍记录 `disk_verified: false`；服务端 `out["warning"]` 只在 `fp_before` 非空时才提示落盘失败，但前端 `changeCardHtml()` 只判断 `disk_verified === false` 就显示“修改已写入编辑器并调用保存，但未检测到工程文件落盘变化，请确认工程已真正保存？”，导致云端工程所有成功执行的修改卡片都出现误报——实际上 `pcb_Document.save()` 已成功且读回校验通过，并已同步到最新板图。
- **后端修复（`core/server.py`）**：`confirm_change()` / `undo_change()` 仅在存在本地工程文件与 `fp_before` 指纹时调用 `_wait_disk_change()`，无本地文件时 `disk_verified = None`（不适用），不再写成 `false`；写入 `result` / `result_undo` 时保留 `None`。`_load_changes()` 加载历史记录时，对 `board.project_path` 为空的记录自动把 `result.disk_verified` / `result_undo.disk_verified` 的 `false` 迁移为 `None` 并保存 `changes.json`。
- **前端修复（`static/app.js`）**：`changeCardHtml()` 新增 `hasLocalProject = !!String(c.board?.project_path || '').trim()`，仅在存在本地工程路径时才对 `disk_verified === false` 显示落盘警告；历史云端工程修改卡片也立即不再误报。
- **实测**：重启 v0.3.18 后 2 秒 `/api/health` 通过；`data/changes.json` 中 `chg0003`–`chg0010` 的 `disk_verified` 全部由 `false` 迁移为 `null`；确认刚执行的 VIN 补线已保存在板图快照：`a040be05030ef712`、`a1e538f14ff9ce21`、`c6b83b8c581f9915`、`ba0fccbe940662b6` 四条走线均存在于 `board_cache.json`（41 器件 / 455 走线 / 3 铺铜，`snapshot.synced_at=2026-12-26T14:16:42+08:00`）；服务当前 `version=0.3.18`、`connected=true`、`stale=false`，已挂接「考核2」。`APP_VERSION` 升至 `0.3.18`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.17 — 修复连接后仍提示“板图快照已过期（缓存态）”导致 AI 无法提议改板

- **根因（`core/server.py`）**：服务重启时 `_load_initial_board()` 从 `board_cache.json` 加载上次快照并标记 `state.stale=true`；「考核2」是云端 / 团队工程，快照与 CLI 会话的 `path` 都为空，旧 `_auto_attach()` 只按 `project_path` 匹配并直接 return，导致重启后不会自动连接；手动调 `/api/jlc/attach` 时 `attach_session()` 只设置 `attached_session` 而不同步板图，于是出现“已连接 + stale=true（缓存态）”；运行实时 DRC 只更新 `snapshot.drc`，不会刷新器件/走线/铺铜几何也不清 `stale`；AI 调 `propose_primitive_change` 时被 `_write_block_reason()` 返回“板图快照已过期（缓存态），请先同步最新板图后再修改。”反复重试仍然失败。
- **自动挂接与同步（`core/server.py`）**：新增 `_session_title_key()`（取会话标题 `|` 前的主标题）与 `_snapshot_matches_session()`（本地工程比 `project_path`，云端工程退化比标题前缀）；`_auto_attach()` 匹配到运行中的会话后设置为 `attached_session` 并调用 `sync_board()`，启动即自动同步最新板图并清除 `stale`，失败时保持原状态不崩溃。
- **连接时自动刷新板图（`core/server.py` / `static/app.js`）**：`attach_session(session_id, sync=True)` 默认在挂接后自动 `sync_board()`，并在 `jlc_status()` 返回 `sync_error`（默认空串，供前端区分连接成功但自动同步失败）；`/api/jlc/attach` 当发生同步时附带 `board` 负载。`static/app.js` 抽出 `applyBoardPayload()` 统一应用快照与状态；`connectJlc()` 挂接后立即应用返回的 `board` 并提示“已连接嘉立创，并已同步最新板图”，若 `sync_error` 非空则提示手动点「同步板图」；`syncBoard()` 自动挂接路径传 `sync:false` 避免重复同步。
- **实测**：v0.3.17 重启后 1.5 秒 `/api/health` 通过，`/api/bootstrap` 显示自动挂接「考核2」、`stale=false`、`connected=true`、`synced_at=2026-12-26T14:09:10+08:00`、41 器件 / 456 走线 / 3 铺铜；`/api/jlc/disconnect` 断开后 `/api/jlc/attach`（默认 sync）6.49 秒返回 `ok=true`、`connected=true`、`sync_error=""`、`has_board=true`、`board.state.stale=false`、`board.snapshot.synced_at=14:09:25`；`/api/jlc/attach` 传 `sync:false` 5.33 秒返回 `ok=true`、`connected=true`、`has_board=false`。`APP_VERSION` 升至 `0.3.17`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.16 — 修复已打开嘉立创仍提示“没有运行中的会话”/状态轮询误判断开

- **根因（`core/jlc.py` / `core/server.py`）**：嘉立创 CLI 的 Electron 壳有时已经完整输出 JSON 却迟迟不退出，旧 `_run()` 仍等 `proc.poll()` / `proc.wait()` 到 10 秒超时并丢弃已收到的输出，导致 `session list` 报超时、`/api/jlc/status` 返回 `sessions=[]`；连接页每 15 秒的状态轮询与点击「连接嘉立创」还会并发启动多个 `lceda-pro` 命令行实例；`jlc_status()` 又会在 CLI 临时失败时把 `attached_session` 清空，于是刚连上的会话被误判断开，再点「连接嘉立创」就提示没有运行中的会话。
- **CLI 调用修复（`core/jlc.py`）**：新增 `_is_complete_json_output()`；`_run()` 改为同时监听“进程退出”和“stdout 出现完整 JSON”，只要完整 JSON 已到达就立即结束等待，若壳进程仍挂着则用 `_kill_tree()` 只结束该 CLI 进程树（不碰用户嘉立创主窗口）；新增 `_cli_lock` 让所有 CLI 调用（状态轮询、连接挂接、同步、MCP invoke）串行执行，避免并发争用。
- **状态保持（`core/server.py`）**：`jlc_status()` 仅在 CLI 正常返回会话列表时才清理不在列表中的挂接会话；CLI 临时超时/失败时保留已挂接会话，不再把“已连接”抖动成“未连接”。
- **连接按钮（`static/app.js`）**：`connectJlc()` 的 `/api/jlc/status` 失败时自动重试一次（间隔 450ms），临时失败时保留上次已知 `sessions`，并优先挂接 `!headless` 的窗口会话；失败 toast 区分实际 CLI 错误与确实没有会话；`syncBoard()` 的自动挂接同样优先窗口会话。
- **实测**：停止 MCP 并断开连接后按「连接嘉立创」流程重新挂接「考核2」成功（MCP 启动约 1.25 秒、状态查询约 1 秒、挂接约 1.7 秒）；伪造“打印完整 JSON 后继续挂住 30 秒”的 CLI 进程，`_run()` 0.58 秒返回；4 个并发 `session_list` 调用串行化后均成功，只看到 1 个真实窗口会话「考核2」；清理了旧服务残留的 3030 端口 MCP 进程与 3 个测试 headless 会话。`APP_VERSION` 升至 `0.3.16`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.15 — 修复「同步板图」一直转圈；AI 副驾支持走线 / 铺铜受控修改（新增、修改、删除 + 撤销）

- **同步转圈根因（`core/jlc.py`）**：点击「同步板图」后前端调用 `/api/jlc/status` → `session list` 与 `/api/jlc/sync` → `invoke`，而 `JlcBridge._run()` 使用 `subprocess.run(capture_output=True)` 会一直等 stdout/stderr 管道 EOF；嘉立创 CLI 本身立即退出并输出完整 JSON，但后台 Electron 子进程继承了管道写端，导致 Python 阻塞到超时（15s 以上），前端看起来一直转圈。新增 `_kill_tree(proc)` 与基于 `Popen` + 守护读取线程的新 `_run()`：只等待 CLI 进程退出（超时用 `taskkill /T /F` 结束进程树），再等约 1 秒读完输出并关闭管道。实测 `session list` 约 0.97s、`invoke` 约 1.03s；真实工程「考核2」同步 3.35s（41 器件 / 451 段走线 / 3 块铺铜）。
- **同步按钮转圈未复位（`static/app.js`）**：`syncBoard()` 成功分支把 `S.ui.syncing = false` 并隐藏加载遮罩后漏调 `syncBoardLoadingUI()`，按钮仍保留 `.loading` 与 `disabled`；本版补齐，并实测 3.6s 后按钮恢复、toast 显示「已同步『Board1』：12 个器件 / 2 个网络」、遮罩隐藏。
- **AI 副驾拒绝走线 / 铺铜修改的根因（`core/ai.py`）**：旧版 `SYSTEM_PROMPT` 明确写“走线 / 铺铜改动暂不支持”，工具也只提供器件级 `propose_component_change`；本版新增 `list_board_primitives` 只读工具与 `propose_primitive_change` 受控变更工具（`TOOL_LABELS` / `TOOLS` schema / 提示词同步更新），明确支持走线与铺铜的 `add / update / delete`，仅剩增删器件、焊盘、层叠设置不支持；提示 AI 修改/删除前先用 `list_board_primitives` 查 id 与当前状态。
- **后端走线 / 铺铜受控修改（`core/server.py`）**：新增 `_track_state_from_snap`、`_pour_state_from_snap`、`_primitive_state_matches`、`_primitive_diff`、`_validate_ring` 等；`list_board_primitives(args)` 返回走线（id / net / layer / 端点 mm / 线宽 mm / 长度）与铺铜（id / net / layer / 名称 / 优先级 / 填充方式 / rings_mm / 包围盒 / 填充数量 / 面积 / 是否已铺铜）；`propose_primitive_change(args)` 校验网络在板图网络表内、铜层合法、走线 0.05–5.0 mm 且长度 ≥0.1 mm、铺铜轮廓 3–64 点且面积 ≥0.5 mm²、不自交且在板框内、名称唯一；`confirm_change` / `undo_change` 按 `_is_primitive_change` 分支调用 `_exec_primitive_via_mcp()`，通过 `PCB_PrimitiveLine.create/modify/delete` 与 `PCB_PrimitivePour.create/modify/delete` 写入，铺铜改写后自动 `rebuildAllCopperRegions()`，统一调用 `pcb_Document.save()` 并读回校验。
- **实测中发现并处理的 EDA API 限制**：① `PCB_PrimitivePour` 的 `lineWidth` 在 `create`（传 0.6 读回 0.2）与 `modify`（返回 0.35 但 `getAll()` 仍 0.2）都不持久化，因此铺铜创建 / 修改时明确拒绝非 0.2 mm 的 `line_width_mm` 并提示原因，不再显示虚假的“已修改线宽”；② 修改走线时如果连同四舍五入后的全部坐标一起传给 `modify`，EDA 可能微调端点并自动重分段导致原图元 id 丢失，本版只发送真正变化的字段（只改线宽就只传 `lineWidth`），并在 id 变化时按目标状态匹配替代图元、记录新 id 供撤销；③ 铺铜优先级的冲突场景仍可能重建后丢失，执行 JS 在重建后找不到目标铺铜时明确报错，不会静默成功。
- **云端 / 团队工程备份（`core/server.py`）**：`_backup_project()` 在无本地工程路径（例如通过客户端直接打开的团队工程「考核2」）或本地文件不存在时返回 `skipped`，不再抛出 `NO_PROJECT` 中止确认执行；确认结果附带“未做文件级备份”提示，并跳过落盘哈希校验警告。
- **前端变更卡片与预览（`static/app.js`）**：`CHANGE_ACTION_LABELS` 增加 `add_track / update_track / delete_track / add_pour / update_pour / delete_pour`；`changeCardHtml` 对图元变更显示「对象 target_label」；`locateChange` 支持 primitive 类型并在待确认时设置 preview + `flyToPrimitivePreview()`；`Viewer._drawPrimitivePreview()` 绘制走线 before 灰色虚线 / after 青色高亮与端点、铺铜 before / after 轮廓与标签；`toolChipHtml` 显示 primitive 工具参数；设置页受控写入说明更新为包含走线 / 铺铜。
- **实测**：隔离示例副本 `pcb_v0315_api_test3` 上 26/26 项闭环测试通过——走线新增 + 撤销、线宽修改 + 撤销、端点移动 + 线宽修改 + 撤销（验证 id 保持、数量不变）、删除 + 撤销；铺铜新增（默认 0.2 mm、填充 1 块）+ 轮廓缩小修改 + 撤销 + 新增撤销，删除 POUR2 + 撤销（重建覆铜数量与轮廓恢复）；拒绝铺铜自定义线宽（创建 0.25 / 修改 0.35）测试通过；无工程路径备份跳过测试通过。模拟 OpenAI 工具调用的 UI 实测：AI 副驾出现「提议修改走线/铺铜 · 走线 · add」工具标签与待确认变更卡片（标题「新增走线（GND / 底层） chg0018」、5 行差异、目标「对象 走线 新增（GND / 底层）」、按钮 确认执行 / 取消 / 在板图定位），点击「在板图定位」后画布哈希变化并正确绘制青色新增走线预览；浏览器控制台无异常；同步按钮点击后 3.6s 解除转圈并提示成功。测试产生的 28 个临时备份与 18 条测试变更记录已清理，AI 设置已恢复，服务已重新连接真实会话并同步「考核2」。`APP_VERSION` 升至 `0.3.15`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.14 — 连接页恢复左右两列、板图只保留分析视图并删检查器条、设置页改为只读内置技能 + 可编辑补充约束

- **连接页恢复左右两列（`static/app.js` / `static/app.css`）**：v0.3.13 误做成上下竖排，本版改回两列并排——嘉立创 EDA 专业版统一连接卡片在左列（约 758px 宽，内部状态表 / 按钮 / 本地工程改为单列纵向排列），AI 模型接口卡片在右列（约 646px 宽），两块卡片顶部对齐；「最近变更」队列移到两列下方整行显示（1600×1000 实测左列 124–882px、右列 898–1544px、最近变更 124–1544px，1366×768 两列宽 662 / 564px；≤1100px 才回退单列）。
- **删除「嘉立创原图」与截图（`static/index.html` / `static/app.js` / `core/server.py` / `core/jlc.py`）**：板图工具栏删除「嘉立创原图」切换按钮与「截图」按钮，只保留单个「分析视图」与「同步板图」；画布删除 `#captureImg` / `#captureEmpty` 及原图加载监听；连接页删除「嘉立创原图」预览区与「重新截取」按钮；全局设置删除「同步时自动截取嘉立创原图」开关与 `jlc.auto_capture` 配置；后端删除 `AppContext.capture()`、`JlcBridge.capture()`、`POST /api/jlc/capture`、`GET /api/captures/<file>` 路由，`sync_board()` 不再自动截图，快照 / 状态不再带 `capture_url`（旧 `data/captures/` 文件留在磁盘，不再新增）。
- **删除板图底部检查器条（`static/index.html` / `static/app.js`）**：删除 `#inspectorBar` 及其 `renderInspector()`，不再显示「点选板图上的器件 … 查看审查」「AI 解读 / 定位」等冗余操作；器件定位、解读和审查统一在右侧 AI 副驾完成（欢迎文案与输入框仍支持「定位 R2」）。画布区因此向下延伸，1600×1000 下 `#canvasWrap` 高度约 875px。
- **设置页重构为只读内置 + 可编辑补充（`core/ai.py` / `core/server.py` / `static/app.js` / `static/app.css`）**：新增 `skills/lceda-pro-review/`（把第二个技能 `lceda-pro-review` 的 `SKILL.md` 与参考脚本纳入项目，与原有 `skills/easyeda-api/` 一起作为两个内置 Skill）；`core/ai.py` 新增 `builtin_skill_sections()`，把「画板约束内置规则（`EASYEDA_SKILL_PROMPT`，667 字符）」「EasyEDA API Skill 提示词原文（`skills/easyeda-api/SKILL.md` 去 frontmatter，20161 字符）」「lceda-pro-review 工程审查提示词原文（`skills/lceda-pro-review/SKILL.md` 去 frontmatter，4714 字符）」三块只读内容拼成 `builtin_text`（约 2.57 万字符），不注入 287 篇 API 文档；生效文本 `text = builtin_text + 用户补充约束`。设置页用三个带「内置 · 只读」锁标的深色淡字只读文本框展示（不可编辑），下方「我的补充约束」为唯一可编辑区（默认留空，支持保存 / 清空补充 / 重新载入），`skills.easyeda_api.constraint` 只存用户补充内容；`GET /api/skills/easyeda/constraint` 返回 `text / builtin_text / custom_text / is_custom / chars / builtin_chars / custom_chars / sections[]`，`POST` 允许保存空补充（上限 60000 字符）；`revise_easyeda_skill_constraint()` 系统提示改为只输出补充约束修改稿、不复述内置技能，避免 AI 改动只读部分。
- **实测**：1600×1000 与 1366×768 连接页两列并排无横向溢出，页面不出现「嘉立创原图 / 截图」；板图工具栏只有「分析视图」+「同步板图」，DOM 中 `#inspectorBar`、`#btnStageCapture`、`#captureImg` 均不存在，9 块铜区图例正常；设置页三块内置区 `readOnly=true`、颜色 `rgb(143,162,188)`（比可编辑区 `rgb(220,231,247)` 更淡）且字数 667 / 20161 / 4714，补充区可编辑；UI 保存补充约束后 `is_custom=true`、`builtin=25705`、`total=25737`，清空保存后回到 `is_custom=false`、`total=25705`；API 实测 AI 辅助修改只返回 22 字符的补充稿（不含内置内容）。浏览器控制台无异常；本地工具「物料核对清单」未改动。`APP_VERSION` 升至 `0.3.14`，`README.md`、`CHANGELOG.md` 同步更新并推送 GitHub。

## 2026-12-26 · v0.3.13 — 连接页竖排整理、分析视图铜区逐块小眼睛与「设置」画板约束编辑（含 AI 辅助修改）

- **连接页（`static/app.js` / `static/app.css`）**：删除「运行中的会话」整块列表（`sessionRows`、`.session-list`）和状态表里的「运行中会话」计数，会话由「连接嘉立创」自动挂接；`.connect-grid` 改为单列，嘉立创 EDA 专业版连接卡片与 AI 模型接口卡片改为上下竖排（1600×1000 下两块宽 1420px，JLC 位于 201–745px、AI 位于 761–1553px，可同时看到两块卡片头部与关键字段）；页面文案同步说明画板约束内容在「设置」中管理。
- **分析视图铺铜逐块显隐（`static/app.js` / `static/app.css`）**：`pourBlocksOf()` 为每块铜区增加 `key = layer:idx`；`renderPourLegend()` 每行改为 `<button data-pour-toggle>` 并增加右侧小眼睛（开 / 关分别用 `eye` / `eye-off`），状态文字显示面积、「层隐藏」或「已排除」；`_drawPours()` 读取 `S.ui.hiddenPours`，被排除的铜区跳过填充、标签与边框；点击图例行或小眼睛切换该铜区，若所属层被整层隐藏则先恢复该层并显示该铜区；`layers-all-on` 与切换快照时清空 `hiddenPours`；铺铜图例改为可交互（`pointer-events:auto`、可滚动、最大高度 246px）。
- **当前板图与 AI 定位提示**：左栏 `info-grid` 删除「器件 / 焊盘」和「走线 / 过孔」两格，仅保留板框尺寸与层数；检查器空状态改为「点选板图上的器件」，去掉「或让 AI 帮你定位」；AI 副驾欢迎文案补充「也可以直接说『定位 R2』让我帮你定位并高亮器件」，输入框占位更新为「问点什么，例如：帮我定位 R2、审查这块板的电源与地…」。
- **左侧新增「设置」页（`static/index.html` / `static/app.js` / `static/app.css`）**：导航在「连接」下方新增「设置」（`data-view="settings"`）；`renderSettings()` 展示画板约束技能状态（已启用 / 已停用、内置默认 / 自定义内容）、当前约束全文编辑框（默认 667 字符，330px 高）、字数与未保存修改提示；提供「保存修改」「恢复默认」「重新载入」按钮；保存 / 恢复默认后 toast 提示并立即生效。
- **画板约束读取与 AI 辅助修改（`core/ai.py` / `core/server.py` / `core/config.py`）**：默认配置新增 `skills.easyeda_api.constraint = ""`；`easyeda_skill_constraint(settings)` 返回当前生效文本（自定义优先，否则用 `EASYEDA_SKILL_PROMPT`），`run_agent_chat()` 改为动态读取；新增 `revise_easyeda_skill_constraint()`，通过已配置的 OpenAI 兼容接口按用户自然语言要求返回完整修改稿（不自动保存、自动去掉代码围栏）；`update_settings()` 支持保存 / 清空 `constraint`（等于内置默认时回退为空，最长 60000 字符）；新增 `GET /api/skills/easyeda/constraint`、`POST /api/skills/easyeda/constraint`、`POST /api/skills/easyeda/constraint/revise`。设置页「AI 辅助修改」输入修改要求并点击按钮，生成稿填入编辑框并提示核对后保存；未配置 AI 时给出明确错误提示。
- **实测**：1600×1000 与 1366×768 下连接页无「运行中的会话」列表，两块连接卡片竖排且无横向溢出；分析视图 `info-grid` 仅 `板框尺寸 / 层数`，检查器无「AI」字样，9 块铜区图例均带小眼睛；点击顶层铜区 1 后图例变「已排除」且画布哈希变化，再次点击恢复；隐藏顶层后顶层 7 块图例变「层隐藏」，点击其中一行同时恢复顶层与该铜区；设置页手动改约束保存后 `is_custom=true`、恢复默认保存后回到 667 字符内置默认；`AI 辅助修改` 实际调用 `deepseek-flash` 成功返回修改稿并填入编辑框（不自动保存）；浏览器控制台无异常。`APP_VERSION` 升至 `0.3.13`，`README.md` 同步更新。

## 2026-12-26 · v0.3.12 — 统一「连接嘉立创」开关：自动挂接会话、绿色「已连接」等宽按钮，移除会话列表重复「连接」按钮

- **统一连接入口（`static/app.js`）**：移除「运行中的会话」每一行里的「连接」按钮（`data-action="connect-session"`）及只被它使用的 `attachSession()`，会话行只显示状态徽标——已挂接为绿色「已连接」，未挂接为灰色「运行中」；栏目标题注明「由上方『连接嘉立创』统一连接」，避免与主按钮冲突。
- **连接 = 启动 MCP + 挂接会话**：用 `connectJlc()` / `disconnectJlc()` 取代 `toggleMcp()`；点击「连接嘉立创」先 `POST /api/mcp/start` 启动 MCP，再拉取 `/api/jlc/status` 并在未挂接时自动 `POST /api/jlc/attach` 挂接一个运行中的会话（优先 `headless=false` 的窗口会话）；若当前没有运行中的会话则提示先点「启动嘉立创 EDA」或打开工程；成功后 toast「已连接嘉立创，请到板图工作区点击『同步板图』更新板图。」。点击绿色「已连接」时调用 `POST /api/mcp/stop` 与 `POST /api/jlc/disconnect`，统一停止 MCP 并解除会话挂接。
- **按钮状态与尺寸固定**：连接按钮文案与样式变为：未连接为橙色 `.btn.primary`「连接嘉立创」；连接中为橙色禁用「连接中…」；已连接为绿色 `.btn.connected`「已连接」（`check` 图标，悬停提示「嘉立创已连接，点击断开连接」）；断开中为绿色禁用「断开中…」。`static/app.css` 为 `.jlc-unified-card .cc-actions` 设置 `display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto; align-items: stretch;`，前两个主按钮始终等宽、高度 36px，不再出现灰色 `.btn.ghost`「断开连接」导致变黑白与宽度跳变；新增 `.btn.connected` 绿色渐变、hover 与 loading 指示器样式。
- **提示同步**：`syncBoard` 未连接提示、实时 DRC 提示、连接步骤 02 文案均改为统一使用「连接嘉立创」；MCP 工具区空状态区分为「MCP 已启动，等待返回工具清单」与「MCP 尚未启动…」。
- **实测（真实运行中的嘉立创 EDA 会话）**：1600×1000 已连接态按钮为「启动嘉立创 EDA（btn primary 300.2×36）/ 已连接（btn connected 300.2×36）/ 写入开关（btn ghost 94.4×36）」，会话行仅一个「已连接」徽标、可点击元素 0 个，顶栏「嘉立创 · 已连接」；点击「已连接」后变为橙色「连接嘉立创」，两个主按钮仍均为 300.2×36，会话徽标变「运行中」、顶栏变「嘉立创 · 待连接 1」、toast「已断开嘉立创连接」；再次点击「连接嘉立创」后自动启动 MCP 并挂接会话，按钮变回绿色「已连接」（300.2×36），会话徽标「已连接」、顶栏「嘉立创 · 已连接」、toast 提示去板图工作区同步；浏览器控制台无异常。`APP_VERSION` 升至 `0.3.12`，`README.md` 同步更新。

## 2026-12-26 · v0.3.11 — 连接中心按钮统一为橙色「启动嘉立创 EDA」+「连接嘉立创」、同步板图归位板图页、打开工程改为系统文件选择框

- **连接中心（`static/app.js` `renderConnect()`）**：把「启动 MCP 模式」改名为「连接嘉立创」（MCP 运行中显示「断开连接」），与「启动嘉立创 EDA」一起改为橙色 `.btn.primary` 高亮，「写入开关」仍为灰色 `.btn.ghost`；移除连接页的大号「同步板图」主按钮，以及会话行的「同步 / 连接并同步」按钮，会话已连接时只显示「已连接」徽标与「连接 / 打开」；本地工程列表按钮由「打开并同步」改为「打开」；空状态与底部提示同步改为「连接页只负责启动 / 连接，同步请到板图工作区点『同步板图』」。
- **连接行为**：`attachSession()` 不再自动调用 `syncBoard()` 或跳转板图，只挂接会话并提示「已连接嘉立创会话，请到板图工作区点击『同步板图』更新板图。」；`launchJlc()` / `toggleMcp()` 的 toast 文案同步改为「连接嘉立创 / 断开嘉立创」语义。板图工作区顶部原有「同步板图」按钮保持不变；总览右上快捷同步入口保留。
- **系统文件选择框（新增 `core/pick_project.py`、`core/server.py`）**：新增 `AppContext.pick_project_file(initial)` 与 `POST /api/jlc/pick-project`；弹窗经由子进程运行 tkinter 原生文件对话框（标题「选择嘉立创 EDA 工程文件」，过滤 `.eprj3 / .eprj2 / .epro2 / .eprj` + 所有文件，置顶），服务由 `pythonw.exe` 启动时自动改用同目录 `python.exe` 并加 `CREATE_NO_WINDOW` 避免黑窗；对话框 stdout 输出单行 JSON `{"ok": true, "path": "..."}`，取消时路径为空字符串。
- **打开工程弹窗（`renderProjectsModal()` / `openProjectPicker()` / `pickProjectFile()`）**：移除手输路径输入框 `#manualProjectPath` 与「打开」按钮，替换为橙色「选择工程文件…」按钮 `#btnPickProject` + 单行提示「从电脑选择 .eprj3 工程文件，不用手输路径」；选择中按钮显示「正在选择…」并禁用关闭 / 列表按钮，取消后恢复弹窗且不报错，选中后直接调用 `openProjectFromPath()` 打开、挂接并载入板图；总览「打开本地工程 / 打开工程」、板图左栏「当前板图 → 切换」共用此弹窗。
- **实测**：`node --check static/app.js` 与 `py_compile` 通过；`core/pick_project.py` 独立测试与 `POST /api/jlc/pick-project` HTTP 测试都正确返回 `C:/Users/Administrator/AppData/Local/Temp/pick_test.eprj3`；页面 DOM 断言连接中心 `.cc-actions` 按钮为「启动嘉立创 EDA（btn primary）/ 连接嘉立创（btn primary）/ 写入开关（btn ghost）」，`#connectContent [data-action="sync-board"]` 数量为 0；板图页 `#btnSyncBoard` 仍为「同步板图」；CDP 点击弹窗「选择工程文件…」后按钮变「正在选择…」且弹窗按钮禁用，按 ESC 取消系统对话框后 1.6s 恢复「选择工程文件…」、弹窗保留、无错误 toast、控制台无异常；1600×1000 截图确认提示单行显示。`APP_VERSION` 升至 `0.3.11`，`README.md` 同步更新。

## 2026-12-25 · v0.3.10 — 补全 Sync 实心填充铜皮（Fill），P1 端子下方 GND / +3.3V 两块铜皮完整还原

- **问题**：v0.3.8/v0.3.9 只采集了 `pcb_PrimitivePour`（覆铜边框）+ `pcb_PrimitivePoured`（铺铜填充），漏掉了嘉立创把部分铜皮保存为 `pcb_PrimitiveFill`（实心填充）的图元；`MP4560-DCDC模块_copy` 上 P1 接线端子 1 脚（+3.3V）下方的 `e2694` +3.3V 铜皮、VIN / `$1N813` 等 6 块实心铜皮均未同步，导致 P1 下方少了一块铜皮；同时 v0.3.9 新画的连接器不透明深色外壳进一步遮住了已有铜区。
- **快照采集**（`core/jlc_snapshot.js`）：新增 `eda.pcb_PrimitiveFill.getAll()`（`safe` 包裹，旧版无此 API 时回退空数组），快照输出 `fills[]`（`id / layer / net / fill_mode / line_width / complex_polygon`）、`fills_count`。
- **后端归一化**（`core/board.py`）：`normalize_jlc_raw()` 读取 `raw.fills`，`_normalize_pour_geometry(..., raw_fills=...)` 把每个 Fill 的 `complexPolygon` 用与 Pour 相同的 `_extract_complex_rings` / `_parse_pour_ring` 解析并转成屏幕 mil 坐标，输出 `source: "fill"` 铜区（`fills[0].rings / bounds / area_mm2 / label_at`，`name: "铜皮填充"`），与 Pour 铜区一起计入 `pours_count` 与 `stats.pours`；Pour 铜区补 `source: "pour"` 字段。
- **前端绘制**（`static/app.js` / 少量样式）；Fill 铜区沿用 `_drawPours()` / `pourBlocksOf()` / `renderPourLegend()`，`pourColor()` 顶层 / 底层调色板扩为 10 色，避免 7 块顶层铜区颜色重复；图例标题改为「铺铜 / 铜皮分布」，tooltip 标明「实心填充铜皮 · 填充 id · 网络」，图例说明补「实心为实际铺铜 / 填充铜皮」；连接器 `_drawBody()` 改为极淡透明底色（`rgba(8,20,34,0.12)`）+ 琥珀色外壳 / 内框 / 进线侧条纹，避免不透明底盖住 P1 下方铜皮。
- **实测（`MP4560-DCDC模块_copy`，2 层板）**：嘉立创探针 `pcb_PrimitiveFill.getAll()` 返回 6 个 Fill；同步后铜区由 3 块变为 **9 块（顶层 7 块 + 底层 2 块）**——顶层 GND 铺铜 2 块（e120 961.41 mm²、e123 42.1 mm²）、VIN 填充 3 块（e32 4.27 mm²、e33 4.27 mm²、e2408 25.91 mm²）、`$1N813` 填充 1 块（e2691 31.87 mm²）、`+3.3V` 填充 1 块（e2694 101.26 mm²）；底层 GND 铺铜 1 块（e129 1180.24 mm²）与 VIN 填充 1 块（e2345 104.95 mm²）。点包含校验：P1 1 脚（+3.3V，1749 / 490.50 mil）只落在 e2694 `+3.3V` 铜皮内，2 脚（GND，1749 / 690.50 mil）只落在 e95 `GND` 铺铜内，两铜之间的避让间隙与嘉立创原图截图一致；分析视图 1600×1000 下 P1 上半部显示黄色 +3.3V 铜区、下半部显示红色 GND 铜区，隐藏顶层后仅显示底层 GND + VIN 两块铜区，1366×768 图例高 176px 正常；页面无控制台报错。`APP_VERSION` 升至 `0.3.10`，`README.md` 同步更新。

## 2026-12-25 · v0.3.9 — 同步板图默认进入分析视图；AI 副驾改为正常聊天布局；连接器 / P1 按真实封装外形渲染

- **同步默认分析视图**：`static/app.js` 的 `syncBoard()` 成功后与 `boot()` 初始加载后把 `S.ui.viewMode` 设为 `'analysis'`（不再自动跳到「嘉立创原图」）；`captureNow()` 与手动点击「嘉立创原图」仍保持 capture 行为。点击「同步板图」后按钮立即处于「分析视图」，同步完成仍停留分析视图。
- **AI 副驾聊天布局**：`static/index.html` 把 `#aiMessages` 从输入区下方移到 `.ai-side-tools` 之后、`.ai-composer` 之前，面板顺序变为 标题栏 → 画板约束 → 欢迎卡片 / 对话记录 → 快捷提问 + 输入框；`static/app.css` 的 `.ai-composer` 去掉 `border-bottom`，改为 `border-top` + 顶部阴影固定在底部。1600×1000 实测：标题 61px、画板约束 45px、对话区 714px（欢迎卡片顶 176px）、输入区 122px 贴底；1366×768 实测：对话区 482px、输入区 122px 贴底，页面无纵向滚动。
- **连接器真实包围盒采集**：`core/jlc_snapshot.js` 在输出器件前用 `eda.pcb_Primitive.getPrimitivesBBox([c.primitiveId])` 批量采集每个器件的真实封装包围盒（含旋转 / 丝印 / 焊盘），快照 `components[]` 新增 `bbox`；`core/board.py` 把 `bbox` 经 `tx/ty` 转换为板图坐标下的 `body{cx,cy,w,h}`，只有既无 bbox 又无焊盘时才使用 `_fallback_body`。
- **通孔焊盘混合单位修正**：`core/board.py` 的 `_parse_pad_shape()` 增加 `has_hole` 参数，对嘉立创 V4.1.126 通孔 `ELLIPSE / OVAL` 焊盘如 `["ELLIPSE",2,78.7]`（宽为 mm、高为 mil）按 `w *= 39.3700787` 还原为统一 mil 坐标；SMD `OVAL` 与所有 `RECT` 保持不变。
- **连接器分类与绘制**：`_guess_comp_kind()` 扩充接线端子 / 排针 / 连接器封装与位号关键词（`terminal`、`wj500` / `wj501`、`接线`、`P/J/CN/CON/USB + 数字` 等），安装孔关键词补 `螺丝 / mounting / standoff`；`static/app.js` 的 `compBBox()` 改用 `body.cx/cy` 定位，`_drawBody()` 的连接器分支按真实尺寸绘制外壳、内框与进线侧条纹；检查器副标题、底部检查条与悬浮提示新增「连接器 / 接头」等器件类型标签。
- **实测（MP4560-DCDC模块_copy，2 层板，26 器件 / 67 焊盘）**：live sync 后 `P1`（`CONN-TH_2P-P5.00_WJ500V-5.08-2P`）`kind=connector`，`body` 为 413.561×413.461mil（约 10.5×10.5mm，中心 (1770.269, 589.821)），两个通孔焊盘均为 78.74×78.7mil（约 2mm 圆）；分析视图右侧 P1 显示大型 2P 接线端子外形与两个圆焊盘，点选后检查条显示「顶层 · 连接器 / 接头 · 2 焊盘 · (44.42, 15) mm · 旋转 90°」；页面无控制台报错。`APP_VERSION` 升至 `0.3.9`，`README.md` 同步更新。

## 2026-12-25 · v0.3.8 — 分析视图铺铜 / 分铜区可视化；画板约束只留开关、API 余额回到左侧栏压缩

- **画板约束精简**：AI 副驾顶部 `#aiSideTools` 只保留「画板约束 · 是否启用这个技能：已启用 / 未启用」单行开关，删除 287 篇文档、API 120 类 / 枚举 / 接口等统计、四条规则详情与「用技能审查」入口（`static/app.js` 移除 `skillDocBlockHtml()` 改为 `skillConstraintHtml()`，`static/app.css` 重写 `.skill-constraint-row` / `.skill-toggle.inline`）。
- **API 余额移回左侧栏并压缩**：`renderBoardSide()` 在「当前板图」下方插入 `balanceSideBlockHtml()` 紧凑卡片（总余额、状态徽标、服务商、充值 / 赠金、更新时间、刷新，高约 58px，低余额才展开告警）；AI 副驾顶部不再占位，快捷提问与输入框保持在对话记录上方，1600×1000 下消息区高约 713px、1366×768 下约 481px。
- **铺铜数据采集**：`core/jlc_snapshot.js` 的 `pours` 增加边框 `complex_polygon`（`PrimitivePour.complexPolygon`），新增 `poured` 数组输出 `PrimitivePoured.pourFills[].path` 的真实填充复合多边形；`core/board.py` 新增 `_extract_complex_rings` / `_sample_arc_points` / `_parse_pour_ring` / `_normalize_pour_geometry`，解析 `R/L/ARC/CIRCLE/贝塞尔` 图元，自动识别嘉立创 V4.1.126 的 `pourFills.path` 坐标比边框小 10 倍并统一到板图 mil 坐标，输出每块铜区的 `rings`、`bounds`、`area_mm2`、`label_at`；`pours_count` 改为实际填充块数，`poured_count` 保留对象数。
- **分析视图真实铺铜渲染**：`static/app.js` 新增 `BoardViewer._pourPath()` / `_drawPours()` / `_drawPourLabels()`，在板框底色之后、走线之前用 `Path2D` + `nonzero` 填充实际铜区并保留内部避让孔洞，再描每块铜区（含孔洞）边缘；底层先画、顶层后画，暖色系（红 / 橙 / 粉）表示顶层、蓝色系表示底层，同一层多块铜独立配色并按 1、2 编号；铺铜边框用虚线标出分铜区范围；画布叠加「顶层铜区 1 / 顶层铜区 2 / 底层铜区 1」标签，左上角状态提示与 `#pourLegend` 图例（位于 `static/index.html`，`renderPourLegend()` 渲染）列出每块铜区图层、编号、网络、面积与隐藏状态，并注明「暖色为顶层铜区、蓝色为底层铜区；实心为实际铺铜，留空处为未铺铜 / 避让区；隐藏顶层可单独查看底层」。
- **技能开关连续点击修复**：`toggleSkill()` 不再在 `finally` 中调用 `refreshJlc()`（其 `/api/jlc/status` 会扫描嘉立创会话，曾导致快速二次点击卡在「切换中…」）；切换响应已带回最新 `easyeda_skill` 状态，直接重绘即可。
- **实测（MP4560-DCDC模块_copy，2 层板）**：同步得到顶层 2 块铜区（`e120` GND 961 mm² + `e123` GND 42.1 mm²）与底层 1 块（`e129` GND 1180 mm²）；分析视图正确显示顶层铜区 1 / 2、底层铜区 1 的实心铺铜、避让孔洞与分铜区虚线，隐藏顶层后仅显示底层铜区；图例编号、余额刷新、技能开关启停与连续点击均正常；1600×1000 / 1366×768 布局无控制台报错。`APP_VERSION` 升至 `0.3.8`，`README.md` 同步更新。

## 2026-12-25 · v0.3.7 — 板图工作区布局整理：API 余额与画板约束移入 AI 副驾，默认显示嘉立创原图

- 板图工作区左侧栏精简为「当前板图 / 图层与标记 / 网络 / 提示」，不再放 API 余额与画板约束；把这两块原样移到 **AI 副驾面板顶部**（`static/index.html` 新增 `#aiSideTools`，`static/app.js` 新增 `renderAiTools()`），`renderBoardSide()` / `renderBalance()` / `toggleSkill()` / `refreshJlc()` 重绘目标同步适配，余额刷新、画板约束开关与技能审查继续可用。
- AI 副驾的快捷提问与输入框上移到卡片下方、对话记录上方（`static/index.html` 调整 `.ai-composer` 与 `#aiMessages` 顺序）；卡片区限制最大高度可滚动，快捷提问保持单行横向滚动，输入框在首屏内明显上提，对话记录在下方滚动展示。
- 板图区有嘉立创原图时默认显示「嘉立创原图」（启动加载与同步板图成功后自动进入 capture 模式，画面与嘉立创编辑器一致），仍可手动切回「分析视图」做矢量点选 / 高亮 / 标注；演示板与无原图时保持分析视图。
- 连接中心与技能审查提示文案同步改为「AI 副驾面板」；`APP_VERSION` 升至 `0.3.7`，`README.md` 同步更新。
- 实测：`node --check` 通过；`http://127.0.0.1:8765/#/board` 在 1600×1000 / 1920×1080 下左侧栏无余额与画板约束、AI 副驾顶部展示 API 余额（¥7.01 余额充足）与画板约束卡片、输入框位于对话记录上方、默认选中「嘉立创原图」；切换技能开关、切换分析视图 / 嘉立创原图、刷新余额均正常，控制台无报错。

## 2026-12-25 · v0.3.6 — EasyEDA API Skill 改为纯画板约束技能（移除 Bridge，改为「是否启用这个技能」）

- 明确 EasyEDA API Skill 的唯一用途是**约束 AI 画板与审查**，不负责连接嘉立创EDA：嘉立创连接已由连接中心的 CLI / MCP 完成，不再需要 Node.js、Bridge 进程或 `run-api-gateway.eext` 扩展。
- `core/easyeda_skill.py` 移除 Bridge 探测、Node.js / `ws` 依赖检测、子进程托管与端口逻辑，改为纯本地文档索引、只读检索（`search` / `read`）和启用状态；`status()` 只返回版本、文档规模、`enabled` / `active` 与用途说明，默认启用。
- 板图工作区左侧栏卡片改为「画板约束技能」：去掉 Bridge 状态、启动 / 停止按钮和扩展提示，新增 **「是否启用这个技能」开关**（默认已启用）与 **「用技能审查」** 按钮；四条约束改为命名 / 依据 / 画板 / 审查，全部围绕约束 AI 画板与审查。
- 新增设置项 `skills.easyeda_api.enabled` 并持久化；新增 `POST /api/skills/easyeda/toggle`（`{"enabled": bool}`）取代原 start / stop 接口，`GET /api/skills/easyeda/status` 同步精简。
- `core/ai.py`：启用技能时向系统提示词注入 `EASYEDA_SKILL_PROMPT`（依据文档、命名、坐标单位与代码约束、改板走待确认变更、审查需给板图证据与文档依据）并把 `easyeda_skill` 工具加入请求；停用时不注入约束、不提供该工具（`tools_for_settings`），直接调用会被服务端拒绝（`SKILL_DISABLED`）。
- 实测：`/api/health` 返回 `0.3.6`；旧 `/api/skills/easyeda/start|stop` 已移除；切换开关后 `easyeda_skill.enabled` / 设置文件和板图侧栏 UI 同步更新，且不再探测 49620–49629 端口。

## 2026-12-25 · v0.3.5 — 嘉立创连接合并为 CLI + MCP 一套，Skill 文档约束移入板图侧栏

- 连接中心不再把「嘉立创 CLI 桥接」与「MCP 通道」拆成两条通道：两者本质是同一个 `lceda-pro` 程序（普通模式与 `--mcp http` 模式），合并为一张「嘉立创连接 · CLI + MCP 同一套连接」卡片；MCP 模式状态、PID / 端口、工具清单、启动 / 停止 MCP 模式按钮与受控写入开关全部并入该卡片，页面只保留 `CONNECTOR 01 · JLCEDA` 与 `CONNECTOR 02 · INTELLIGENCE` 两张卡。
- EasyEDA API Skill 的文档规模、四条文档约束（命名规范 / `easyeda_skill` 只读检索 / Bridge 代码必须 `return` 与 `await` 且禁用 Node.js API / 改板必须走待确认受控写入）以及 Bridge 状态与启停控件，从连接中心移到**板图工作区左侧栏**「API 文档约束」卡片（位于「API 余额」下方），新增 `skillDocBlockHtml()` 统一渲染；`toggleSkill()` 与 `refreshJlc()` 在板图视图下自动重绘侧栏，支持边看板图边查约束、启动 / 停止 Bridge 或点「问 AI」。
- 清理连接中心不再使用的 `.channel-*` 样式，新增板图侧栏 `.skill-doc-*` 样式并优化窄视口下标题与「问 AI」按钮不换行；`APP_VERSION` 升至 `0.3.5`。
- 实测：连接中心仅一张嘉立创连接卡片，`/api/health` 返回版本 `0.3.5`；板图侧栏「API 文档约束」卡片显示 287 篇文档与四条约束，点击「启动 Bridge」后侧栏实时显示「Bridge 运行中 · 端口 49620 · PID」并可正常停止。
- 版本说明：`0.3.5` 为 `0.3.4`「连接中心合并」的延续，进一步按「同一套连接」口径合并 CLI / MCP，并把 Skill 文档约束放回使用场景（板图工作区）。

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