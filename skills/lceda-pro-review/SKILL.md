---
name: lceda-pro-review
description: 审查立创EDA专业版（LCEDA Pro / 嘉立创EDA专业版）工程。解析 .epru 文档流与自动备份 zip，还原原理图/PCB 的器件清单与焊盘-网络映射，做电气规则（ERC 类）与原理图-PCB 一致性检查。当用户说"审查/检查/看看我画的原理图或PCB"、提到立创EDA、LCEDA Pro、.epru、.eproj、嘉立创EDA 时触发。仅做读取与审查，不代画。
agent_created: true
---

# 立创EDA专业版工程审查

目标：把立创EDA专业版的工程文件解析成可读数据，做设计审查，并给用户讲清每处问题的原理。**只审查、不改图、不代画。**

## 一、先定位工程文件

配置文件在 `<用户文档目录>/LCEDA-Pro/config.json`（本机被重定向到 `D:\Documents\LCEDA-Pro\config.json`）。关键字段：

- `APP_PROJECT_DIR` —— 本地工程目录列表
- `LIB_DIR` —— 器件库目录
- `ONLINE_BACKUP_DIR` —— **在线工程的自动备份目录（最有用）**
- `TMP_BACKUP_DIR` —— 崩溃恢复目录

在线工程会定时备份成：
```
<ONLINE_BACKUP_DIR>/<项目名>/<项目名>_YYYY-MM-DD-HH-MM-SS.zip
```
zip 内含 `<项目名>.epru`（工程主体）+ `IMAGE/*.webp`（图片资源）。

> 注意：`*.eprj2` 是官方示例工程，不是用户的。工程扩展名是 `.epru`（专业版）/`.json`（标准版），别用 `*.eprj*` 通配去搜 `.eproj`（`eprj*` 匹配不到 `eproj`）。

## 二、.epru 的格式（关键）

纯文本，按行组织的 JSON 流，每行以 `|` 结尾。两种行：

1. **对象索引记录**：`{"type":"ATTR","ticket":4511,"id":"0241efcc1622fdf1"}`
2. **数据行**：紧跟在索引记录后面的一行，**没有 `type` 键**，例如
   `{"x":2547,"y":159,"value":"ee6eb08655e1c1d7","key":"Symbol","parentId":"3ed13305067e7f76",...}`

即：**索引行 + 下一行 = 一个完整对象**。

文档分段：任何含 `docType` 键的行开启一个新文档，直到下一个 `docType` 行。
`docType` 取值：`SCH`（原理图）、`SCH_PAGE`（原理图页）、`PCB`、`FOOTPRINT`、`SYMBOL`、`DEVICE`、`BOARD`、`PANEL`、`CONFIG`。

解析要点：`json.loads` 前要 `strip().rstrip('|')`；一行里可能还有 `||` 分隔的多个对象。

## 三、从数据里能拿到什么

| 需求 | 取法 |
|---|---|
| 器件位号 | `ATTR` 数据行，`key == "Designator"`，`parentId` = 器件实例 id |
| 器件型号 | 库数据行 `{"title":"TPS565201DDCT","attributes":{"Symbol":uuid,"Device":uuid,...}}`，用 ATTR 的 `Device`/`Symbol` 值反查 |
| 器件实例 | SCH_PAGE 内 `{"partId":...,"x":...,"y":...,"rotation":...,"isMirror":...,"attrs":{}}` |
| **焊盘-网络映射** | PCB 文档内 `PAD_NET` 记录：id 形如 `["PAD_NET","器件uuid","焊盘号","元素id"]`，数据行 `{"padNet":"VCC"}`；**`padNet` 为空字符串 = 该焊盘未分配网络** |
| 原理图连线 | `LINE`/`WIRE` 数据行 `{"startX","startY","endX","endY","lineGroup":"<WIRE对象id>"}` |
| 网络名标签 | `ATTR` 数据行 `key == "NET"`（值可能为空，靠连线传递），另有 `key == "Global Net Name"` |
| 器件描述/参数 | ATTR `key == "Description"`、`"LCSC Part Name"`、`"Value"`、`"Tolerance"` 等 |

网络名形如 `$1N23` 的是 EDA 自动命名（说明是未手动命名的内部网络，不是错误但不利于阅读）。

## 四、审查清单（按发现概率排序）

1. **原理图 vs PCB 器件数不一致** —— 高频问题。PCB 少器件 = 变更没同步到 PCB（最常见是功率级/无源件缺失）。
2. **大量焊盘 `padNet` 为空** —— 原理图连线没转过去，或布局布线未开始。
3. **电源/地网络完整性** —— VCC/GND 是否成对出现；去耦电容是否落地。
4. **关键器件外围核对** —— 对照芯片数据手册核算。例：TPS565201 的 FB 基准 VREF = 0.760 V（TI SLVSE71 第 8.2.2.1 节式(2)，注意不是 0.6 V），
   纯电阻分压 `Vout = VREF * (1 + R_top/R_bottom)`；若挂 DAC 注入 FB，则必须看连线后重新推导，不能套纯分压公式。
5. **MCU 特殊引脚** —— BOOT0 上/下拉、NRST 阻容、SWD（SWDIO/SWCLK）是否引出、是否被复用占用。
6. **NC/未用引脚处理** —— 悬空 vs 接地，是否有明确处理。

## 五、环境坑（本机）

- Git Bash 缺 coreutils：`head`/`tail`/`ls`/`dirname` 都不可用，别在管道里用它们。
- 一律用 `C:/Users/Administrator/.workbuddy/binaries/python/versions/3.13.12/python.exe` 跑脚本。
- `python -c "..."` 里传中文容易因编码炸掉，**优先把脚本写成 .py 文件再运行**。

## 六、脚本

`scripts/review_epru.py`：传 zip 或 .epru 路径，输出器件清单 + 座标 + 焊盘-网络表。

```
python review_epru.py "E:/LCEDA-Proonline-projects-backup/移动稳压5V电源/xxx.zip"
```

## 七、连线重建（核心能力：回答"我连的对不对"）

原理图的连接关系不在任何字段里，必须靠**几何计算**推出来：

1. **引脚绝对坐标**
   `绝对坐标 = 器件位置 + R(旋转) · S(镜像) · 符号内引脚坐标`
   已实测验证的旋转约定（图纸 y 轴向上为正）：
   - `rot=0`  → `(cx+px, cy+py)`
   - `rot=90` → `(cx-py, cy+px)`
   - `rot=180`→ `(cx-px, cy-py)`
   - `rot=270`→ `(cx+py, cy-px)`
   - `isMirror=true` 先做 `px = -px` 再旋转
   验证方法：取一个已知器件，算出的引脚坐标应当正好落在某段走线的端点上。

2. **走线连通性**：把每段 LINE 的两个端点作为节点做并查集，端点坐标相同（round 到 2 位）即连通。
   **十字交叉但没有共同端点的不算连通** —— 这是 EDA 的电气规则，也是新手最容易误判的点。

3. **引脚接入网络**：引脚坐标到某段走线的距离 < 0.6 图纸单位，即认为该引脚接在这条网络上
   （支持引脚落在走线中部的 T 型连接）。

4. **网络命名**：
   - `ATTR key='NET'` 的 value，其 `parentId` 指向 WIRE 对象 id
   - 电源符号名映射：`Power-VCC→VCC`、`Ground-GND→GND`、`Power-5V→5V`、`Power-3V3→3V3`
   - 器件用 `ATTR key='Symbol'` 的 value 去 `docname` 里查符号名（**不要用 partId 查**：
     多个电源符号共用同一个 partId `pid8a0e77bacb214e`）

5. **常见坑**
   - `PART` 的 `title` 与 `PIN` 的 `partId` 可能不一致（电源符号就是），
     符号引脚表要用 **PIN 的 partId** 做 key 聚合，不能靠 PART title。
   - 同一 partId 会被多个符号文档共用，引脚要按 `(x,y,rot)` 去重。
   - 页框对象没有有效的 `Symbol` 属性，要跳过，否则会被误判成电源符号。
   - `ATTR` 的 `parentId` 指向**宿主对象**（器件 id / 走线 id / 引脚 id），
     不是 ATTR 自己的 id —— 关联位号时必须用 `parentId`。

## 八、脚本

```
scripts/parse_epru.py    # 基础解析：读 .epru 为 JSON 段序列、按 docType 切分文档
scripts/review_conn.py   # 连线重建 + 控制台报告（可 import 复用 collect(proj)）
scripts/gen_report.py    # 生成 HTML 审查报告
```

```
python scripts/review_conn.py 工创赛 "移动稳压5V电源"
python scripts/gen_report.py
```

`collect(proj)` 返回 `{page_uuid: {ncomp, nline, nets, lone}}`，
`nets[i]['members']` 是引脚清单，`lone` 是未连接引脚。

## 九、汇报口径

- 审查结论要分「确定的问题」「需要看连线才能定论的」「只是提示」三档，不要把推测当结论。
- 必须说明数据来源与备份时间戳 —— 在线备份可能比用户当前云端版本旧，结论要标注时效。
- 每处问题给出：现象 → 为什么错（原理）→ 怎么改 → 该学什么。
- 报连线结论时**一定附上坐标**，让用户能自己回到软件里核对，避免算法误判被当成事实。

## 十、审查要点清单（连线类）

- 未连接引脚：对照器件手册，区分「故意不接(NC)」和「漏接」
- 半截连接的电容：一端接电源/地、另一端悬空 = 等于没装
- 电源类器件（DCDC/LDO）外围：对照数据手册 Typical Application 逐脚核对
  - 自举脚与开关脚之间应当是电容，不是电阻
  - SW 应当接电感，不是接电阻
  - FB 应当接分压电阻中点，不能直连输出
  - VIN 必须有来源
- 晶振：两端必须分别接 MCU 的 OSC_IN / OSC_OUT，并配负载电容
- MCU 特殊脚：BOOT0/BOOT1 上下拉、NRST 阻容、SWD 是否引出
- 去耦电容是否成对出现在每个电源脚附近
