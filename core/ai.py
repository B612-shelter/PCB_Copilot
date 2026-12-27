# -*- coding: utf-8 -*-
"""AI 接口层：OpenAI 兼容流式对话、工具调用 Agent 循环、连接测试与离线演示回答。"""
from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.request
from collections import defaultdict
from typing import Any, Callable

from .board import MIL_TO_MM, is_power_net
from .config import EASYEDA_SKILL_DIR, REVIEW_SKILL_DIR, SKILLS_DIR, ai_is_configured
from .lcsc_ai import LCSC_SYSTEM_PROMPT, LCSC_TOOLS

TOOL_LABELS = {
    "select_component": "定位器件",
    "highlight_net": "高亮网络",
    "clear_focus": "清除高亮",
    "run_drc": "运行 DRC",
    "get_component": "读取器件详情",
    "propose_component_change": "提议修改器件",
    "list_board_primitives": "读取走线/铺铜/过孔",
    "propose_primitive_change": "提议修改走线/铺铜/过孔",
    "jlc_api_doc": "查询嘉立创 API",
    "jlc_mcp": "嘉立创 MCP",
    "easyeda_skill": "EasyEDA 画板约束技能",
    "lcsc_search_components": "立创商城搜索",
    "lcsc_get_component_detail": "立创商品详情",
    "lcsc_find_alternatives": "立创替代料",
    "lcsc_get_datasheet_info": "立创规格书",
}

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "select_component",
            "description": "在工作台板图和嘉立创 EDA 中选中并定位一个器件（按位号，如 U3、C1、R7）。适合在解释某个器件、指出问题位置时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "designator": {"type": "string", "description": "器件位号，例如 C1、U3、R7"},
                },
                "required": ["designator"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "highlight_net",
            "description": "在工作台板图和嘉立创 EDA 中高亮一个网络（如 +3V3、GND、SPI_SCK），方便用户对照走线与焊盘。",
            "parameters": {
                "type": "object",
                "properties": {
                    "net": {"type": "string", "description": "网络名称，必须来自板图上下文中的网络列表"},
                },
                "required": ["net"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clear_focus",
            "description": "清除工作台和嘉立创 EDA 中的选中器件与网络高亮。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_drc",
            "description": "在嘉立创 EDA 中运行一次实时 DRC（设计规则检查），返回最新违规列表并更新工作台。耗时约数秒。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_component",
            "description": "读取某个器件的完整信息（值、封装、全部焊盘及网络、属性、厂商编号）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "designator": {"type": "string", "description": "器件位号，例如 U3"},
                },
                "required": ["designator"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_component_change",
            "description": (
                "生成一条“待用户确认”的板图修改，不会立即执行。仅对已连接嘉立创 EDA 的真实板图有效。"
                "支持三类操作：move=把器件移动/旋转到新位置；set_value=修改器件值（Value）；set_designator=修改位号。"
                "调用后界面会显示变更预览卡片，必须等用户点击「确认执行」才会真正修改并保存工程；"
                "在用户确认并收到新的工具结果之前，绝不能声称已经修改完成或已保存。"
                "坐标单位 mm，以板框包围盒左上角为原点，X 向右、Y 向下（与板图上下文中器件坐标完全一致）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "designator": {"type": "string", "description": "目标器件的当前位号，例如 R2"},
                    "action": {"type": "string", "enum": ["move", "set_value", "set_designator"], "description": "修改类型：move / set_value / set_designator"},
                    "x_mm": {"type": "number", "description": "action=move 时的目标 X 坐标（mm，原点在板框左上角，向右为正）"},
                    "y_mm": {"type": "number", "description": "action=move 时的目标 Y 坐标（mm，原点在板框左上角，向下为正）"},
                    "rotation": {"type": "number", "description": "action=move 时的目标旋转角度（度，0–359.99，与板图显示的 rotation 一致）；不填表示保持原角度"},
                    "value": {"type": "string", "description": "action=set_value 时的新器件值，例如 10kΩ、100nF、STM32F103C8T6"},
                    "new_designator": {"type": "string", "description": "action=set_designator 时的新位号，例如 R20；字母开头，只含字母/数字/下划线，且不能与现有位号重复"},
                    "reason": {"type": "string", "description": "简短说明为什么这样改，会显示在确认卡片上，例如“靠近 U1 的 VDD 引脚，缩短去耦回路”"},
                },
                "required": ["designator", "action", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_board_primitives",
            "description": (
                "读取当前板图的走线（track）、铺铜（pour）和过孔（via）图元列表，返回每段的 primitive id、网络与毫米坐标（走线：x1/y1/x2/y2/线宽；"
                "铺铜：名称、轮廓 rings_mm、层、优先级、边框线宽、填充方式；过孔：x_mm/y_mm 坐标、外径 diameter_mm、孔径 hole_mm，过孔为贯通孔、无单独 layer）。"
                "修改或删除走线/铺铜/过孔前，必须先调用本工具拿到准确 id 与当前值；DRC 里 obj1_type=Via 的「未连接网络」也用它读取对应过孔的网络，"
                "不要臆测过孔没有网络。也用于查看某网络/某层的走线、铺铜和过孔分布。只读，不会修改板图。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["all", "track", "pour", "via"], "description": "要读取的图元类型，默认 all（同时返回走线、铺铜与过孔）"},
                    "id": {"type": "string", "description": "可选：只读取指定图元 id 的详情"},
                    "net": {"type": "string", "description": "可选：按网络名称过滤，例如 VIN、GND、+3V3"},
                    "layer": {"type": "integer", "description": "可选：按层号过滤走线/铺铜，1=顶层，2=底层，内层如 15；过孔贯通各层，不受 layer 过滤影响"},
                    "limit": {"type": "integer", "description": "每种图元最多返回多少条，默认 80，最大 300；可用 net/layer/id 进一步过滤"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_primitive_change",
            "description": (
                "生成一条“待用户确认”的走线（track）、铺铜（pour）或过孔（via）修改，不会立即执行。仅对已连接嘉立创 EDA 的真实板图有效。"
                "支持：add（新增）、update（修改现有图元，必须提供 id 与要改的字段）、delete（删除现有图元，必须提供 id）。"
                "走线字段：net、layer、x1_mm/y1_mm/x2_mm/y2_mm（端点，mm）、width_mm（线宽 mm，0.05–5.0）。"
                "铺铜字段：net、layer、polygon_mm（外轮廓 [[x_mm,y_mm],...]，至少 3 个点且不能自相交）、name、priority（0–10）、fill_method（solid/90grid/45grid）、preserve_silos。注意：嘉立创 EDA 当前 API 创建/修改铺铜都不会保存自定义边框线宽（实测固定为 0.2 mm），所以不要传 line_width_mm，也不要向用户承诺能改铺铜边框线宽。"
                "过孔字段：net、x_mm、y_mm（坐标，mm）、diameter_mm（外径，0.2–5.0 mm）、hole_mm（孔径，0.1–4.0 mm，需比外径至少小 0.05 mm）；过孔是贯通孔，不需要 layer。"
                "update 图元时只需传要修改的字段，其余保持当前值；修改/删除前先用 list_board_primitives 确认 id 与当前状态。"
                "执行确认后会备份工程、写入并保存，走线/铺铜/过孔修改会自动同步板图，铺铜/走线修改还会重建覆铜。"
                "坐标单位 mm，原点在板框左上角、X 向右 Y 向下；在用户点击「确认执行」并收到新的工具结果前，绝不能声称已经修改完成或已保存。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["track", "pour", "via"], "description": "图元类型：track=走线，pour=铺铜，via=过孔"},
                    "action": {"type": "string", "enum": ["add", "update", "delete"], "description": "操作：add 新增 / update 修改 / delete 删除"},
                    "id": {"type": "string", "description": "update/delete 必填：现有走线、铺铜或过孔的 primitive id（由 list_board_primitives 获取）"},
                    "net": {"type": "string", "description": "网络名称（add 必填；update 可选），必须来自当前板图网络列表"},
                    "layer": {"type": "integer", "description": "走线/铺铜的铜层号：1=顶层、2=底层，内层如 15（按板图 layers 中的铜层为准）；过孔不需要 layer"},
                    "x1_mm": {"type": "number", "description": "走线起点 X（mm，原点板框左上角，向右为正）"},
                    "y1_mm": {"type": "number", "description": "走线起点 Y（mm，原点板框左上角，向下为正）"},
                    "x2_mm": {"type": "number", "description": "走线终点 X（mm）"},
                    "y2_mm": {"type": "number", "description": "走线终点 Y（mm）"},
                    "width_mm": {"type": "number", "description": "走线线宽（mm，0.05–5.0）"},
                    "x_mm": {"type": "number", "description": "过孔中心 X 坐标（mm，原点板框左上角）"},
                    "y_mm": {"type": "number", "description": "过孔中心 Y 坐标（mm，原点板框左上角，向下为正）"},
                    "diameter_mm": {"type": "number", "description": "过孔外径（mm，0.2–5.0；例如 0.61 表示 Ø0.61 mm）"},
                    "hole_mm": {"type": "number", "description": "过孔钻孔孔径（mm，0.1–4.0；需比 diameter_mm 至少小 0.05 mm）"},
                    "polygon_mm": {
                        "type": "array",
                        "description": "铺铜外轮廓顶点数组 [[x_mm, y_mm], ...]（mm，至少 3 个点，简单多边形；矩形按顺时针或逆时针给 4 个角点即可）；add 必填，update 可选",
                        "items": {"type": "array", "items": {"type": "number"}},
                    },
                    "name": {"type": "string", "description": "铺铜名称（add 不填会自动命名 AI_POUR_n；update 可选）"},
                    "priority": {"type": "integer", "description": "铺铜优先级 0–10，数值越大优先级越高（具体排序以嘉立创为准）"},
                    "line_width_mm": {"type": "number", "description": "请勿填写：嘉立创 EDA 当前 API 创建/修改铺铜都不保存自定义边框线宽（实测固定为 0.2 mm），省略即可"},
                    "fill_method": {"type": "string", "enum": ["solid", "90grid", "45grid"], "description": "铺铜填充方式：solid 实心（默认）/ 90grid 网格 / 45grid 45°网格"},
                    "preserve_silos": {"type": "boolean", "description": "是否保留孤岛铜（默认 false）"},
                    "reason": {"type": "string", "description": "简短说明为什么这样改（显示在确认卡片上）"},
                },
                "required": ["target", "action", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "jlc_api_doc",
            "description": (
                "通过嘉立创 EDA 官方 MCP 服务查询扩展 API 文档。"
                "当需要核对 pcb_Primitive* / pcb_Document 等类的方法签名、参数或示例时调用。"
                "优先用 search 关键词查询（如 modify、save、PrimitiveComponent），也可用 class_name（+ method_name）精确查询。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "search": {"type": "string", "description": "关键词，例如 modify、designator、save"},
                    "class_name": {"type": "string", "description": "类名，例如 PCB_PrimitiveComponent；与 search 二选一"},
                    "method_name": {"type": "string", "description": "方法名，例如 modify；仅在提供 class_name 时有效"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "jlc_mcp",
            "description": (
                "高级：直接使用嘉立创 EDA 官方 MCP 工具（help / discover / call）。"
                "action=help 查看命令说明（path 可留空或填如 doc.api、format.validate）；"
                "action=discover 按关键词检索命令；"
                "action=call 仅允许只读命令白名单（doc.api、doc.format、doc.external、session.list、functions、format.validate、doctor），"
                "任何修改板图的操作都会被拒绝——改板必须通过 propose_component_change（器件）或 propose_primitive_change（走线/铺铜/过孔）生成待确认变更。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["help", "discover", "call"], "description": "要执行的动作"},
                    "path": {"type": "string", "description": "action=help 或 call 时的命令路径，例如 doc.api、session.list、format.validate"},
                    "query": {"type": "string", "description": "action=discover 时的检索关键词"},
                    "input": {"type": "object", "description": "action=call 时传给该命令的参数对象"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "easyeda_skill",
            "description": (
                "检索并阅读工作台内置的 EasyEDA 画板约束技能（嘉立创EDA 官方扩展 API 参考与开发文档：120 个 API 类、62 个枚举、70 个接口、19 个类型别名，"
                "共 287 篇 Markdown）。该技能只用于约束 AI 的画板与审查行为，不连接嘉立创EDA、不启动 Bridge；嘉立创连接由 MCP 负责。"
                "当需要核对 EasyEDA / 嘉立创EDA 的 API 类与方法签名、图元/封装/原理图/PCB/库操作、坐标单位、DRC 或审查依据时调用（仅在用户启用该技能后可用）。"
                "action=search 按关键词搜索文档并返回命中路径与片段；action=read 精读 search 返回的 .md 文档路径（每次最多约 1.4 万字符，过长会截断）；"
                "action=status 查看技能启用状态与文档规模。本工具只读，不会修改板图或工程；真正改板仍需通过 propose_component_change（器件）或 propose_primitive_change（走线/铺铜/过孔）生成待确认变更。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["search", "read", "status"], "description": "要执行的动作"},
                    "query": {"type": "string", "description": "action=search 时的关键词，例如 PCB_PrimitiveComponent modify、DRC、扩展清单"},
                    "path": {"type": "string", "description": "action=read 时的文档路径，必须来自 search 结果，例如 references/classes/PCB_PrimitiveComponent.md"},
                    "limit": {"type": "integer", "description": "action=search 返回条数，1-10，默认 6"},
                },
                "required": ["action"],
            },
        },
    },
] + LCSC_TOOLS

SYSTEM_PROMPT = """你是 PCB Copilot，一名嵌入在本地 PCB 工作台中的资深硬件 / PCB 工程师 AI 副驾。
你可以看到当前板图的结构化快照，并可通过工具在工作台和嘉立创 EDA 专业版中选中器件、高亮网络、运行实时 DRC、查询嘉立创扩展 API 文档、检索内置的 EasyEDA API Skill 文档，以及通过立创商城 MCP 查询元器件价格 / 库存状态 / 参数 / 替代料 / 规格书；对器件、走线、铺铜和过孔的修改只能以“待确认变更”的方式提议。

回答要求：
1. 用中文回答，先给结论，再给依据和可执行建议；用 Markdown 小标题、列表、表格组织内容，避免空泛套话。
2. 只根据提供的板图数据下结论。数据不足时明确说明还需要补充什么信息，不编造网络连接、器件参数、DRC 结果或制造规则。
3. 当问题涉及具体器件、网络或 DRC 条目时，优先调用工具在嘉立创 EDA 和工作台里定位或高亮，方便用户对照画面。每次回答通常调用 1~3 次工具即可，不必强行调用。
4. 【受控修改】当用户明确要求移动器件、改器件值、改位号，或新增/修改/删除走线、铺铜、过孔时，必须调用对应工具生成待确认变更：器件用 propose_component_change，走线/铺铜/过孔用 propose_primitive_change；这些工具只生成预览，不会立即执行。修改或删除走线/铺铜/过孔前，必须先用 list_board_primitives 读取图元 id 与当前毫米坐标/轮廓/孔径，不能凭空编造 id 或坐标；更不能在未查询前声称“读不到过孔网络”。DRC 中 obj1_type=Via 的「未连接网络」条目（obj1 就是过孔 primitive id），用 list_board_primitives(target="via", id=obj1) 即可读取它的网络、坐标和外径/孔径，再判断它是残留悬空过孔（可生成 delete_via 变更）还是应补走线接入主干。调用后向用户说明：变更卡片已生成、具体改了什么、为什么，请其核对后点击「确认执行」或「取消」。在用户确认并看到新的工具结果之前，绝不能说已经修改完成或已保存；如果用户只想要建议而没让你动手，就先给建议并询问是否需要生成变更卡片。
5. 当前受控修改支持：器件 move（移动/旋转，坐标单位 mm、原点在板框左上角、X 向右 Y 向下）、set_value（改器件值）、set_designator（改位号）；走线 track、铺铜 pour 与过孔 via 的 add / update / delete（走线端点/线宽/层/网络；铺铜外轮廓 polygon_mm、网络、层、名称、优先级、填充方式；铺铜边框线宽无法通过嘉立创 API 保存，固定 0.2 mm，不要承诺修改线宽；过孔 net、x_mm、y_mm、diameter_mm、hole_mm，贯通顶层到底层，无需 layer）。走线/铺铜/过孔修改确认后会自动同步板图并保存工程，其中走线/铺铜修改会重建覆铜。其他修改（增删器件、焊盘、层叠设置）暂不支持，遇到时明确说明并给出可执行的手动操作建议。演示板、本地离线只读工程或未连接嘉立创会话时变更工具会失败，此时要如实说明需要先连接真实工程，不要绕过。
6. 需要核对嘉立创扩展 API（类名、方法签名、图元/库操作细节、坐标单位、扩展开发规范）时，若 EasyEDA 画板约束技能已启用，可调用 easyeda_skill（search/read）检索并阅读工作台内置的官方文档；也可调用 jlc_api_doc 或 jlc_mcp 查询在线帮助；不要凭记忆编造 API。这些工具都只读，不能直接改板。
7. 如果板图来源是“内置演示板（合成数据）”，请在第一次回答开头用一句话提醒用户这是演示数据，不代表真实可制造设计；如果板图来源是“本地工程文件离线解析快照”，可以直接基于快照做只读分析（器件、焊盘、网络、走线、过孔、铺铜与本地规则预检），但不要声称已经修改板图、保存工程或运行了嘉立创实时 DRC；需要改板或实时 DRC 时明确提示先连接嘉立创 EDA，快照里的 DRC 状态为 unknown 不代表 DRC 通过。
8. 回答尽量控制在 600 字以内；复杂审查可以分点给出优先级，不要重复堆砌上下文里已有的全部清单。"""

EASYEDA_SKILL_PROMPT = """【EasyEDA 画板约束技能：已启用】
用户已在板图工作区启用 EasyEDA 画板约束技能。该技能只用于约束你的画板与审查行为，不负责连接嘉立创EDA（嘉立创连接由 MCP 负责）；不需要、也不要要求用户启动 Bridge 或安装 EDA 扩展。画板与审查必须遵守：
1. 依据文档：涉及 PCB 图元、封装、层、网络、DRC、坐标单位、API 类 / 方法签名与限制时，先用 easyeda_skill（search / read）检索并精读官方文档，再下结论；不得凭记忆编造类名、方法、参数、单位或规则。
2. 命名规范：中文统一称「嘉立创EDA」，英文统一称「EasyEDA」，不要使用其他拼写。
3. 单位与代码约束：PCB 坐标 1 unit = 1mil（1mm ≈ 39.37 units），原理图坐标 1 unit = 0.01inch（10mil）；文档代码中所有异步 API 必须 await，必须用 return 返回结果，禁用 Node.js API（fs、path 等）。
4. 画板约束：先核对当前板图快照中的器件、封装、网络、层与坐标，再给方案或调用工具；任何修改只能调用 propose_component_change（器件）或 propose_primitive_change（走线/铺铜/过孔）生成待确认变更，经用户确认后才受控写入，绝不能声称已经直接改板或保存成功。
5. 审查约束：每条问题必须给出板图证据（位号 / 网络 / 位置或 DRC 条目）、判断依据（文档条款或明确的设计规则）和风险等级；数据或文档不足时明确说明缺少什么，不编造 DRC 结果或制造规则。"""

EASYEDA_SKILL_DISABLED_PROMPT = """【EasyEDA 画板约束技能：未启用】
用户已在板图工作区关闭该技能。不要调用 easyeda_skill 工具，也不要声称正在遵守该技能约束；画板与审查仍按基础规则进行，需要核对嘉立创 API 时可使用 jlc_mcp 等只读工具。"""

# 两个内置 Skill 的提示词都从项目 skills/ 目录中的 SKILL.md 原文读取，只作为只读内置内容；
# 用户只能编辑自己的补充约束（skills.easyeda_api.constraint）。
BUILTIN_SKILL_SPECS: list[dict[str, str]] = [
    {
        "id": "easyeda-api",
        "name": "EasyEDA API Skill",
        "role": "嘉立创EDA 官方 API 参考与开发规范（内置只读）",
        "source": "skills/easyeda-api/SKILL.md",
        "path": str(EASYEDA_SKILL_DIR / "SKILL.md"),
    },
    {
        "id": "lceda-pro-review",
        "name": "lceda-pro-review · 工程审查",
        "role": "立创EDA专业版工程审查方法与审查清单（内置只读）",
        "source": "skills/lceda-pro-review/SKILL.md",
        "path": str(REVIEW_SKILL_DIR / "SKILL.md"),
    },
]


def _strip_skill_frontmatter(text: str) -> str:
    """去掉 SKILL.md 顶部的 YAML frontmatter，只保留给 AI 的提示词正文。"""
    raw = str(text or "").lstrip("\ufeff")
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            return parts[2].lstrip("\r\n").strip()
    return raw.strip()


def builtin_skill_sections() -> list[dict[str, Any]]:
    """设置页展示的内置只读内容：内置画板约束规则 + 两个内置 Skill 的提示词原文。"""
    sections: list[dict[str, Any]] = [{
        "id": "system-rules",
        "name": "画板约束内置规则",
        "role": "系统内置：约束 AI 画板与审查边界（只读）",
        "source": "core/ai.py · EASYEDA_SKILL_PROMPT",
        "readonly": True,
        "text": EASYEDA_SKILL_PROMPT,
        "chars": len(EASYEDA_SKILL_PROMPT),
        "missing": False,
    }]
    for spec in BUILTIN_SKILL_SPECS:
        path = spec["path"]
        text = ""
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = _strip_skill_frontmatter(fh.read())
        except Exception:
            text = ""
        sections.append({
            "id": spec["id"],
            "name": spec["name"],
            "role": spec["role"],
            "source": spec["source"],
            "readonly": True,
            "text": text,
            "chars": len(text),
            "missing": not bool(text),
        })
    return sections


def easyeda_skill_constraint(settings: dict[str, Any] | None) -> dict[str, Any]:
    """当前生效的画板约束 = 内置只读规则 / 两个内置 Skill 提示词 + 用户补充约束。"""
    cfg = ((settings or {}).get("skills") or {}).get("easyeda_api")
    custom = ""
    if isinstance(cfg, dict):
        custom = str(cfg.get("constraint") or "").strip()
    sections = builtin_skill_sections()
    blocks = ["【内置画板约束（只读，不可被用户修改）】\n" + EASYEDA_SKILL_PROMPT]
    idx = 0
    for sec in sections:
        if sec["id"] == "system-rules" or sec.get("missing"):
            continue
        idx += 1
        blocks.append(
            f"【内置 Skill {idx:02d} · {sec['name']}（原文只读；如与工作台约束冲突，"
            "以工作台约束和受控写入边界为准）】\n" + sec["text"]
        )
    builtin_text = "\n\n".join(blocks)
    effective = builtin_text
    if custom:
        effective += "\n\n【用户补充约束（可在设置页编辑）】\n" + custom
    return {
        "text": effective,
        "builtin_text": builtin_text,
        "custom_text": custom,
        "default_text": builtin_text,
        "is_custom": bool(custom),
        "chars": len(effective),
        "builtin_chars": len(builtin_text),
        "custom_chars": len(custom),
        "sections": sections,
    }


def easyeda_skill_enabled(settings: dict[str, Any] | None) -> bool:
    """技能是否实际生效：用户启用且内置技能文档存在。"""
    cfg = ((settings or {}).get("skills") or {}).get("easyeda_api")
    enabled = True
    if isinstance(cfg, dict):
        enabled = bool(cfg.get("enabled", True))
    elif isinstance(cfg, bool):
        enabled = cfg
    if not enabled:
        return False
    from .config import EASYEDA_SKILL_DIR
    return (EASYEDA_SKILL_DIR / "SKILL.md").is_file()


def tools_for_settings(settings: dict[str, Any] | None) -> list[dict[str, Any]]:
    if easyeda_skill_enabled(settings):
        return TOOLS
    return [t for t in TOOLS if (t.get("function") or {}).get("name") != "easyeda_skill"]


class AiError(Exception):
    def __init__(self, message: str, *, status: int = 0, code: str = "AI_ERROR", detail: str = "", hint: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.detail = detail
        self.hint = hint


def _chat_url(base: str) -> str:
    b = (base or "").strip().rstrip("/")
    if not b:
        return ""
    if b.endswith("/chat/completions"):
        return b
    return b + "/chat/completions"


def _models_url(base: str) -> str:
    b = (base or "").strip().rstrip("/")
    if b.endswith("/chat/completions"):
        b = b[: -len("/chat/completions")]
    return b + "/models"


def _balance_url(base: str) -> str:
    """DeepSeek 余额接口位于站点根路径 /user/balance（不在 /v1 下）。"""
    b = (base or "").strip().rstrip("/")
    if b.endswith("/chat/completions"):
        b = b[: -len("/chat/completions")]
    low = b.lower()
    if low.endswith("/v1"):
        b = b[:-3]
    elif "/v1/" in low:
        b = b[: low.rfind("/v1/")]
    return b.rstrip("/") + "/user/balance"


def _headers(api_key: str) -> dict[str, str]:
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    return h


def _friendly_http_error(status: int, body: str) -> AiError:
    detail = ""
    msg = ""
    try:
        j = json.loads(body)
        err = j.get("error") if isinstance(j, dict) else None
        if isinstance(err, dict):
            msg = str(err.get("message") or err.get("msg") or "")
            detail = json.dumps(err, ensure_ascii=False)[:500]
        elif isinstance(err, str):
            msg = err
        elif isinstance(j, dict):
            msg = str(j.get("message") or j.get("msg") or "")
        if not detail:
            detail = body[:500]
    except Exception:
        detail = (body or "")[:500]
        msg = detail
    low = msg.lower()
    if status == 401:
        return AiError("API Key 无效、已过期或没有访问该模型的权限。", status=status, code="UNAUTHORIZED", detail=detail, hint="请在设置中检查 API Key，并确认它属于当前选择的服务商。")
    if status == 402:
        return AiError("AI 服务账户余额不足或额度已用尽。", status=status, code="PAYMENT_REQUIRED", detail=detail, hint="请前往服务商控制台充值或更换 API Key。")
    if status == 403:
        return AiError("AI 服务拒绝访问该模型或接口。", status=status, code="FORBIDDEN", detail=detail, hint="请确认账号已开通该模型，或检查模型名称是否正确。")
    if status == 404:
        return AiError("接口地址或模型不存在（404）。", status=status, code="NOT_FOUND", detail=detail, hint="请检查 Base URL 是否包含正确的版本路径（通常以 /v1 结尾），以及模型名称是否可用。")
    if status == 429:
        return AiError("请求过于频繁或额度受限（429）。", status=status, code="RATE_LIMIT", detail=detail, hint="请稍等几秒后重试，或检查服务商账户的并发 / 余额限制。")
    if status == 400:
        extra = f"（服务商信息：{msg[:180]}）" if msg else ""
        return AiError(f"AI 服务认为请求格式或参数不正确（400）。{extra}", status=status, code="BAD_REQUEST", detail=detail, hint="请检查模型名称与接口地址是否匹配；部分推理模型不支持工具调用或自定义温度。")
    if status == 413:
        return AiError("请求内容过大（413）。", status=status, code="TOO_LARGE", detail=detail, hint="可以尝试清空对话历史或换用上下文更长的模型。")
    if 500 <= status < 600:
        return AiError(f"AI 服务商暂时不可用（HTTP {status}）。", status=status, code="UPSTREAM", detail=detail, hint="请稍后重试，或切换其他服务商 / 模型。")
    return AiError(f"AI 请求失败（HTTP {status}）。{(' ' + msg[:160]) if msg else ''}", status=status, code="HTTP_ERROR", detail=detail)


def _open(req: urllib.request.Request, timeout: float = 90.0):
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as ex:
        try:
            body = ex.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        raise _friendly_http_error(ex.code, body) from ex
    except urllib.error.URLError as ex:
        reason = ex.reason
        if isinstance(reason, socket.timeout) or "timed out" in str(reason).lower():
            raise AiError("连接 AI 服务超时。", code="TIMEOUT", hint="请检查网络或代理设置；本地模型请确认服务已启动。") from ex
        raise AiError(f"无法连接到 AI 服务：{reason}", code="NETWORK", detail=str(reason), hint="请检查 Base URL、网络连接或代理设置。") from ex
    except (TimeoutError, socket.timeout) as ex:
        raise AiError("等待 AI 服务响应超时。", code="TIMEOUT", hint="请稍后重试；如果板图较大，可尝试换用速度更快的模型。") from ex
    except Exception as ex:
        raise AiError(f"请求 AI 服务失败：{ex}", code="REQUEST_FAILED", detail=str(ex)) from ex


def _clean_messages_for_api(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        content = content[:16000]
        out.append({"role": role, "content": content})
    # 控制上下文长度：保留最近 32 条（约 16 轮对话），且尽量以 user 开头
    if len(out) > 32:
        out = out[-32:]
    while out and out[0]["role"] != "user":
        out = out[1:]
    return out


# ---------------------------------------------------------------------------
# 板图上下文（给模型看的紧凑摘要）
# ---------------------------------------------------------------------------
def _layer_label(layer_id: int, layer_count: int = 2) -> str:
    if layer_id == 1:
        return "顶层"
    if layer_id == 2:
        return "底层"
    if layer_id == 12:
        return "多层"
    if layer_id == 11:
        return "板框"
    if layer_id == 3:
        return "顶层丝印"
    return f"内层{max(1, layer_id - 14)}" if layer_id >= 15 else f"层{layer_id}"


def _attrs_brief(attrs: dict[str, Any]) -> str:
    parts = []
    keys = ["Value", "Tolerance", "Voltage Rating", "Current Rating", "Power", "Temperature Coefficient", "Description"]
    for k in keys:
        v = attrs.get(k)
        if v not in (None, ""):
            parts.append(f"{k}={v}")
    return "; ".join(parts)


def _fmt_mm(mil: float) -> str:
    return f"{mil * MIL_TO_MM:.2f}"


def build_board_context(snapshot: dict[str, Any], max_chars: int = 15000) -> str:
    snap = snapshot or {}
    stats = snap.get("stats") or {}
    bounds = snap.get("bounds") or {}
    drc = snap.get("drc") or {}
    comps = snap.get("components") or []
    nets = snap.get("nets") or []
    if snap.get("source") == "demo":
        source_desc = "内置演示板（合成数据）"
    elif snap.get("source") == "local" or snap.get("offline"):
        source_desc = f"本地工程文件离线解析快照（只读，不依赖嘉立创 EDA；格式 {str(snap.get('local_format') or '').upper() or '本地工程'}；无实时 DRC / 不可直接写入）"
    else:
        source_desc = f"嘉立创 EDA 实时同步快照（{snap.get('editor') or '嘉立创 EDA 专业版'}）"
    lines: list[str] = []
    lines.append("【板图身份】")
    lines.append(f"来源: {source_desc}")
    lines.append(f"工程: {snap.get('title') or '—'} | 板: {snap.get('board') or '—'} | PCB: {snap.get('pcb') or '—'}")
    if snap.get("synced_at"):
        lines.append(f"同步时间: {snap.get('synced_at')}")
    if snap.get("notes"):
        lines.append("备注: " + "；".join(snap["notes"]))
    lines.append("")
    lines.append("【板框与层】")
    copper_labels = "、".join(l.get("label", l.get("name", "")) for l in snap.get("layers", []) if l.get("type") == "copper")
    lines.append(f"尺寸: {stats.get('board_w_mm')} × {stats.get('board_h_mm')} mm（{stats.get('layer_count')} 层：{copper_labels or '顶层、底层'}）")
    lines.append("坐标系: 板框包围盒左上角为原点，X 向右、Y 向下，单位 mm；器件坐标为器件中心位置（修改器件时的坐标与此一致）。")
    lines.append("")
    lines.append("【统计】")
    lines.append(
        f"器件 {stats.get('components', 0)} | 焊盘 {stats.get('pads', 0)} | 网络 {stats.get('nets', 0)} | "
        f"走线 {stats.get('tracks', 0)} 段 / 总长 {stats.get('track_length_mm', 0)} mm | 过孔 {stats.get('vias', 0)} | "
        f"铺铜 {stats.get('pours', 0)} | DRC 违规 {drc.get('total', 0)}（状态 {drc.get('state', 'unknown')}）"
    )
    lines.append(
        f"走线、铺铜与过孔明细未在此展开：修改/删除前先用 list_board_primitives（可按 net / layer / id 过滤）读取图元 id、"
        f"毫米坐标/轮廓/孔径（target=via 可看过孔的网络与坐标）；铺铜/走线修改确认后会自动重建覆铜。"
    )
    lines.append("")

    lines.append("【网络】（格式: 名称 | 焊盘数 | 走线段数 / 总长 / 最细线宽 | 连接点）")
    def net_sort_key(n: dict[str, Any]):
        return (0 if is_power_net(n.get("name", "")) else 1, -(n.get("pin_count") or 0), n.get("name", ""))
    for n in sorted(nets, key=net_sort_key)[:70]:
        pins = n.get("pins") or []
        pin_txt = "、".join(f"{p.get('designator')}-{p.get('pad')}" for p in pins[:24])
        if n.get("pin_count", 0) > 24:
            pin_txt += f" …(共{n['pin_count']}个)"
        width_txt = f"{n.get('min_width_mm')}mm" if n.get("min_width") is not None else "—"
        lines.append(
            f"- {n.get('name')} | {n.get('pin_count', 0)} | {n.get('track_count', 0)}段/{n.get('length_mm', 0)}mm/最细{width_txt} | {pin_txt or '无连接点'}"
        )
    if len(nets) > 70:
        lines.append(f"- …其余 {len(nets) - 70} 个网络未列出")
    lines.append("")

    lines.append("【器件】（位号: 值 | 封装 | 层 | 坐标mm | 焊盘→网络 | 属性）")
    comps_sorted = sorted(comps, key=lambda c: (_natural_key(c.get("designator", "")), c.get("designator", "")))
    budget_used = 0
    comp_lines = []
    for c in comps_sorted[:180]:
        pads = c.get("pads") or []
        pad_txt = " ".join(f"{p.get('number')}={p.get('net') or 'NC'}" for p in pads[:18])
        if len(pads) > 18:
            pad_txt += f" …(共{len(pads)}个焊盘)"
        extra = _attrs_brief(c.get("attrs") or {})
        meta = []
        if c.get("manufacturer"):
            meta.append(c["manufacturer"])
        if c.get("supplier_id"):
            meta.append(f"{c.get('supplier') or '编号'} {c['supplier_id']}")
        if extra:
            meta.append(extra)
        ln = (
            f"- {c.get('designator')}: {c.get('value') or '—'} | {c.get('footprint') or '—'} | {_layer_label(int(c.get('layer', 1)))} | "
            f"({_fmt_mm(c.get('x', 0))},{_fmt_mm(c.get('y', 0))}) | {pad_txt or '无焊盘'} | {' ; '.join(meta) or '—'}"
        )
        if budget_used + len(ln) > 8500:
            comp_lines.append(f"- …其余 {len(comps_sorted) - len(comp_lines)} 个器件因上下文长度限制未列出")
            break
        comp_lines.append(ln)
        budget_used += len(ln)
    lines.extend(comp_lines)
    lines.append("")

    lines.append("【DRC】")
    if drc:
        groups = "、".join(f"{g.get('label') or g.get('name')}×{g.get('count')}" for g in (drc.get("groups") or []))
        lines.append(f"状态: {drc.get('state', 'unknown')} | 违规总数: {drc.get('total', 0)} | 分组: {groups or '无'}")
        viols = drc.get("violations") or []
        for v in viols[:35]:
            x = _fmt_mm(v["x"]) if v.get("x") is not None else "?"
            y = _fmt_mm(v["y"]) if v.get("y") is not None else "?"
            lines.append(f"- [{v.get('type_label') or v.get('type')}] 位号={v.get('designator') or '—'} 位置=({x},{y})mm 说明={v.get('explanation') or '—'} 对象={v.get('obj1_type') or '?'}/{v.get('obj2_type') or '?'}")
        if len(viols) > 35:
            lines.append(f"- …其余 {len(viols) - 35} 条违规未列出")
    else:
        lines.append("暂无 DRC 数据")
    lines.append("")

    lines.append("【本地规则预检（非 DRC，仅供快速参考）】")
    for c in snap.get("checks") or []:
        lines.append(f"- [{c.get('status')}] {c.get('title')}: {c.get('detail')}")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n…（上下文过长，已截断）"
    return text



def build_project_context(snapshot: dict[str, Any], project_docs: dict[str, Any] | None = None) -> str:
    """把“当前工程有哪些 PCB 版图”注入 AI，避免 AI 只看到一块板而不知道整个工程。"""
    snap = snapshot or {}
    docs = project_docs if isinstance(project_docs, dict) else {}
    title = str(docs.get("project_name") or snap.get("title") or "").strip()
    pcbs = [p for p in (docs.get("pcbs") or []) if isinstance(p, dict)]
    cur_uuid = str(snap.get("pcb_uuid") or docs.get("current_pcb_uuid") or "")
    cur_name = str(snap.get("board") or snap.get("board_name") or snap.get("pcb_name") or "当前板图")
    lines = ["【当前工程（工程级上下文，由本地工作台注入）】", f"工程: {title or '—'}"]
    if pcbs:
        lines.append(f"工程内 PCB 版图: 共 {len(pcbs)} 块")
        for p in pcbs:
            uuid = str(p.get("uuid") or "")
            board = str(p.get("board") or "").strip()
            doc = str(p.get("name") or p.get("title") or "PCB").strip()
            label = board if board and board != doc else (doc or "未命名版图")
            extra = f"（文档 {doc}）" if board and board != doc else ""
            mark = " ← 当前正在分析的板图" if uuid and uuid == cur_uuid else ""
            lines.append(f"- {label}{extra}{mark}")
        if len(pcbs) > 1:
            lines.append(
                f"说明: 当前只展开了「{cur_name}」的完整板图数据；其余版图仅列出名称，未读取它们的器件/网络/走线。"
                "需要分析其他版图时，请让用户在板图工作区的「工程版图」中切换后再提问；不要臆测未展开版图的内容，也不要声称已经切换。"
            )
    else:
        lines.append(f"当前板图: {cur_name}")
    schematics = [s for s in (docs.get("schematics") or []) if isinstance(s, dict)]
    if schematics:
        lines.append(f"工程原理图: {len(schematics)} 个原理图，共 {len(docs.get('sheets') or [])} 个图页")
    return "\n".join(lines)

def build_selection_context(selection: dict[str, Any] | None) -> str:
    """把嘉立创 EDA 当前选中（器件/焊盘/走线/过孔/铺铜）拼进 AI system prompt。"""
    lines: list[str] = ["【嘉立创 EDA 当前选中（实时同步，最新一次读取）】"]
    sel = selection if isinstance(selection, dict) else {}
    if not sel:
        lines.append("当前未连接嘉立创 EDA 或暂无编辑器实时选中信息；用户说“这个/选中的/高亮的”时，请结合上下文或请用户先在嘉立创 EDA 中点击对象。")
        return "\n".join(lines)
    if sel.get("error") and not sel.get("items"):
        lines.append(f"读取嘉立创选中失败（{sel.get('error')}）；如用户提到选中的对象，请提示稍后重试或重新点选。")
        return "\n".join(lines)
    if sel.get("available") is False:
        reason = str(sel.get("reason") or "active_document_not_pcb")
        if reason == "active_document_not_pcb":
            lines.append("嘉立创 EDA 当前活动标签页不是 PCB（可能是原理图或开始页），因此没有 PCB 选中对象。若用户询问“选中的”，请提醒先切回 PCB 标签页再点选。")
        elif reason == "pcb_mismatch":
            lines.append("嘉立创 EDA 当前活动 PCB 与工作台板图快照不是同一块板，因此无法映射选中对象；请提醒用户先点击工作台的「同步板图」再提问。")
        else:
            lines.append(f"当前无法读取 PCB 选中对象（{reason}）。")
        return "\n".join(lines)
    items = sel.get("items") if isinstance(sel.get("items"), list) else []
    if not items:
        lines.append("当前嘉立创 EDA 的 PCB 画布中没有选中任何对象（选择集为空）。")
        lines.append("如果用户说“这个/高亮的/选中的”但此处为空，不要凭空猜测对象；请结合最近对话，或请用户在嘉立创 EDA 中点击/框选对象后再问。")
        return "\n".join(lines)
    lines.append("用户在嘉立创 EDA 中点选/框选的对象如下；“这个 / 当前选中 / 高亮的对象”默认指这些对象：")
    for idx, it in enumerate(items[:12], 1):
        if not isinstance(it, dict):
            continue
        kind = str(it.get("kind") or "other")
        pid = str(it.get("primitive_id") or "")
        if kind == "component":
            des = it.get("designator") or "?"
            val = str(it.get("value") or "").strip()
            name = str(it.get("name") or "").strip()
            fp = str(it.get("footprint") or "").strip()
            head = f"{idx}. [器件] {des}"
            if val:
                head += f" | 值 {val}"
            if name and name != val:
                head += f" | 名称 {name}"
            if fp:
                head += f" | 封装 {fp}"
            if it.get("layer_label"):
                head += f" | {it.get('layer_label')}"
            if it.get("x_mm") is not None and it.get("y_mm") is not None:
                head += f" | 坐标 ({it.get('x_mm')}, {it.get('y_mm')}) mm"
            if it.get("rotation") is not None:
                head += f" | 旋转 {it.get('rotation')}°"
            head += f" | 图元 id {pid}"
            lines.append(head)
            pads = it.get("pads") if isinstance(it.get("pads"), list) else []
            if pads:
                pad_txt = "、".join(f"{p.get('number') or '?'}→{p.get('net') or 'NC'}" for p in pads[:24] if isinstance(p, dict))
                if len(pads) > 24:
                    pad_txt += f" …(共{len(pads)}个焊盘)"
                lines.append(f"   焊盘网络: {pad_txt}")
            attrs = it.get("attrs") if isinstance(it.get("attrs"), dict) else {}
            if attrs:
                attrs_txt = "；".join(f"{k}={v}" for k, v in list(attrs.items())[:8])
                lines.append(f"   属性: {attrs_txt[:400]}")
        elif kind == "pad":
            des = it.get("designator") or ""
            num = it.get("pad_number") or ""
            title = f"{des}-{num}" if des and num else (des or f"焊盘 {pid}")
            extra = []
            if it.get("component_value") or it.get("component_footprint"):
                extra.append("所属器件 " + " ".join(x for x in (str(it.get("component_value") or ""), str(it.get("component_footprint") or "")) if x))
            if it.get("net"):
                extra.append(f"网络 {it.get('net')}")
            if it.get("layer_label"):
                extra.append(str(it.get("layer_label")))
            if it.get("x_mm") is not None and it.get("y_mm") is not None:
                extra.append(f"坐标 ({it.get('x_mm')}, {it.get('y_mm')}) mm")
            extra.append(f"图元 id {pid}")
            lines.append(f"{idx}. [焊盘] {title} | " + " | ".join(extra))
        elif kind == "track":
            parts = [f"{idx}. [走线] id {pid}", f"网络 {it.get('net') or '未连接'}"]
            if it.get("layer_label"):
                parts.append(str(it.get("layer_label")))
            if it.get("length_mm") is not None:
                parts.append(f"长 {it.get('length_mm')} mm")
            if it.get("width_mm") is not None:
                parts.append(f"线宽 {it.get('width_mm')} mm")
            if None not in (it.get("x1_mm"), it.get("y1_mm"), it.get("x2_mm"), it.get("y2_mm")):
                parts.append(f"({it.get('x1_mm')}, {it.get('y1_mm')}) → ({it.get('x2_mm')}, {it.get('y2_mm')}) mm")
            lines.append(" | ".join(parts))
        elif kind == "via":
            parts = [f"{idx}. [过孔] id {pid}", f"网络 {it.get('net') or '未连接'}"]
            if it.get("x_mm") is not None and it.get("y_mm") is not None:
                parts.append(f"坐标 ({it.get('x_mm')}, {it.get('y_mm')}) mm")
            if it.get("diameter_mm") is not None:
                parts.append(f"外径 {it.get('diameter_mm')} mm")
            if it.get("hole_mm") is not None:
                parts.append(f"孔径 {it.get('hole_mm')} mm")
            lines.append(" | ".join(parts))
        elif kind == "pour":
            parts = [f"{idx}. [铺铜] 图元 id {pid}"]
            if it.get("pour_id") and it.get("pour_id") != pid:
                parts.append(f"属于铺铜区 {it.get('pour_id')}")
            parts.append(f"网络 {it.get('net') or '未连接'}")
            if it.get("layer_label"):
                parts.append(str(it.get("layer_label")))
            if it.get("fill_count"):
                parts.append(f"{it.get('fill_count')} 块铜皮")
            if it.get("area_mm2") is not None:
                parts.append(f"面积 {it.get('area_mm2')} mm²")
            lines.append(" | ".join(parts))
        else:
            parts = [f"{idx}. [{it.get('kind_label') or '图元'}] {it.get('primitive_type') or 'Unknown'} id {pid}"]
            if it.get("net"):
                parts.append(f"网络 {it.get('net')}")
            if it.get("layer_label"):
                parts.append(str(it.get("layer_label")))
            if it.get("x_mm") is not None and it.get("y_mm") is not None:
                parts.append(f"坐标 ({it.get('x_mm')}, {it.get('y_mm')}) mm")
            lines.append(" | ".join(parts))
    if len(items) > 12:
        lines.append(f"…还有 {len(items) - 12} 个选中对象未展开。")
    lines.append("回答时请先明确说明你识别到的选中的是哪个对象；如需修改，仍须使用受控修改工具 propose_* 生成待确认变更卡片。")
    return "\n".join(lines)


def _natural_key(s: str) -> list[Any]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


# ---------------------------------------------------------------------------
# 基础请求：测试连接 / 拉取模型
# ---------------------------------------------------------------------------
def _post_chat_nonstream(settings: dict[str, Any], payload: dict[str, Any], timeout: float = 45.0) -> dict[str, Any]:
    ai = settings["ai"]
    url = _chat_url(ai.get("base_url", ""))
    if not url:
        raise AiError("尚未填写 AI 接口地址（Base URL）。", code="CONFIG", hint="请到设置中选择服务商或填写兼容 OpenAI 的 Base URL。")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=_headers(ai.get("api_key", "")), method="POST")
    with _open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    try:
        obj = json.loads(raw)
    except Exception as ex:
        raise AiError("AI 服务返回的不是有效 JSON，请检查 Base URL 是否为 OpenAI 兼容接口。", code="BAD_RESPONSE", detail=raw[:400]) from ex
    if isinstance(obj, dict) and obj.get("error"):
        msg = obj["error"].get("message") if isinstance(obj["error"], dict) else str(obj["error"])
        raise AiError(f"AI 服务返回错误：{msg}", code="UPSTREAM", detail=raw[:400])
    return obj


def test_connection(settings: dict[str, Any]) -> dict[str, Any]:
    ai = settings["ai"]
    model = (ai.get("model") or "").strip()
    base = (ai.get("base_url") or "").strip()
    if not base:
        raise AiError("请先填写 Base URL。", code="CONFIG")
    if not model:
        raise AiError("请先填写模型名称。", code="CONFIG")
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": "请只回复 OK"}],
        "max_tokens": 16,
        "temperature": 0,
        "stream": False,
    }
    t0 = time.time()
    try:
        obj = _post_chat_nonstream(settings, payload, timeout=40)
    except AiError as ex:
        # 兼容仅接受 max_completion_tokens 或不接受 temperature 的模型
        low = (ex.message + " " + ex.detail).lower()
        retry_payload = None
        if ex.status == 400 and "max_tokens" in low and "max_completion_tokens" in low:
            retry_payload = dict(payload)
            retry_payload.pop("max_tokens", None)
            retry_payload["max_completion_tokens"] = 16
        elif ex.status == 400 and "temperature" in low:
            retry_payload = dict(payload)
            retry_payload.pop("temperature", None)
        if retry_payload is None:
            raise
        obj = _post_chat_nonstream(settings, retry_payload, timeout=40)
    latency = int((time.time() - t0) * 1000)
    choices = obj.get("choices") or []
    reply = ""
    if choices:
        msg = choices[0].get("message") or {}
        reply = msg.get("content") or msg.get("reasoning_content") or ""
        if isinstance(reply, list):
            reply = "".join(part.get("text", "") for part in reply if isinstance(part, dict))
    return {
        "ok": True,
        "latency_ms": latency,
        "model": model,
        "reply": str(reply).strip()[:80],
        "usage": obj.get("usage") or None,
    }


def list_models(settings: dict[str, Any], timeout: float = 20.0) -> list[str]:
    ai = settings["ai"]
    base = (ai.get("base_url") or "").strip()
    if not base:
        raise AiError("请先填写 Base URL。", code="CONFIG")
    url = _models_url(base)
    req = urllib.request.Request(url, headers=_headers(ai.get("api_key", "")), method="GET")
    with _open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    try:
        obj = json.loads(raw)
    except Exception as ex:
        raise AiError("模型列表接口返回格式异常。", code="BAD_RESPONSE", detail=raw[:300]) from ex
    items = obj.get("data") if isinstance(obj, dict) else obj
    if not isinstance(items, list):
        raise AiError("该服务没有返回模型列表。", code="BAD_RESPONSE", detail=raw[:300])
    ids: list[str] = []
    for it in items:
        if isinstance(it, dict):
            mid = it.get("id") or it.get("model") or it.get("name")
            if mid:
                ids.append(str(mid))
        elif isinstance(it, str):
            ids.append(it)
    ids = sorted(set(ids))
    if not ids:
        raise AiError("模型列表为空，请手动填写模型名称。", code="EMPTY")
    return ids[:300]


def _to_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def fetch_balance(settings: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
    """查询 AI 服务商账户余额。目前适配 DeepSeek 官方 /user/balance 接口。"""
    ai = settings.get("ai", {})
    provider = str(ai.get("provider") or "deepseek").strip().lower()
    base = str(ai.get("base_url") or "").strip()
    key = str(ai.get("api_key") or "").strip()
    if not base:
        raise AiError("尚未填写 AI 接口地址（Base URL），无法查询余额。", code="CONFIG")
    if provider not in ("deepseek", "custom") and "deepseek" not in base.lower():
        raise AiError(
            "当前 AI 服务商暂不支持余额自动查询。",
            status=404,
            code="BALANCE_UNSUPPORTED",
            hint="目前余额卡片支持 DeepSeek 官方接口；其他服务商请前往其控制台查看余额。",
        )
    url = _balance_url(base)
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"} if key else {"Accept": "application/json"}
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except AiError as ex:
        if ex.status in (404, 405):
            raise AiError(
                "当前 AI 服务商未提供余额查询接口。",
                status=ex.status,
                code="BALANCE_UNSUPPORTED",
                detail=ex.detail,
                hint="目前余额卡片支持 DeepSeek 官方接口；其他服务商请前往其控制台查看余额。",
            ) from ex
        raise
    try:
        obj = json.loads(raw)
    except Exception as ex:
        raise AiError("余额接口返回格式异常。", code="BAD_RESPONSE", detail=raw[:300]) from ex
    if not isinstance(obj, dict):
        raise AiError("余额接口返回格式异常。", code="BAD_RESPONSE", detail=raw[:300])
    infos = obj.get("balance_infos")
    if not isinstance(infos, list) or not infos:
        data = obj.get("data")
        if isinstance(data, dict):
            if "total_balance" in data:
                infos = [data]
            elif isinstance(data.get("balance_infos"), list):
                infos = data["balance_infos"]
    if not isinstance(infos, list) or not infos:
        raise AiError("余额接口没有返回可用的余额信息。", code="BAD_RESPONSE", detail=raw[:300])
    chosen: dict[str, Any] = {}
    for it in infos:
        if isinstance(it, dict) and str(it.get("currency") or "").upper() == "CNY":
            chosen = it
            break
    if not chosen:
        chosen = infos[0] if isinstance(infos[0], dict) else {}
    raw_available = obj.get("is_available", True)
    if isinstance(raw_available, bool):
        available = raw_available
    else:
        available = str(raw_available).strip().lower() not in ("0", "false", "no", "none", "")
    total = round(_to_float(chosen.get("total_balance")), 4)
    return {
        "provider": provider,
        "currency": str(chosen.get("currency") or "CNY").upper(),
        "total": total,
        "granted": round(_to_float(chosen.get("granted_balance")), 4),
        "topped_up": round(_to_float(chosen.get("topped_up_balance")), 4),
        "is_available": available,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "deepseek:/user/balance",
    }


# ---------------------------------------------------------------------------
# 流式对话
# ---------------------------------------------------------------------------
def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, dict):
                if part.get("type") in ("text", "output_text") and part.get("text"):
                    out.append(str(part["text"]))
                elif isinstance(part.get("text"), str):
                    out.append(part["text"])
        return "".join(out)
    return ""


def revise_easyeda_skill_constraint(
    settings: dict[str, Any], current_text: str, instruction: str, timeout: float = 120.0
) -> dict[str, Any]:
    """按用户自然语言要求，让 AI 返回一份完整的画板约束修改稿（不直接保存）。"""
    instruction = str(instruction or "").strip()
    if not instruction:
        raise AiError("请先填写想怎么修改画板约束。", code="EMPTY_INSTRUCTION")
    if not ai_is_configured(settings):
        raise AiError(
            "尚未配置可用的 AI 接口，无法使用 AI 辅助修改。",
            code="CONFIG",
            hint="请先到右上角设置或连接中心配置 AI 接口并测试连接。",
        )
    ai = settings.get("ai") or {}
    model = (ai.get("model") or "").strip()
    if not model:
        raise AiError("尚未填写模型名称，无法使用 AI 辅助修改。", code="CONFIG")
    current = str(current_text or "").strip()
    sys_prompt = (
        "你是 PCB Copilot 的「我的补充约束」编辑器。工作台内置了只读的画板约束规则和两个技能提示词（EasyEDA API Skill、lceda-pro-review 工程审查），"
        "用户不能修改它们，只能编辑自己的补充约束。用户会用自然语言要求修改这段补充约束。\n"
        "规则：\n"
        "1. 只输出修改后的「用户补充约束」正文；不要输出或复述内置技能提示词，不要输出解释、前言、差异说明，不要用代码块包裹。\n"
        "2. 若当前补充约束为空，就把用户要求写成简洁、可执行的新增约束条目；若已有内容，保留未被要求改动的条目与结构，只改用户要求的部分。\n"
        "3. 内容只用于补充约束 AI 的 PCB 画板与审查行为；不要编造不存在的工具、参数或 API；保留受控写入边界（改板必须走待确认变更）。\n"
        "4. 使用简体中文，要求简洁、可执行、可验证。\n"
    )
    user_prompt = (
        "【当前用户补充约束】\n" + (current or "（当前为空，用户还没有填写补充约束）")
        + "\n\n【用户的修改要求】\n" + instruction
        + "\n\n请只输出修改后的用户补充约束："
    )
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
        "max_tokens": 16384,
        "stream": False,
    }
    try:
        obj = _post_chat_nonstream(settings, payload, timeout=timeout)
    except AiError as ex:
        low = (ex.message + " " + ex.detail).lower()
        if ex.status == 400 and "max_tokens" in low and "max_completion_tokens" in low:
            payload.pop("max_tokens", None)
            payload["max_completion_tokens"] = 16384
            obj = _post_chat_nonstream(settings, payload, timeout=timeout)
        else:
            raise
    choices = obj.get("choices") or []
    if not choices:
        raise AiError("AI 没有返回修改结果，请稍后重试。", code="EMPTY_RESPONSE")
    msg = choices[0].get("message") or {}
    text = _content_to_text(msg.get("content")).strip()
    if not text:
        raise AiError("模型没有返回文本内容（可能输出被截断），请重试或调大最大输出 tokens。", code="EMPTY")
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    if not text:
        raise AiError("AI 返回的修改稿为空，请换个说法重试。", code="EMPTY")
    return {"ok": True, "text": text, "model": model, "usage": obj.get("usage") or None}


def _stream_once(settings: dict[str, Any], payload: dict[str, Any], emit: Callable[[dict], None], timeout: float = 120.0) -> dict[str, Any]:
    ai = settings["ai"]
    url = _chat_url(ai.get("base_url", ""))
    if not url:
        raise AiError("尚未填写 AI 接口地址（Base URL）。", code="CONFIG")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=_headers(ai.get("api_key", "")), method="POST")
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_calls: dict[int, dict[str, Any]] = {}
    finish_reason = None
    saw_any = False
    with _open(req, timeout=timeout) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "application/json" in ctype and "text/event-stream" not in ctype:
            # 个别网关忽略 stream=true，直接返回完整 JSON
            raw = resp.read().decode("utf-8", "replace")
            try:
                obj = json.loads(raw)
            except Exception as ex:
                raise AiError("AI 服务返回格式异常。", code="BAD_RESPONSE", detail=raw[:300]) from ex
            if isinstance(obj, dict) and obj.get("error"):
                err = obj["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise AiError(f"AI 服务返回错误：{msg}", code="UPSTREAM", detail=raw[:400])
            choices = (obj or {}).get("choices") or []
            finish_reason = "stop"
            if choices:
                choice0 = choices[0] or {}
                finish_reason = str(choice0.get("finish_reason") or "stop")
                msg = choice0.get("message") or {}
                text = _content_to_text(msg.get("content"))
                if text:
                    content_parts.append(text)
                    emit({"type": "delta", "text": text})
                rc = msg.get("reasoning_content") or msg.get("reasoning")
                if rc:
                    reasoning_parts.append(str(rc))
                    emit({"type": "thinking", "text": str(rc)})
                for idx, tc in enumerate(msg.get("tool_calls") or []):
                    fn = tc.get("function") or {}
                    tool_calls[idx] = {"id": tc.get("id") or f"call_{idx}", "name": fn.get("name") or "", "arguments": fn.get("arguments") or ""}
            return {"content": "".join(content_parts), "reasoning": "".join(reasoning_parts),
                    "tool_calls": [tool_calls[i] for i in sorted(tool_calls)], "finish_reason": finish_reason}

        # SSE 流
        for raw_line in resp:
            line = raw_line.decode("utf-8", "replace").strip()
            if not line:
                continue
            if line.startswith(":") or line.startswith("event:") or line.startswith("id:") or line.startswith("retry:"):
                continue
            if not line.startswith("data:"):
                # 某些代理直接返回纯 JSON
                if line.startswith("{") and '"choices"' in line:
                    data_str = line
                else:
                    continue
            else:
                data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except Exception:
                continue
            if isinstance(chunk, dict) and chunk.get("error"):
                err = chunk["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise AiError(f"AI 服务返回错误：{msg}", code="UPSTREAM", detail=data_str[:400])
            choices = chunk.get("choices") or []
            if not choices:
                continue
            saw_any = True
            ch = choices[0] or {}
            delta = ch.get("delta") or ch.get("message") or {}
            fr = ch.get("finish_reason")
            if fr:
                finish_reason = fr
            text = _content_to_text(delta.get("content"))
            if text:
                content_parts.append(text)
                emit({"type": "delta", "text": text})
            rc = delta.get("reasoning_content") or delta.get("reasoning")
            if rc:
                rcs = str(rc)
                reasoning_parts.append(rcs)
                emit({"type": "thinking", "text": rcs})
            for tc in delta.get("tool_calls") or []:
                idx = int(tc.get("index", len(tool_calls)))
                entry = tool_calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    entry["id"] = str(tc["id"])
                fn = tc.get("function") or {}
                if fn.get("name"):
                    entry["name"] += str(fn["name"])
                if fn.get("arguments") is not None:
                    args_part = fn.get("arguments")
                    entry["arguments"] += args_part if isinstance(args_part, str) else json.dumps(args_part, ensure_ascii=False)
    if not saw_any:
        # 没有任何有效 chunk，可能是空响应
        pass
    out_calls = []
    for idx in sorted(tool_calls):
        tc = tool_calls[idx]
        if not tc.get("id"):
            tc["id"] = f"call_{idx}"
        out_calls.append(tc)
    return {"content": "".join(content_parts), "reasoning": "".join(reasoning_parts),
            "tool_calls": out_calls, "finish_reason": finish_reason}


def _looks_like_tools_unsupported(err: AiError) -> bool:
    if err.status not in (400, 422):
        return False
    low = (err.message + " " + err.detail).lower()
    if "tool" not in low and "function" not in low:
        return False
    return any(k in low for k in ("not support", "unsupported", "does not support", "不支持", "not allowed", "cannot be used", "invalid", "unknown field", "extra fields"))


def _stream_with_adapt(settings: dict[str, Any], base_payload: dict[str, Any], emit: Callable[[dict], None]) -> dict[str, Any]:
    payload = dict(base_payload)
    last_err: AiError | None = None
    for _ in range(3):
        try:
            return _stream_once(settings, payload, emit)
        except AiError as ex:
            last_err = ex
            if ex.status != 400:
                raise
            low = (ex.message + " " + ex.detail).lower()
            changed = False
            if "max_tokens" in low and "max_completion_tokens" in low and "max_tokens" in payload:
                mt = payload.pop("max_tokens", None)
                if mt is None:
                    mt = int(settings["ai"].get("max_tokens") or 32768)
                payload["max_completion_tokens"] = mt
                changed = True
            elif "temperature" in low and "temperature" in payload:
                payload.pop("temperature", None)
                changed = True
            elif "tool_choice" in low and "tool_choice" in payload:
                payload.pop("tool_choice", None)
                changed = True
            if not changed:
                raise
    if last_err:
        raise last_err
    raise AiError("AI 请求失败", code="AI_ERROR")


def run_agent_chat(
    settings: dict[str, Any],
    messages: list[dict[str, Any]],
    snapshot: dict[str, Any],
    tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]],
    emit: Callable[[dict[str, Any]], None],
    *,
    live_selection: dict[str, Any] | None = None,
    project_docs: dict[str, Any] | None = None,
) -> None:
    """执行一次带工具调用的流式对话。事件通过 emit(dict) 发出。"""
    if not ai_is_configured(settings):
        _offline_demo_chat(messages, snapshot, tool_executor, emit)
        return

    ai = settings["ai"]
    base = (ai.get("base_url") or "").strip()
    model = (ai.get("model") or "").strip()
    if not base or not model:
        emit({"type": "error", "message": "AI 配置不完整：请填写 Base URL 与模型名称。", "hint": "打开右上角设置，或前往“连接”页配置 AI 接口。"})
        return

    try:
        configured_max = int(ai.get("max_tokens") or 32768)
    except (TypeError, ValueError):
        configured_max = 32768
    configured_max = max(128, min(configured_max, 393216))
    model_low = model.lower()
    provider_low = str(ai.get("provider") or "").lower()
    reasoning_like = provider_low == "deepseek" or any(
        k in model_low for k in ("reasoner", "reasoning", "thinking", "flash", "r1", "o1", "o3", "o4")
    )
    # 思考型模型的推理 token 也计入 max_tokens；旧配置 ≤2048 时还没写正文就会被截断，这里给出最低 16384 的保护。
    max_tokens = 16384 if (reasoning_like and configured_max <= 2048) else configured_max

    skill_on = easyeda_skill_enabled(settings)
    skill_block = easyeda_skill_constraint(settings)["text"] if skill_on else EASYEDA_SKILL_DISABLED_PROMPT
    system = (
        SYSTEM_PROMPT
        + "\n\n"
        + LCSC_SYSTEM_PROMPT
        + "\n\n"
        + skill_block
        + "\n\n当前工程与板图上下文（由本地工作台实时注入）：\n"
        + build_project_context(snapshot, project_docs)
        + "\n\n"
        + build_board_context(snapshot)
        + "\n\n"
        + build_selection_context(live_selection)
    )
    active_tools = tools_for_settings(settings)
    history = _clean_messages_for_api(messages)
    if not history:
        emit({"type": "error", "message": "请输入问题后再发送。"})
        return
    api_messages: list[dict[str, Any]] = [{"role": "system", "content": system}] + history
    use_tools = True
    full_text_parts: list[str] = []
    tool_rounds = 0
    # 一次提问内允许连续多轮工具调用（查网络 → 读图元 → 改走线/铺铜/过孔 → 复核），避免复杂改板中途被截断
    max_tool_rounds = 10
    max_rounds = max_tool_rounds + 2

    for iteration in range(max_rounds):
        payload: dict[str, Any] = {
            "model": model,
            "messages": api_messages,
            "stream": True,
            "temperature": float(ai.get("temperature", 0.3) if ai.get("temperature") is not None else 0.3),
            "max_tokens": max_tokens,
        }
        if use_tools:
            payload["tools"] = active_tools
            payload["tool_choice"] = "auto"
        try:
            result = _stream_with_adapt(settings, payload, emit)
        except AiError as ex:
            if use_tools and iteration == 0 and _looks_like_tools_unsupported(ex):
                use_tools = False
                emit({"type": "status", "text": "当前模型不支持工具调用，已切换为纯文本分析。"})
                continue
            raise
        content = result["content"] or ""
        if content:
            full_text_parts.append(content)
        calls = result["tool_calls"]
        finish = str(result.get("finish_reason") or "")
        if finish == "length":
            if calls:
                note = (
                    f"\n\n（输出达到最大输出上限 max_tokens={max_tokens}，工具调用参数被截断，已取消本次工具执行。"
                    "请到「设置 → AI 接口」把「最大输出 tokens」调大后重试。）"
                )
                emit({"type": "delta", "text": note})
                full_text_parts.append(note)
                break
            if not "".join(full_text_parts).strip():
                msg = (
                    f"模型的思考过程用完了本次输出上限（max_tokens={max_tokens}），还没来得及输出正文。"
                    "请到「设置 → AI 接口」把「最大输出 tokens」调到 16384 或更高后重试，或换用非思考型模型。"
                )
                emit({"type": "delta", "text": msg})
                full_text_parts.append(msg)
                break
            note = (
                f"\n\n（输出已达到最大输出上限 max_tokens={max_tokens}，以上内容可能被截断；"
                "可在「设置 → AI 接口」调大「最大输出 tokens」。）"
            )
            emit({"type": "delta", "text": note})
            full_text_parts.append(note)
            break
        if not calls:
            if not "".join(full_text_parts).strip():
                msg = (
                    "模型没有返回文本内容，也没有调用工具。可以尝试重新发送，"
                    "或在「设置 → AI 接口」中检查模型名称与最大输出 tokens（建议 16384 以上）。"
                )
                emit({"type": "delta", "text": msg})
                full_text_parts.append(msg)
            break
        if tool_rounds >= max_tool_rounds:
            note = f"\n\n（本次工具调用已达上限（{max_tool_rounds} 轮），先给出以上分析。）"
            emit({"type": "delta", "text": note})
            full_text_parts.append(note)
            break
        tool_rounds += 1
        # 将本轮 assistant tool_calls 写回上下文
        api_messages.append({
            "role": "assistant",
            "content": content or "",
            "tool_calls": [
                {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"] or "{}"}}
                for tc in calls
            ],
        })
        for tc in calls:
            name = tc["name"]
            raw_args = tc["arguments"] or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                if not isinstance(args, dict):
                    args = {}
            except Exception:
                args = {}
            label = TOOL_LABELS.get(name, name)
            emit({"type": "tool_start", "id": tc["id"], "name": name, "label": label, "args": args})
            try:
                res = tool_executor(name, args)
                res = res if isinstance(res, dict) else {"ok": True, "value": res}
            except Exception as ex:
                res = {"ok": False, "error": str(ex)}
            ok = bool(res.get("ok", True))
            summary = res.get("summary") or (res.get("error") if not ok else label + " 完成")
            ev = {"type": "tool_result", "id": tc["id"], "name": name, "label": label, "ok": ok, "summary": summary}
            if res.get("state"):
                ev["state"] = res["state"]
            if res.get("info"):
                ev["info"] = res["info"]
            emit(ev)
            tool_msg = {k: v for k, v in res.items() if k not in ("state",)}
            content_limit = 14000 if name.startswith("lcsc_") else 6000
            api_messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(tool_msg, ensure_ascii=False)[:content_limit]})

    emit({"type": "done", "content": "".join(full_text_parts)})


# ---------------------------------------------------------------------------
# 离线演示回答（未配置 API Key 时使用，不调用任何外部模型）
# ---------------------------------------------------------------------------
OFFLINE_TAG = "> 离线演示回答 · 未调用 AI 模型。配置 AI API 后即可获得针对整块板的深度分析。\n\n"


def _emit_text(emit: Callable[[dict], None], text: str, delay: float = 0.0) -> None:
    if not delay:
        emit({"type": "delta", "text": text})
        return
    step = 28
    for i in range(0, len(text), step):
        emit({"type": "delta", "text": text[i:i + step]})
        time.sleep(delay)


def _demo_tool(emit: Callable[[dict], None], executor: Callable[[str, dict[str, Any]], dict[str, Any]], name: str, args: dict[str, Any], seq: int) -> dict[str, Any]:
    tid = f"offline-{seq}"
    label = TOOL_LABELS.get(name, name)
    emit({"type": "tool_start", "id": tid, "name": name, "label": label, "args": args})
    try:
        res = executor(name, args)
        res = res if isinstance(res, dict) else {"ok": True}
    except Exception as ex:
        res = {"ok": False, "error": str(ex)}
    ok = bool(res.get("ok", True))
    ev = {"type": "tool_result", "id": tid, "name": name, "label": label, "ok": ok, "summary": res.get("summary") or (res.get("error") if not ok else label + " 完成")}
    if res.get("state"):
        ev["state"] = res["state"]
    if res.get("info"):
        ev["info"] = res["info"]
    emit(ev)
    return res


def _component_detail_text(c: dict[str, Any]) -> str:
    pads = c.get("pads") or []
    by_net: dict[str, list[str]] = defaultdict(list)
    for p in pads:
        by_net[p.get("net") or "NC"].append(f"{p.get('number')}")
    net_lines = []
    for net, nums in by_net.items():
        if net == "NC":
            net_lines.append(f"- 未分配网络：焊盘 {', '.join(nums)}")
        else:
            net_lines.append(f"- `{net}`：焊盘 {', '.join(nums)}")
    lines = [
        f"**{c.get('designator')} · {c.get('value') or c.get('name') or '—'}**",
        "",
        f"- 封装：`{c.get('footprint') or '—'}`，位于{'顶层' if int(c.get('layer', 1)) == 1 else '底层'}",
        f"- 厂商 / 编号：{c.get('manufacturer') or '—'} / {c.get('supplier_id') or '—'}",
        f"- 坐标：({_fmt_mm(c.get('x', 0))}, {_fmt_mm(c.get('y', 0))}) mm，旋转 {round(float(c.get('rotation') or 0))}°",
        "",
        "**焊盘与网络**",
        *net_lines[:14],
        "",
    ]
    if len(pads) > 14:
        lines.insert(-2, f"- …共 {len(pads)} 个焊盘")
    # 简短建议
    designator = str(c.get("designator") or "")
    pads_nets = {p.get("net") for p in pads}
    tips = []
    if designator.upper().startswith("C"):
        tips.append("去耦 / 滤波电容：优先确认它靠近对应 IC 的电源引脚，回流路径尽量短。")
        if "GND" in pads_nets:
            tips.append("GND 焊盘建议就近打过孔连接到地平面，减小回流电感。")
    elif designator.upper().startswith(("U", "IC")):
        tips.append("IC 器件：逐个核对电源引脚的去耦电容与未连接引脚，确认是否有意悬空。")
    elif designator.upper().startswith("R"):
        tips.append("电阻：确认阻值与功耗满足电路要求，特别是栅极驱动 / 采样 / 上拉场景。")
    elif designator.upper().startswith("Q"):
        tips.append("功率 MOSFET：重点关注栅极驱动回路面积、漏源极走线宽度与散热铺铜。")
    else:
        tips.append("建议结合网络表核对各焊盘连接，并对照原理图确认器件参数。")
    lines.append("**建议**")
    lines += [f"- {t}" for t in tips]
    return "\n".join(lines)


def _offline_demo_chat(
    messages: list[dict[str, Any]],
    snapshot: dict[str, Any],
    tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]],
    emit: Callable[[dict[str, Any]], None],
) -> None:
    snap = snapshot or {}
    comps = snap.get("components") or []
    nets = snap.get("nets") or []
    comp_by_des = {str(c.get("designator", "")).upper(): c for c in comps}
    user_msg = ""
    for m in reversed(messages or []):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            user_msg = m["content"]
            break
    q = user_msg.strip()
    qlow = q.lower()
    tool_seq = 0
    _emit_text(emit, OFFLINE_TAG, 0.004)

    # 1) 询问某个具体位号
    des_match = re.search(r"\b(U|IC|R|C|L|Q|J|D|Y|SW|LED|F|MH)\d+\b", q, re.I)
    if des_match:
        des = des_match.group(0).upper()
        comp = comp_by_des.get(des)
        if comp:
            tool_seq += 1
            _demo_tool(emit, tool_executor, "select_component", {"designator": des}, tool_seq)
            _emit_text(emit, _component_detail_text(comp) + "\n\n> 在已配置 AI 的情况下，可以继续追问该器件的布局、去耦、走线或替代料建议。", 0.004)
            emit({"type": "done"})
            return

    # 2) 审查 / 检查 / DRC
    if any(k in qlow for k in ("审查", "检查", "分析", "drc", "问题", "风险", "review", "check")):
        tool_seq += 1
        _demo_tool(emit, tool_executor, "run_drc", {}, tool_seq)
        # 工具的 DRC 结果会直接更新 snapshot（同一字典对象），这里读到的是最新结果
        cur = snap
        checks = cur.get("checks") or []
        drc = cur.get("drc") or {}
        stats = cur.get("stats") or {}
        title = cur.get("board") or "当前板图"
        lines = [f"**{title} · 快速预检结论**", ""]
        info = "，".join(
            f"{c.get('designator')}（{c.get('value')}）" for c in comps[:3] if c.get("designator")
        )
        lines.append(
            f"板图共 **{stats.get('components', 0)} 个器件 / {stats.get('nets', 0)} 个网络**，"
            f"走线 {stats.get('tracks', 0)} 段，DRC 违规 **{drc.get('total', 0)} 项**。"
            + (f" 另外，演示板包含 {info} 等器件，便于体验点选联动。" if cur.get("source") == "demo" else "")
        )
        lines.append("")
        lines.append("**优先处理**")
        icon = {"pass": "✅", "warn": "⚠️", "error": "❌", "info": "ℹ️"}
        for c in checks:
            lines.append(f"- {icon.get(c.get('status'), '•')} **{c.get('title')}**：{c.get('detail')}")
        viols = drc.get("violations") or []
        if viols:
            lines.append("")
            lines.append("**DRC 违规条目（前 5 条）**")
            for i, v in enumerate(viols[:5], start=1):
                x = f"({ _fmt_mm(v['x']) }, {_fmt_mm(v['y'])}) mm" if v.get("x") is not None and v.get("y") is not None else ""
                lines.append(f"{i}. **{v.get('type_label') or v.get('type')}** · {v.get('designator') or '—'} {x} — {v.get('explanation') or ''}")
            if len(viols) > 5:
                lines.append(f"- 其余 {len(viols) - 5} 条可在“审查”页查看。")
        lines.append("")
        lines.append("**建议下一步**")
        lines.append("- 在“审查”页点击任一违规条目，可直接在板图中定位；在嘉立创 EDA 中改完后点击“同步板图”。")
        lines.append("- 需要更深入的电源完整性、信号完整性与布局建议时，请在设置中配置 AI API。")
        _emit_text(emit, "\n".join(lines), 0.004)
        emit({"type": "done"})
        return

    # 3) 电源相关
    if any(k in qlow for k in ("电源", "供电", "power", "vcc", "vdd", "5v", "3v3", "12v", "3.3v")):
        power_nets = [n for n in nets if is_power_net(n.get("name", "")) and n.get("name") != "GND"]
        target = None
        for token in ("+12v", "+5v", "+3v3", "3v3", "5v", "12v", "vcc", "vdd", "vin"):
            for n in power_nets:
                if token in n.get("name", "").lower():
                    target = n
                    break
            if target:
                break
        if not target and power_nets:
            target = sorted(power_nets, key=lambda n: -(n.get("pin_count") or 0))[0]
        if target:
            tool_seq += 1
            _demo_tool(emit, tool_executor, "highlight_net", {"net": target["name"]}, tool_seq)
            lines = [f"**电源网络概览**（已高亮 `{target['name']}`）", ""]
            lines.append("| 网络 | 焊盘数 | 走线段数 | 走线总长 | 最细线宽 |")
            lines.append("| --- | --- | --- | --- | --- |")
            for n in power_nets[:8]:
                w = f"{n.get('min_width_mm')} mm" if n.get("min_width") is not None else "—（铺铜/无走线）"
                lines.append(f"| {n['name']} | {n.get('pin_count', 0)} | {n.get('track_count', 0)} | {n.get('length_mm', 0)} mm | {w} |")
            lines.append("")
            power_checks = [c for c in (snap.get("checks") or []) if c.get("id") in ("power_width", "decoupling")]
            for c in power_checks:
                lines.append(f"- **{c.get('title')}**：{c.get('detail')}")
            t = target
            pins = "、".join(f"{p['designator']}-{p['pad']}" for p in (t.get("pins") or [])[:10])
            lines.append("")
            lines.append(f"`{t['name']}` 连接到：{pins}{'…' if t.get('pin_count', 0) > 10 else ''}。若为电机驱动等大电流场景，建议主干走线 ≥ 1 mm 或使用整片铺铜，并保证回流路径短而宽。")
            _emit_text(emit, "\n".join(lines), 0.004)
            emit({"type": "done"})
            return

    # 4) GND / 地 / 未连接网络
    if any(k in qlow for k in ("gnd", "地", "未连接", "飞线", "单焊盘", "连通")):
        gnd = next((n for n in nets if n.get("name", "").upper() == "GND"), None)
        tool_seq += 1
        if gnd:
            _demo_tool(emit, tool_executor, "highlight_net", {"net": "GND"}, tool_seq)
        singles = [n for n in nets if n.get("pin_count") == 1]
        lines = []
        if gnd:
            lines.append(f"**GND 网络**：{gnd.get('pin_count', 0)} 个焊盘，{gnd.get('track_count', 0)} 段走线，总长 {gnd.get('length_mm', 0)} mm；已在高亮。")
        if singles:
            lines.append("")
            lines.append("**仅有 1 个焊盘的网络**（可能是未完成布线或有意悬空）：")
            for n in singles[:8]:
                p = (n.get("pins") or [{}])[0]
                lines.append(f"- `{n['name']}`：{p.get('designator')}-{p.get('pad')}")
        else:
            lines.append("没有发现只连接 1 个焊盘的网络。")
        lines.append("")
        lines.append("**检查建议**：在嘉立创 EDA 中开启飞线显示，确认所有 GND 焊盘都有就近过孔或铺铜连接；底层 / 顶层地平面尽量完整，避免被长走线割裂。")
        _emit_text(emit, "\n".join(lines), 0.004)
        emit({"type": "done"})
        return

    # 5) 默认：板图概览 + 使用提示
    stats = snap.get("stats") or {}
    drc = snap.get("drc") or {}
    lines = [
        "**当前板图概览**",
        "",
        f"- 工程：{snap.get('title') or '—'}，板子：{snap.get('board') or '—'}",
        f"- 板框：{stats.get('board_w_mm')} × {stats.get('board_h_mm')} mm，{stats.get('layer_count')} 层",
        f"- {stats.get('components', 0)} 个器件 · {stats.get('nets', 0)} 个网络 · {stats.get('tracks', 0)} 段走线（{stats.get('track_length_mm', 0)} mm）· {stats.get('vias', 0)} 个过孔",
        f"- DRC 当前 {drc.get('total', 0)} 项违规",
        "",
        "**你可以这样问我**（离线演示会按关键词给出固定示例；配置 AI API 后可进行真正的上下文推理）",
        "- “全面审查这块板” — 汇总 DRC 与规则预检结果",
        "- “检查电源网络” — 高亮电源网络并列出走线宽度",
        "- “解释 U3” 或任意位号 — 自动选中器件并给出焊盘 / 网络摘要",
        "- “GND 有没有未连接” — 检查单焊盘网络",
        "",
        "配置入口：右上角 **设置 → AI 接口**，或左侧 **连接** 页。你的 API Key 只保存在本机。",
    ]
    _emit_text(emit, "\n".join(lines), 0.004)
    emit({"type": "done"})