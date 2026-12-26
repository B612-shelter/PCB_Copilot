# -*- coding: utf-8 -*-
"""PCB Copilot — 配置与路径管理。所有数据仅保存在本机。"""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CAPTURE_DIR = DATA_DIR / "captures"
EXPORT_DIR = DATA_DIR / "exports"
BACKUP_DIR = DATA_DIR / "backups"
TMP_DIR = DATA_DIR / "tmp"
STATIC_DIR = BASE_DIR / "static"
SAMPLES_DIR = BASE_DIR / "samples"
_NEW_PROJECTS_DEFAULT = r"E:\豆包生成文件\PCB_Projects" if Path("E:/").exists() else str(BASE_DIR / "projects")
NEW_PROJECTS_DIR = Path(os.environ.get("PCB_COPILOT_PROJECTS_DIR") or _NEW_PROJECTS_DEFAULT)
SKILLS_DIR = BASE_DIR / "skills"
EASYEDA_SKILL_DIR = SKILLS_DIR / "easyeda-api"
REVIEW_SKILL_DIR = SKILLS_DIR / "lceda-pro-review"
INVENTORY_DIR = DATA_DIR / "inventory"
INVENTORY_STATE_DIR = INVENTORY_DIR / "核对进度"
INVENTORY_BOMS_DIR = INVENTORY_DIR / "boms"
INVENTORY_LEDGER_FILE = INVENTORY_DIR / "库存台账.json"
INVENTORY_AUTH_FILE = INVENTORY_DIR / "立创授权.json"
INVENTORY_SETTINGS_FILE = INVENTORY_DIR / "settings.json"
INVENTORY_SAMPLE_BOM = SAMPLES_DIR / "inventory" / "示例BOM.xlsx"

SETTINGS_FILE = DATA_DIR / "settings.json"
BOARD_CACHE_FILE = DATA_DIR / "board_cache.json"
CHANGES_FILE = DATA_DIR / "changes.json"
AI_HISTORY_FILE = DATA_DIR / "ai_history.json"
RUNTIME_FILE = DATA_DIR / "runtime.json"

APP_NAME = "PCB Copilot"
APP_FULL_NAME = "PCB Copilot · AI PCB 本地工作台"
APP_VERSION = "0.3.25"

for _d in (DATA_DIR, CAPTURE_DIR, EXPORT_DIR, BACKUP_DIR, TMP_DIR,
           INVENTORY_DIR, INVENTORY_STATE_DIR, INVENTORY_BOMS_DIR,
           SAMPLES_DIR / "inventory"):
    _d.mkdir(parents=True, exist_ok=True)

_lock = threading.RLock()

# OpenAI 兼容服务预设。模型列表仅作输入建议，实际可用模型以各平台为准，可手动修改 / 拉取。
PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "key_required": True,
        "accent": "#5b9dff",
        "hint": "DeepSeek 开放平台，OpenAI 兼容接口。deepseek-chat 支持工具调用。",
    },
    {
        "id": "qwen",
        "label": "通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo", "qwen3-coder-plus"],
        "key_required": True,
        "accent": "#8b7bff",
        "hint": "阿里云百炼 DashScope 的 OpenAI 兼容模式。",
    },
    {
        "id": "ark",
        "label": "豆包 · 火山方舟",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "models": ["doubao-seed-1-6-250615", "doubao-seed-1-6-flash-250715"],
        "key_required": True,
        "accent": "#3b82f6",
        "hint": "填写方舟控制台里的模型 ID 或推理接入点 ID（ep-xxxx）。",
    },
    {
        "id": "zhipu",
        "label": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4.5", "glm-4-plus", "glm-4-flash"],
        "key_required": True,
        "accent": "#22c7a9",
        "hint": "智谱开放平台，OpenAI 兼容接口。",
    },
    {
        "id": "moonshot",
        "label": "Kimi · Moonshot",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["kimi-k2-turbo-preview", "moonshot-v1-32k", "moonshot-v1-8k"],
        "key_required": True,
        "accent": "#a78bfa",
        "hint": "月之暗面开放平台。模型列表建议点击“拉取模型”确认。",
    },
    {
        "id": "siliconflow",
        "label": "硅基流动",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": [
            "deepseek-ai/DeepSeek-V3.2",
            "Qwen/Qwen3-Coder-480B-A35B-Instruct",
        ],
        "key_required": True,
        "accent": "#f472b6",
        "hint": "SiliconFlow 提供多种开源模型的 OpenAI 兼容接口。",
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4.1-mini", "gpt-4o-mini", "o4-mini"],
        "key_required": True,
        "accent": "#34d399",
        "hint": "OpenAI 官方接口。如使用代理网关，请改用“自定义”。",
    },
    {
        "id": "ollama",
        "label": "Ollama 本地模型",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": ["qwen3:8b", "deepseek-r1:8b", "llama3.1:8b"],
        "key_required": False,
        "accent": "#f59e0b",
        "hint": "需要先在本机启动 Ollama，并拉取对应模型。API Key 可留空。",
    },
    {
        "id": "custom",
        "label": "自定义（OpenAI 兼容）",
        "base_url": "",
        "models": [],
        "key_required": False,
        "accent": "#94a3b8",
        "hint": "兼容 /chat/completions 的任意网关或本地推理服务（如 vLLM、LM Studio、One API）。",
    },
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "ai": {
        "provider": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat",
        "temperature": 0.3,
        "max_tokens": 32768,
    },
    "jlc": {
        "exe_path": "",
        "project_dirs": [],
        # 受控写入总开关：开启后 AI 可以“提议”修改，但每次执行仍需用户在卡片上确认
        "allow_ai_writes": True,
    },
    "ui": {
        "allow_view_actions": True,
        "active_view": "overview",
        "rail_collapsed": False,
    },
    # 画板约束技能：只约束 AI 画板与审查，不参与嘉立创连接（连接由 CLI / MCP 负责）
    "skills": {
        "easyeda_api": {
            "enabled": True,
            # 用户自己的补充约束；为空表示只使用内置技能提示词（见 core/ai.py easyeda_skill_constraint）
            "constraint": "",
        },
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> dict[str, Any]:
    with _lock:
        if SETTINGS_FILE.exists():
            try:
                raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                merged = _deep_merge(DEFAULT_SETTINGS, raw)
            except Exception:
                merged = copy.deepcopy(DEFAULT_SETTINGS)
        else:
            merged = copy.deepcopy(DEFAULT_SETTINGS)
        # 环境变量可覆盖 API Key（不写入磁盘）
        env_key = os.environ.get("PCB_COPILOT_API_KEY", "").strip()
        if env_key:
            merged["ai"]["api_key"] = env_key
        return merged


def save_settings(settings: dict[str, Any]) -> None:
    with _lock:
        to_save = copy.deepcopy(settings)
        # 不把仅来自环境变量的 key 落盘
        env_key = os.environ.get("PCB_COPILOT_API_KEY", "").strip()
        if env_key and to_save.get("ai", {}).get("api_key") == env_key:
            to_save["ai"]["api_key"] = ""
        tmp = SETTINGS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(to_save, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)


def mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "••••••••"
    return f"{key[:4]}••••••••{key[-4:]}"


def provider_by_id(provider_id: str) -> dict[str, Any]:
    for p in PROVIDER_PRESETS:
        if p["id"] == provider_id:
            return p
    return PROVIDER_PRESETS[-1]


def _is_local_url(url: str) -> bool:
    u = (url or "").lower()
    return any(h in u for h in ("127.0.0.1", "localhost", "0.0.0.0", "[::1]"))


def ai_is_configured(settings: dict[str, Any]) -> bool:
    ai = settings.get("ai", {})
    provider = ai.get("provider", "deepseek")
    base = (ai.get("base_url") or "").strip()
    key = (ai.get("api_key") or "").strip()
    model = (ai.get("model") or "").strip()
    if not base or not model:
        return False
    if provider == "ollama":
        return True
    if provider == "custom":
        return bool(key) or _is_local_url(base)
    # 其他云端服务必须提供 key；留空时进入离线演示回答
    return bool(key)


def public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """给前端的配置：绝不返回完整 API Key。"""
    ai = copy.deepcopy(settings.get("ai", {}))
    raw_key = (ai.pop("api_key", "") or "").strip()
    ai["api_key_set"] = bool(raw_key)
    ai["api_key_masked"] = mask_key(raw_key)
    ai["configured"] = ai_is_configured(settings)
    jlc = copy.deepcopy(settings.get("jlc", {}))
    jlc["exe_exists"] = bool(jlc.get("exe_path")) and Path(jlc.get("exe_path")).exists()
    return {
        "ai": ai,
        "jlc": jlc,
        "ui": copy.deepcopy(settings.get("ui", {})),
        "skills": copy.deepcopy(settings.get("skills", {})),
        "demo": {
            "product": APP_FULL_NAME,
            "version": APP_VERSION,
            "data_dir": str(DATA_DIR),
            "base_dir": str(BASE_DIR),
        },
    }