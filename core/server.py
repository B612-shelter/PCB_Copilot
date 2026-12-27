# -*- coding: utf-8 -*-
"""PCB Copilot 本地 HTTP 服务：REST API + SSE + 静态工作台。仅依赖 Python 标准库。"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .ai import (
    AiError,
    easyeda_skill_constraint,
    fetch_balance,
    list_models,
    revise_easyeda_skill_constraint,
    run_agent_chat,
    test_connection,
)
from .board import (
    MIL_TO_MM,
    apply_jlc_drc,
    bom_csv,
    build_bom,
    build_report_markdown,
    finalize_snapshot,
    is_power_net,
)
from .schematic import (
    empty_schematic,
    list_local_documents,
    load_local_sheet,
    normalize_live_schematic,
    parse_live_v3_schematic,
)
from .config import (
    AI_HISTORY_FILE,
    APP_FULL_NAME,
    APP_NAME,
    APP_VERSION,
    BACKUP_DIR,
    BASE_DIR,
    BOARD_CACHE_FILE,
    CHANGES_FILE,
    DATA_DIR,
    EXPORT_DIR,
    NEW_PROJECTS_DIR,
    PROVIDER_PRESETS,
    RUNTIME_FILE,
    STATIC_DIR,
    ai_is_configured,
    load_settings,
    public_settings,
    save_settings,
)
from .demo_board import build_demo_board
from .easyeda_skill import EasyEdaSkillService
from .jlc import JlcBridge, JlcError, normalize_live_selection
from .mcp import JlcMcpClient, McpError
from .inventory import InventoryError, InventoryService
from .lcsc_ai import lcsc_ai_tool, lcsc_status
from .speech import SpeechError, transcribe_wav, voice_status
from .local_project import LocalProjectError, load_local_project

HTML_ESCAPE_RE = re.compile(r"[^\w\u4e00-\u9fff.-]+")
DESIGNATOR_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
# `jlc_mcp` 工具里允许 AI 直接 call 的只读命令白名单（写操作一律走受控变更流程）
MCP_READONLY_PATHS = {
    "doc.api",
    "doc.format",
    "doc.external",
    "session.list",
    "functions",
    "format.validate",
    "doctor",
}
CHANGE_STATUS_LABELS = {
    "pending": "待确认",
    "executing": "执行中",
    "executed": "已执行",
    "failed": "执行失败",
    "cancelled": "已取消",
    "stale": "已失效",
    "undoing": "撤销中",
    "undone": "已撤销",
    "undo_failed": "撤销失败",
}


def _fnum(v: Any) -> float | None:
    try:
        f = float(v)
    except Exception:
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _same_path(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except Exception:
        return False


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _compact_doc(obj: Any, depth: int = 0) -> Any:
    """压缩 API 文档 / MCP 返回，避免工具结果过长（保留关键签名与字段）。"""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k == "example" and isinstance(v, str):
                out[k] = v[:700] + ("…（示例已截断）" if len(v) > 700 else "")
            elif k in ("remarks", "description") and isinstance(v, str) and len(v) > 420:
                out[k] = v[:420] + "…"
            elif k == "typeFields" and isinstance(v, list) and len(v) > 24:
                out[k] = v[:24] + ["…"]
            else:
                out[k] = _compact_doc(v, depth + 1)
        return out
    if isinstance(obj, list):
        return [_compact_doc(x, depth + 1) for x in obj[:25]]
    if isinstance(obj, str) and len(obj) > 1500:
        return obj[:1500] + "…"
    return obj


def _file_fingerprint(p: Path) -> str:
    st = p.stat()
    h = hashlib.sha1()
    try:
        if st.st_size <= 30 * 1024 * 1024:
            h.update(p.read_bytes())
        else:
            h.update(str(st.st_size).encode("ascii"))
    except Exception:
        pass
    return f"{st.st_size}:{st.st_mtime_ns}:{h.hexdigest()[:16]}"


def _project_pcb_fingerprint(project_path: str) -> str:
    """工程 PCB 源文件指纹（用于核验 save() 是否真正落盘）。"""
    if not project_path:
        return ""
    p = Path(project_path)
    if not p.exists():
        return ""
    base = p.parent if p.is_file() else p
    files: list[Path] = []
    pcb_dir = base / "pcb"
    if pcb_dir.is_dir():
        files = sorted(pcb_dir.glob("*.epcb2"))
    if not files and p.is_file():
        files = [p]
    out: list[str] = []
    for f in files:
        try:
            out.append(f"{f.name}:{_file_fingerprint(f)}")
        except Exception:
            continue
    return "|".join(out)


class AppContext:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.settings = load_settings()
        self.bridge = self._make_bridge()
        self.mcp = JlcMcpClient(lambda: self.bridge.resolve_exe())
        self.easyeda_skill = EasyEdaSkillService()
        self.easyeda_skill.set_enabled(self._skill_enabled_setting())
        self.attached_session: dict[str, Any] | None = None
        self.snapshot: dict[str, Any] = {}
        self.state: dict[str, Any] = {
            "selected_component": None,
            "highlighted_net": None,
            "focus": None,
            "preview_change_id": None,
            "live_selection": None,
            "revision": 0,
            "stale": False,
        }
        self._sel_cond = threading.Condition()
        self._sel_refreshing = False
        self._sel_fp = ""
        self._sel_seq = 0
        self._sel_last_kick = 0.0
        self.port = 8765
        self.changes: dict[str, dict[str, Any]] = {}
        self.change_seq = 0
        self._load_changes()
        self.ai_history: dict[str, dict[str, Any]] = {}
        self._load_ai_history()
        # 工程文档清单缓存（嘉立创 list_docs 每次约 2~3 秒；按会话 + 工程身份缓存原始列表，切换 PCB 时只重算当前板）
        self._live_docs_raw: dict[str, Any] | None = None
        self._live_docs_key = ""
        self._live_docs_ts = 0.0
        self.inventory = InventoryService()
        self._load_initial_board()
        self._auto_attach()
        self._auto_reload_local()

    # ---------- 设置 / 桥接 ----------
    def _skill_enabled_setting(self) -> bool:
        cfg = (self.settings.get("skills") or {}).get("easyeda_api")
        if isinstance(cfg, dict):
            return bool(cfg.get("enabled", True))
        if isinstance(cfg, bool):
            return cfg
        return True

    def _make_bridge(self) -> JlcBridge:
        jlc = self.settings.get("jlc") or {}
        return JlcBridge(jlc.get("exe_path") or "", jlc.get("project_dirs") or [])

    def _load_initial_board(self) -> None:
        loaded = None
        cached_source = "jlc"
        if BOARD_CACHE_FILE.exists():
            try:
                cached = json.loads(BOARD_CACHE_FILE.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("components") is not None:
                    loaded = finalize_snapshot(cached)
                    cached_source = str(cached.get("source") or "jlc")
                    if cached_source == "local" or cached.get("offline"):
                        loaded["source"] = "local"
                        loaded["is_demo"] = False
                        loaded["offline"] = True
                        loaded["local_readonly"] = True
                    else:
                        loaded["source"] = "jlc"
                        loaded["is_demo"] = False
            except Exception:
                loaded = None
        if loaded is None:
            loaded = finalize_snapshot(build_demo_board())
            self.state["stale"] = False
        else:
            # 本地离线板图可直接重新读文件，不按“缓存态”禁用；实时板图仍需自动挂接/同步
            self.state["stale"] = cached_source != "local"
        self.snapshot = loaded
        self.state.update({"selected_component": None, "highlighted_net": None, "focus": None})

    @staticmethod
    def _session_title_key(session: dict[str, Any] | None) -> str:
        raw = str((session or {}).get("title") or "").strip()
        if not raw:
            return ""
        return raw.split("|", 1)[0].strip().casefold()

    def _snapshot_matches_session(self, snap: dict[str, Any] | None, session: dict[str, Any] | None) -> bool:
        """判断缓存板图是否就是当前嘉立创会话里的工程（本地工程比对路径，云端工程退化比对标题）。"""
        snap = snap or {}
        session = session or {}
        if snap.get("source") != "jlc" or not session:
            return False
        sp = str(snap.get("project_path") or "").strip()
        ap = str(session.get("path") or "").strip()
        if sp and ap:
            return _same_path(sp, ap)
        st = str(snap.get("title") or "").strip().casefold()
        ss = self._session_title_key(session)
        if st and ss:
            return st == ss or st.startswith(ss) or ss.startswith(st)
        return False

    def _auto_attach(self) -> None:
        """如果上次缓存的工程正好对应一个仍在运行的嘉立创 EDA 会话，自动重新挂接并同步最新板图。"""
        if not self.snapshot or self.snapshot.get("source") != "jlc":
            return
        try:
            sessions = self.bridge.session_list()
        except Exception:
            return
        target = None
        for s in sessions:
            if s.get("status") == "alive" and self._snapshot_matches_session(self.snapshot, s):
                target = s
                break
        if target:
            self.attached_session = target
            try:
                # 缓存快照只用于启动时先展示；一旦对上仍在运行的会话，立即同步最新板图，避免带着“缓存态”去改板
                self.sync_board()
            except Exception:
                pass

    def _auto_reload_local(self) -> None:
        """启动时如果上次是本地离线工程且文件仍在，直接重新解析，保证展示的是磁盘最新内容。"""
        if not self.snapshot or self.snapshot.get("source") != "local":
            return
        path = str(self.snapshot.get("project_path") or "").strip()
        if not path or not Path(path).exists():
            with self.lock:
                self.state["stale"] = True
            notes = self.snapshot.get("notes") if isinstance(self.snapshot.get("notes"), list) else []
            note = "上次打开的本地工程文件已移动或删除，当前显示的是缓存快照；请重新选择工程文件。"
            if note not in notes:
                notes.append(note)
            self.snapshot["notes"] = notes
            return
        try:
            self.load_local(path, save_cache=False)
        except Exception:
            with self.lock:
                self.state["stale"] = True

    def _alive_sessions(self) -> tuple[list[dict[str, Any]], str | None, str | None]:
        exe = self.bridge.resolve_exe()
        if not exe:
            return [], None, "未找到嘉立创 EDA 专业版（lceda-pro.exe）"
        try:
            sessions = self.bridge.session_list()
            alive = [s for s in sessions if s.get("status") == "alive"]
            return alive, exe, None
        except JlcError as ex:
            return [], exe, ex.message
        except Exception as ex:
            return [], exe, str(ex)

    def jlc_status(self, include_projects: bool = False) -> dict[str, Any]:
        alive, exe, error = self._alive_sessions()
        with self.lock:
            attached = self.attached_session
            if attached and not error:
                # 仅在 CLI 正常返回会话列表时确认存活；CLI 临时超时/失败不清空已挂接会话，
                # 否则页面 15 秒轮询遇到一次抖动就会把“已连接”误判成“未连接”。
                current = next((s for s in alive if s["session_id"] == attached.get("session_id")), None)
                if current is None:
                    attached = None
                    self.attached_session = None
                else:
                    attached = current
                    self.attached_session = current
            v = self.bridge.version((attached or {}).get("title") or (alive[0]["title"] if alive else ""))
            snap = self.snapshot
            data: dict[str, Any] = {
                "installed": bool(exe),
                "exe_path": exe or "",
                "configured_exe": (self.settings.get("jlc") or {}).get("exe_path") or "",
                "version": v,
                "sessions": alive,
                "attached_session": attached,
                "connected": bool(attached),
                "new_project_dir": str(NEW_PROJECTS_DIR),
                "sync_error": "",
                "attached_matches_board": bool(
                    attached
                    and snap.get("source") == "jlc"
                    and snap.get("pcb_uuid")
                    and attached.get("path")
                    and snap.get("project_path")
                    and os.path.normcase(os.path.abspath(attached["path"])) == os.path.normcase(os.path.abspath(snap["project_path"]))
                ),
                "error": error,
                "project_dirs": (self.settings.get("jlc") or {}).get("project_dirs") or [],
                "allow_ai_writes": bool((self.settings.get("jlc") or {}).get("allow_ai_writes", True)),
            }
        data["mcp"] = self.mcp.status()
        data["easyeda_skill"] = self.easyeda_skill.status()
        if include_projects:
            try:
                data["recent_projects"] = self.bridge.discover_projects(limit=24)
            except Exception:
                data["recent_projects"] = []
        return data

    def public_settings(self) -> dict[str, Any]:
        pub = public_settings(self.settings)
        pub["providers"] = copy.deepcopy(PROVIDER_PRESETS)
        return pub

    def update_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            cur = copy.deepcopy(self.settings)
            ai_in = body.get("ai") if isinstance(body.get("ai"), dict) else {}
            ai = cur.setdefault("ai", {})
            for k in ("provider", "base_url", "model"):
                if k in ai_in and ai_in[k] is not None:
                    ai[k] = str(ai_in[k]).strip()
            if "temperature" in ai_in and ai_in["temperature"] is not None:
                try:
                    ai["temperature"] = max(0.0, min(2.0, float(ai_in["temperature"])))
                except Exception:
                    pass
            if "max_tokens" in ai_in and ai_in["max_tokens"] is not None:
                try:
                    ai["max_tokens"] = max(128, min(393216, int(ai_in["max_tokens"])))
                except Exception:
                    pass
            if "api_key" in ai_in and isinstance(ai_in["api_key"], str):
                new_key = ai_in["api_key"].strip()
                if new_key and "••" not in new_key:
                    ai["api_key"] = new_key
            if body.get("clear_api_key"):
                ai["api_key"] = ""
            jlc_in = body.get("jlc") if isinstance(body.get("jlc"), dict) else {}
            jlc = cur.setdefault("jlc", {})
            if "exe_path" in jlc_in and jlc_in["exe_path"] is not None:
                jlc["exe_path"] = str(jlc_in["exe_path"]).strip()
            if "project_dirs" in jlc_in:
                dirs = jlc_in["project_dirs"]
                if isinstance(dirs, str):
                    dirs = [d.strip() for d in re.split(r"[\n;]+", dirs) if d.strip()]
                if isinstance(dirs, list):
                    jlc["project_dirs"] = [str(d).strip() for d in dirs if str(d).strip()]
            if "allow_ai_writes" in jlc_in:
                jlc["allow_ai_writes"] = bool(jlc_in["allow_ai_writes"])
            ui_in = body.get("ui") if isinstance(body.get("ui"), dict) else {}
            ui = cur.setdefault("ui", {})
            for k in ("allow_view_actions", "active_view", "rail_collapsed"):
                if k in ui_in:
                    ui[k] = ui_in[k]
            skills_in = body.get("skills") if isinstance(body.get("skills"), dict) else {}
            ea_in = skills_in.get("easyeda_api") if isinstance(skills_in.get("easyeda_api"), dict) else {}
            if "enabled" in ea_in or "constraint" in ea_in:
                skills_cfg = cur.setdefault("skills", {})
                ea_cfg = skills_cfg.setdefault("easyeda_api", {})
                if "enabled" in ea_in:
                    ea_cfg["enabled"] = bool(ea_in["enabled"])
                    self.easyeda_skill.set_enabled(bool(ea_cfg["enabled"]))
                if "constraint" in ea_in:
                    # 只保存用户自己的补充约束；内置规则 / 两个内置 Skill 提示词在 ai.py 里只读注入
                    text = str(ea_in.get("constraint") or "").strip()
                    ea_cfg["constraint"] = text[:60000]
            self.settings = cur
            save_settings(cur)
            self.bridge = self._make_bridge()
            return self.public_settings()

    def _ai_settings_with_override(self, body: dict[str, Any]) -> dict[str, Any]:
        """测试连接 / 拉取模型时允许使用尚未保存的表单值（API Key 留空则沿用已保存值）。"""
        temp = copy.deepcopy(self.settings)
        ai_in = body.get("ai") if isinstance(body, dict) and isinstance(body.get("ai"), dict) else {}
        ai = temp.setdefault("ai", {})
        for k in ("provider", "base_url", "model"):
            if k in ai_in and ai_in[k] is not None:
                ai[k] = str(ai_in[k]).strip()
        if "temperature" in ai_in and ai_in["temperature"] is not None:
            try:
                ai["temperature"] = float(ai_in["temperature"])
            except Exception:
                pass
        if "max_tokens" in ai_in and ai_in["max_tokens"] is not None:
            try:
                ai["max_tokens"] = max(128, min(393216, int(ai_in["max_tokens"])))
            except Exception:
                pass
        if isinstance(ai_in.get("api_key"), str) and ai_in["api_key"].strip() and "••" not in ai_in["api_key"]:
            ai["api_key"] = ai_in["api_key"].strip()
        return temp

    # ---------- 工程级 AI 对话上下文 ----------
    @staticmethod
    def _normalize_project_key(key: Any) -> str:
        raw = str(key or "").strip()
        if not raw:
            return ""
        return re.sub(r"[^A-Za-z0-9_.:-]", "_", raw)[:160]

    def project_key(self, snapshot: dict[str, Any] | None = None) -> str:
        """为当前工程生成稳定的上下文键：同一工程的多块 PCB 共用同一份 AI 上下文。"""
        snap = snapshot if snapshot is not None else self.snapshot
        snap = snap or {}
        if snap.get("source") == "demo" or snap.get("is_demo"):
            return "demo"
        project_uuid = str(snap.get("project_uuid") or "").strip()
        if project_uuid:
            return ("project:" + project_uuid)[:160]
        path = str(snap.get("project_path") or "").strip()
        if path:
            digest = hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()[:20]
            return f"path:{digest}"
        uuid = str(snap.get("pcb_uuid") or "").strip()
        if uuid:
            return ("pcb:" + uuid)[:160]
        title = str(snap.get("title") or "").strip().casefold()
        board = str(snap.get("board") or "").strip().casefold()
        if title or board:
            digest = hashlib.sha1(f"{title}::{board}".encode("utf-8")).hexdigest()[:20]
            return f"name:{digest}"
        return "default"

    def _legacy_project_keys_locked(self) -> list[str]:
        """旧版本按单块 PCB 存对话（pcb:<uuid>）；升级为工程级上下文后用于迁移当前工程的旧记录。"""
        snap = self.snapshot or {}
        keys: list[str] = []
        pcb_uuid = str(snap.get("pcb_uuid") or "").strip()
        if pcb_uuid:
            keys.append(("pcb:" + pcb_uuid)[:160])
        path = str(snap.get("project_path") or "").strip()
        if path:
            digest = hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()[:20]
            keys.append(f"path:{digest}")
        return [k for k in keys if k and k != self.project_key()]

    def _load_ai_history(self) -> None:
        self.ai_history = {}
        if not AI_HISTORY_FILE.exists():
            return
        try:
            raw = json.loads(AI_HISTORY_FILE.read_text(encoding="utf-8"))
            projects = raw.get("projects") if isinstance(raw, dict) else None
            if not isinstance(projects, dict):
                return
            for key, rec in projects.items():
                k = self._normalize_project_key(key)
                if not k or not isinstance(rec, dict):
                    continue
                msgs = rec.get("messages") if isinstance(rec.get("messages"), list) else []
                self.ai_history[k] = {
                    "updated_at": str(rec.get("updated_at") or ""),
                    "messages": [m for m in msgs if isinstance(m, dict)],
                }
        except Exception:
            self.ai_history = {}

    def _save_ai_history(self) -> None:
        try:
            # 只保留最近活跃的 40 个工程，避免文件无限增长
            items = sorted(
                self.ai_history.items(),
                key=lambda kv: str((kv[1] or {}).get("updated_at") or ""),
                reverse=True,
            )[:40]
            self.ai_history = dict(items)
            payload = {"version": 1, "projects": self.ai_history}
            tmp = AI_HISTORY_FILE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(AI_HISTORY_FILE)
        except Exception:
            pass

    @staticmethod
    def _clean_ai_history_messages(raw: Any) -> list[dict[str, Any]]:
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for m in raw:
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            ts = m.get("ts")
            try:
                ts = float(ts) if ts is not None else time.time()
            except Exception:
                ts = time.time()
            mid = str(m.get("id") or "")[:64]
            content = str(m.get("content") or "")[:24000]
            if role == "user":
                if not content.strip():
                    continue
                out.append({"id": mid, "role": "user", "content": content, "ts": ts})
                continue
            tools = []
            for t in (m.get("tools") if isinstance(m.get("tools"), list) else [])[-60:]:
                if not isinstance(t, dict):
                    continue
                tools.append({
                    "id": str(t.get("id") or "")[:64],
                    "name": str(t.get("name") or "")[:80],
                    "label": str(t.get("label") or "")[:120],
                    "status": str(t.get("status") or "done")[:24],
                    "summary": str(t.get("summary") or "")[:600],
                    "changeId": str(t.get("changeId") or "")[:64],
                })
            err = m.get("error") if isinstance(m.get("error"), dict) else None
            if err:
                err = {
                    "message": str(err.get("message") or "")[:800],
                    "code": str(err.get("code") or "")[:60],
                    "detail": str(err.get("detail") or "")[:1200],
                    "hint": str(err.get("hint") or "")[:800],
                }
            change_ids = [str(x)[:64] for x in (m.get("changeIds") if isinstance(m.get("changeIds"), list) else [])[-30:]]
            out.append({
                "id": mid,
                "role": "assistant",
                "content": content,
                "thinking": str(m.get("thinking") or "")[:4000],
                "tools": tools,
                "changeIds": change_ids,
                "error": err,
                "stopped": bool(m.get("stopped")),
                "offline": bool(m.get("offline")),
                "ts": ts,
            })
        # 保留最近 80 条；若体积过大再从头裁剪，始终尽量保留最新上下文
        if len(out) > 80:
            out = out[-80:]
        while len(out) > 2 and len(json.dumps(out, ensure_ascii=False)) > 700_000:
            out = out[2:] if len(out) > 2 else out[1:]
        return out

    def get_ai_history(self, project_key: Any = None) -> dict[str, Any]:
        key = self._normalize_project_key(project_key) or self.project_key()
        migrated = False
        with self.lock:
            rec = self.ai_history.get(key)
            if not rec and key == self.project_key():
                for legacy in self._legacy_project_keys_locked():
                    cand = self.ai_history.get(legacy)
                    msgs = cand.get("messages") if isinstance(cand, dict) else None
                    if isinstance(msgs, list) and msgs:
                        rec = copy.deepcopy(cand)
                        self.ai_history[key] = rec
                        migrated = True
                        break
            rec = copy.deepcopy(rec or {})
        if migrated:
            self._save_ai_history()
        return {
            "project_key": key,
            "messages": rec.get("messages") if isinstance(rec.get("messages"), list) else [],
            "updated_at": rec.get("updated_at") or "",
        }

    def save_ai_history(self, project_key: Any, messages: Any) -> dict[str, Any]:
        key = self._normalize_project_key(project_key) or self.project_key()
        cleaned = self._clean_ai_history_messages(messages)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with self.lock:
            self.ai_history[key] = {"updated_at": now, "messages": cleaned}
            self._save_ai_history()
        return {"project_key": key, "count": len(cleaned), "updated_at": now}

    # ---------- 状态 ----------
    def state_dict(self) -> dict[str, Any]:
        with self.lock:
            attached = self.attached_session
            return {
                "selected_component": self.state.get("selected_component"),
                "highlighted_net": self.state.get("highlighted_net"),
                "focus": self.state.get("focus"),
                "preview_change_id": self.state.get("preview_change_id"),
                "live_selection": copy.deepcopy(self.state.get("live_selection")),
                "revision": self.state.get("revision", 0),
                "stale": bool(self.state.get("stale")),
                "source": self.snapshot.get("source"),
                "is_demo": bool(self.snapshot.get("source") == "demo"),
                "connected": bool(attached),
                "attached_session": attached,
                "ai_configured": ai_is_configured(self.settings),
                "allow_view_actions": bool((self.settings.get("ui") or {}).get("allow_view_actions", True)),
                "synced_at": self.snapshot.get("synced_at"),
                "project_key": self.project_key(),
                "project_title": self.snapshot.get("title") or "",
            }

    def board_payload(self) -> dict[str, Any]:
        with self.lock:
            return {"snapshot": self.snapshot, "state": self.state_dict()}

    # ---------- 嘉立创 EDA 当前选中（实时联动） ----------
    def _live_selection_enabled_locked(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        attached = dict(self.attached_session) if self.attached_session else None
        snap = self.snapshot if attached and (self.snapshot or {}).get("source") == "jlc" else None
        return attached, snap

    def _reset_live_selection_state_locked(self) -> None:
        self._sel_fp = ""
        self._sel_last_kick = 0.0

    def _selection_error_payload_locked(self, message: str) -> dict[str, Any]:
        self._sel_seq += 1
        return {
            "connected": True, "available": True, "reason": "", "active_document_type": None,
            "active_document_uuid": "", "pcb_uuid": "", "pcb_name": "", "items": [], "count": 0,
            "summary": "", "nets": [], "designators": [], "selected_component": None,
            "error": message, "seq": self._sel_seq, "ts": time.time(),
        }

    def _do_live_selection_refresh(self, attached: dict[str, Any], snap: dict[str, Any], busy_timeout: float) -> None:
        sid = str(attached.get("session_id") or "")
        try:
            raw = self.bridge.get_selection(sid, busy_timeout=busy_timeout)
            if isinstance(raw, dict) and raw.get("available") is not False:
                raw_pcb = str(raw.get("pcb_uuid") or "")
                snap_pcb = str(snap.get("pcb_uuid") or "")
                if raw_pcb and snap_pcb and raw_pcb != snap_pcb:
                    raw = {**raw, "available": False, "reason": "pcb_mismatch", "primitives": []}
            sel = normalize_live_selection(raw, snap)
            fp = str(sel.pop("fingerprint", ""))
            with self.lock:
                if (not self.attached_session or self.attached_session.get("session_id") != sid
                        or self.snapshot is not snap):
                    return
                if fp != self._sel_fp:
                    self._sel_seq += 1
                    sel["seq"] = self._sel_seq
                    self._sel_fp = fp
                    self._bump(selected_component=sel.get("selected_component"), live_selection=sel)
        except JlcError as ex:
            if ex.code == "BUSY":
                return
            with self.lock:
                if (self.state.get("live_selection") is None and self.attached_session
                        and self.snapshot is snap):
                    payload = self._selection_error_payload_locked(ex.message)
                    self._sel_fp = ""
                    self._bump(live_selection=payload)
        except Exception as ex:
            with self.lock:
                if (self.state.get("live_selection") is None and self.attached_session
                        and self.snapshot is snap):
                    payload = self._selection_error_payload_locked(f"读取嘉立创选中失败：{ex}")
                    self._sel_fp = ""
                    self._bump(live_selection=payload)
        finally:
            with self._sel_cond:
                self._sel_refreshing = False
                self._sel_cond.notify_all()

    def refresh_live_selection(self, *, blocking: bool = True, busy_timeout: float = 0.06,
                               max_wait: float = 1.5) -> None:
        """刷新嘉立创 EDA 当前选中对象；blocking=True 时供聊天前同步读取，失败/CLI 忙时使用已有缓存。"""
        with self._sel_cond:
            if self._sel_refreshing:
                if not blocking:
                    return
                deadline = time.time() + max(0.0, max_wait)
                while self._sel_refreshing:
                    remain = deadline - time.time()
                    if remain <= 0:
                        break
                    self._sel_cond.wait(min(remain, 0.15))
                return
            with self.lock:
                attached, snap = self._live_selection_enabled_locked()
            if not attached or snap is None:
                return
            self._sel_refreshing = True
            self._sel_last_kick = time.time()
        if blocking:
            self._do_live_selection_refresh(attached, snap, busy_timeout)
        else:
            threading.Thread(target=self._do_live_selection_refresh, args=(attached, snap, busy_timeout), daemon=True).start()

    def trigger_live_selection_refresh(self) -> bool:
        """前端轮询触发：后台刷新、立即返回；同一时间只允许一个刷新任务，避免阻塞主流程。"""
        now = time.time()
        with self._sel_cond:
            if self._sel_refreshing or now - self._sel_last_kick < 0.55:
                return False
            with self.lock:
                attached, snap = self._live_selection_enabled_locked()
            if not attached or snap is None:
                return False
            self._sel_refreshing = True
            self._sel_last_kick = now
        threading.Thread(target=self._do_live_selection_refresh, args=(attached, snap, 0.03), daemon=True).start()
        return True

    # ---------- 多 PCB / 多原理图 / 多图页 ----------
    @staticmethod
    def _normalize_live_docs(raw: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
        sch_map: dict[str, dict[str, Any]] = {}
        for s in raw.get("schematics") or []:
            if not isinstance(s, dict):
                continue
            su = str(s.get("uuid") or "")
            if not su:
                continue
            sch_map[su] = {
                "uuid": su,
                "name": str(s.get("name") or "原理图"),
                "board": str(s.get("board") or ""),
                "sheets": [],
            }
        pages = [p for p in (raw.get("pages") or []) if isinstance(p, dict)]
        for i, p in enumerate(pages):
            su = str(p.get("schematic_uuid") or "")
            if not su:
                su = next(iter(sch_map.keys()), "schematic-default")
                if su not in sch_map:
                    sch_map[su] = {"uuid": su, "name": "原理图", "board": "", "sheets": []}
            if su not in sch_map:
                sch_map[su] = {
                    "uuid": su,
                    "name": str(p.get("schematic_name") or "原理图"),
                    "board": "",
                    "sheets": [],
                }
            if not sch_map[su].get("name") or sch_map[su]["name"] == "原理图":
                if p.get("schematic_name"):
                    sch_map[su]["name"] = str(p.get("schematic_name"))
            sh = {
                "uuid": str(p.get("uuid") or ""),
                "id": str(p.get("uuid") or ""),
                "title": str(p.get("title") or p.get("name") or f"图页 {i + 1}"),
                "name": str(p.get("title") or p.get("name") or f"图页 {i + 1}"),
                "schematic_uuid": su,
                "schematic_name": sch_map[su]["name"],
                "index": int(p.get("index") or i),
                "file": "",
            }
            sh["label"] = f'{sch_map[su]["name"]} · {sh["title"]}'
            sch_map[su]["sheets"].append(sh)
        schematics = list(sch_map.values())
        for s in schematics:
            s["sheets"].sort(key=lambda x: int(x.get("index") or 0))
            for idx, sh in enumerate(s["sheets"]):
                sh["index"] = idx
        all_sheets = [sh for s in schematics for sh in s["sheets"]]
        active_pcb = str(snap.get("pcb_uuid") or "")
        pcbs = []
        for p in raw.get("pcbs") or []:
            if not isinstance(p, dict) or not p.get("uuid"):
                continue
            pcbs.append({
                "uuid": str(p.get("uuid")),
                "name": str(p.get("name") or p.get("title") or "PCB"),
                "title": str(p.get("title") or p.get("name") or "PCB"),
                "board": str(p.get("board") or ""),
                "zIndex": 0,
                "file": "",
            })
        proj = raw.get("project") if isinstance(raw.get("project"), dict) else {}
        return {
            "ok": True,
            "format": "jlc",
            "source": "jlc",
            "project_name": str(proj.get("name") or snap.get("title") or "未命名工程"),
            "project_uuid": str(proj.get("uuid") or snap.get("project_uuid") or ""),
            "file_path": str(snap.get("project_path") or ""),
            "pcbs": pcbs,
            "schematics": schematics,
            "sheets": all_sheets,
            "current_pcb_uuid": active_pcb,
            "note": "" if all_sheets else "当前工程里没有找到原理图（可能只包含 PCB）。",
        }

    @staticmethod
    def _live_docs_cache_key(attached: dict[str, Any] | None, snap: dict[str, Any]) -> str:
        sid = str((attached or {}).get("session_id") or "")
        return f"{sid}|{snap.get('project_uuid') or ''}|{snap.get('title') or ''}"

    def project_docs(self, force: bool = False) -> dict[str, Any]:
        with self.lock:
            snap = dict(self.snapshot or {})
            attached = dict(self.attached_session) if self.attached_session else None
            cache_key = self._live_docs_cache_key(attached, snap) if attached else ""
            cached_raw = None
            if attached and self._live_docs_raw is not None and self._live_docs_key == cache_key:
                if (time.time() - self._live_docs_ts) < 120.0:
                    cached_raw = self._live_docs_raw
        if snap.get("source") == "local" and snap.get("project_path"):
            try:
                docs = list_local_documents(snap["project_path"])
                docs["source"] = "local"
                docs["active_pcb_uuid"] = str(snap.get("pcb_uuid") or "")
                docs["current_pcb_uuid"] = docs["active_pcb_uuid"]
                return docs
            except LocalProjectError as ex:
                return {
                    "ok": True, "format": "local", "source": "local",
                    "project_name": snap.get("title") or "", "project_uuid": snap.get("project_uuid") or "",
                    "file_path": snap.get("project_path") or "", "pcbs": [], "schematics": [], "sheets": [],
                    "current_pcb_uuid": str(snap.get("pcb_uuid") or ""),
                    "note": f"读取工程文档清单失败：{ex.message}",
                }
        if attached and attached.get("session_id"):
            if cached_raw is not None:
                return self._normalize_live_docs(cached_raw, snap)
            try:
                if force:
                    alive, _exe, _err = self._alive_sessions()
                    current = next((s for s in alive if s["session_id"] == attached["session_id"]), None)
                    if current:
                        with self.lock:
                            self.attached_session = current
                        attached = current
                raw = self.bridge.list_docs(attached["session_id"])
                if isinstance(raw, dict):
                    with self.lock:
                        self._live_docs_raw = copy.deepcopy(raw)
                        self._live_docs_key = cache_key
                        self._live_docs_ts = time.time()
                    return self._normalize_live_docs(raw, snap)
            except Exception as ex:
                return {
                    "ok": True, "format": "jlc", "source": "jlc",
                    "project_name": snap.get("title") or "", "project_uuid": snap.get("project_uuid") or "",
                    "file_path": str(snap.get("project_path") or ""), "pcbs": [], "schematics": [], "sheets": [],
                    "current_pcb_uuid": str(snap.get("pcb_uuid") or ""),
                    "note": f"读取嘉立创工程文档清单失败：{ex}",
                }
        # 未连接实时会话：先按当前快照展示一块 PCB，不伪造不存在的原理图
        pcbs = []
        if snap.get("pcb_uuid") and snap.get("source") == "jlc":
            pcbs.append({
                "uuid": str(snap.get("pcb_uuid")), "name": str(snap.get("pcb_name") or "PCB1"),
                "title": str(snap.get("pcb_name") or "PCB1"), "board": str(snap.get("board_name") or ""),
                "zIndex": 0, "file": "",
            })
        return {
            "ok": True, "format": "cached", "source": str(snap.get("source") or ""),
            "project_name": snap.get("title") or "", "project_uuid": snap.get("project_uuid") or "",
            "file_path": snap.get("project_path") or "", "pcbs": pcbs, "schematics": [], "sheets": [],
            "current_pcb_uuid": str(snap.get("pcb_uuid") or ""),
            "note": "当前是缓存快照，未连接嘉立创实时会话；连接后可列出工程内全部 PCB 与原理图。" if snap.get("source") == "jlc" else "当前工程没有可列出的文档。",
        }

    def project_docs_for_ai(self) -> dict[str, Any]:
        """AI 对话注入用的轻量文档清单：优先用已缓存的工程列表，绝不因嘉立创 CLI 慢而阻塞提问。"""
        with self.lock:
            snap = dict(self.snapshot or {})
            attached = dict(self.attached_session) if self.attached_session else None
            raw = None
            if attached and self._live_docs_raw is not None:
                if self._live_docs_key == self._live_docs_cache_key(attached, snap):
                    raw = self._live_docs_raw
        if snap.get("source") == "demo":
            return {}
        if snap.get("source") == "local" and snap.get("project_path"):
            try:
                return self.project_docs()
            except Exception:
                pass
        if raw is not None:
            try:
                return self._normalize_live_docs(raw, snap)
            except Exception:
                pass
        pcbs = []
        if snap.get("pcb_uuid"):
            pcbs.append({
                "uuid": str(snap.get("pcb_uuid")),
                "name": str(snap.get("pcb_name") or "PCB1"),
                "title": str(snap.get("pcb_name") or "PCB1"),
                "board": str(snap.get("board_name") or snap.get("board") or ""),
            })
        return {
            "ok": True,
            "format": "jlc" if snap.get("source") == "jlc" else "cached",
            "source": str(snap.get("source") or ""),
            "project_name": str(snap.get("title") or ""),
            "project_uuid": str(snap.get("project_uuid") or ""),
            "pcbs": pcbs,
            "schematics": [],
            "sheets": [],
            "current_pcb_uuid": str(snap.get("pcb_uuid") or ""),
        }

    def schematic_page(self, page_uuid: str = "") -> dict[str, Any]:
        docs = self.project_docs()
        sheets = docs.get("sheets") or []
        target = str(page_uuid or "").strip()
        sheet = next((s for s in sheets if str(s.get("uuid")) == target), None) if target else None
        if sheet is None and sheets:
            sheet = sheets[0]
        if not sheet:
            return empty_schematic({"id": target, "uuid": target}, docs.get("note") or "当前工程里没有可显示的原理图。", docs.get("source") or "")
        if docs.get("source") == "local":
            try:
                return load_local_sheet(str(docs.get("file_path") or ""), str(sheet.get("uuid") or ""))
            except LocalProjectError as ex:
                return empty_schematic(sheet, ex.message, "local")
            except Exception as ex:
                return empty_schematic(sheet, f"解析原理图失败：{ex}", "local")
        if docs.get("source") == "jlc":
            with self.lock:
                attached = dict(self.attached_session) if self.attached_session else None
            if not attached:
                return empty_schematic(sheet, "连接嘉立创 EDA 专业版后，才会实时读取这张原理图（只读）。", "jlc")
            sid = attached["session_id"]
            page_id = str(sheet.get("uuid") or "")
            # 首选：实时页面 DOCHEAD 源码 + 工程导出 .epro2 中的真实 SYMBOL/DEVICE 图形
            try:
                live = self.bridge.capture_live_schematic(sid, page_id)
                source_txt = str(live.get("source") or "")
                export_bytes = None
                pf = live.get("project_file")
                if isinstance(pf, dict) and pf.get("base64"):
                    try:
                        export_bytes = base64.b64decode(str(pf.get("base64") or ""))
                    except Exception:
                        export_bytes = None
                if source_txt and export_bytes:
                    meta = {
                        "project_name": str(docs.get("project_name") or attached.get("title") or "").split(" | ")[0],
                        "page_count": len(sheets),
                    }
                    exact = parse_live_v3_schematic(source_txt, export_bytes, sheet=sheet, meta=meta)
                    if exact.get("available") and exact.get("engine") == "v3-export":
                        return exact
            except Exception:
                pass
            # 降级：旧版图元抓取（工程导出不可用时至少保留可读图页）
            try:
                raw = self.bridge.capture_schematic(sid, page_id)
                return normalize_live_schematic(raw, sheet)
            except Exception as ex:
                return empty_schematic(sheet, f"实时读取原理图失败：{ex}", "jlc")
        return empty_schematic(sheet, docs.get("note") or "当前状态无法读取原理图。", str(docs.get("source") or ""))

    def select_pcb(self, pcb_uuid: str) -> dict[str, Any]:
        target = str(pcb_uuid or "").strip()
        if not target:
            raise JlcError("缺少 PCB UUID", "BAD_REQUEST")
        with self.lock:
            snap = dict(self.snapshot or {})
            attached = dict(self.attached_session) if self.attached_session else None
        if snap.get("source") == "local" and snap.get("project_path"):
            payload = self.load_local(str(snap.get("project_path") or ""), pcb_uuid=target)
            return {"ok": True, "board": payload, "docs": self.project_docs()}
        if attached:
            docs = self.project_docs()
            known = [str(p.get("uuid") or "") for p in (docs.get("pcbs") or []) if isinstance(p, dict)]
            if known and target not in known:
                raise JlcError("当前工程中没有找到这块 PCB 文档（可能已被删除或重命名），请刷新工程版图列表后重试。", "PCB_NOT_FOUND")
            payload = self.sync_board(pcb_uuid=target)
            return {"ok": True, "board": payload, "docs": self.project_docs()}
        raise JlcError("当前是缓存快照，请先连接嘉立创 EDA 后再切换 PCB 文档。", "NO_SESSION")

    def _save_cache(self) -> None:
        try:
            snap = copy.deepcopy(self.snapshot)
            tmp = BOARD_CACHE_FILE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
            tmp.replace(BOARD_CACHE_FILE)
        except Exception:
            pass

    def _bump(self, **state_updates: Any) -> None:
        self.state.update(state_updates)
        self.state["revision"] = int(self.state.get("revision", 0)) + 1

    # ---------- 板图来源 ----------
    def load_demo(self) -> dict[str, Any]:
        with self.lock:
            self.snapshot = finalize_snapshot(build_demo_board())
            self._reset_live_selection_state_locked()
            self._bump(selected_component=None, highlighted_net=None, focus=None, preview_change_id=None,
                       live_selection=None, stale=False)
            # 主动切回演示板时清掉真实板图缓存，下次启动仍默认展示演示板
            try:
                BOARD_CACHE_FILE.unlink(missing_ok=True)
            except Exception:
                pass
            return self.board_payload()

    def load_local(self, path: str, save_cache: bool = True, pcb_uuid: str | None = None) -> dict[str, Any]:
        """离线只读打开本地 .eprj3 / .eprj2 工程：不依赖嘉立创 EDA，不修改工程文件。"""
        raw_path = str(path or "").strip()
        if not raw_path:
            raise JlcError("请选择 .eprj3 或 .eprj2 工程文件。", "BAD_REQUEST")
        try:
            snap = load_local_project(raw_path, pcb_uuid=pcb_uuid)
        except LocalProjectError as ex:
            raise JlcError(ex.message, ex.code or "LOCAL_PARSE_ERROR") from ex
        except Exception as ex:
            raise JlcError(f"离线读取工程失败：{ex}", "LOCAL_PARSE_ERROR") from ex
        with self.lock:
            self.snapshot = snap
            # 切换到离线只读板图时先取消嘉立创会话挂接，避免“已连接却读到本地快照”的歧义；
            # 嘉立创编辑器本身不受影响，需要实时联动时在连接页重新连接即可。
            self.attached_session = None
            self._reset_live_selection_state_locked()
            self._bump(selected_component=None, highlighted_net=None, focus=None, preview_change_id=None,
                       live_selection=None, stale=False)
            if save_cache:
                self._save_cache()
            return self.board_payload()

    def attach_session(self, session_id: str, sync: bool = True) -> tuple[dict[str, Any], dict[str, Any] | None]:
        sid = (session_id or "").strip()
        if not sid:
            raise JlcError("缺少会话 ID", "BAD_REQUEST")
        alive, _exe, err = self._alive_sessions()
        if err:
            raise JlcError(err, "NOT_INSTALLED")
        target = next((s for s in alive if s["session_id"] == sid), None)
        if not target:
            raise JlcError("找不到仍在运行的嘉立创 EDA 会话，请刷新会话列表后重试。", "NO_SESSION")
        with self.lock:
            self.attached_session = target
            need_sync = bool(sync)
        board_payload: dict[str, Any] | None = None
        sync_error = ""
        if need_sync:
            try:
                # 连接成功后总是自动同步一次最新板图：既清掉启动时的“缓存态”，
                # 也保证断开期间在嘉立创里改过的内容不会让 AI 基于旧快照判断。
                board_payload = self.sync_board()
            except JlcError as ex:
                sync_error = ex.message
        status = self.jlc_status()
        if sync_error:
            status["sync_error"] = sync_error
        return status, board_payload

    def disconnect_session(self) -> dict[str, Any]:
        with self.lock:
            self.attached_session = None
            self._reset_live_selection_state_locked()
            self._bump(selected_component=None, preview_change_id=None, live_selection=None)
        return self.jlc_status()

    def pick_project_file(self, initial: str | None = None) -> dict[str, Any]:
        """在用户桌面弹出系统文件选择框，返回选中的工程绝对路径（取消时 path 为空）。"""
        helper = BASE_DIR / "core" / "pick_project.py"
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            cand = exe.with_name("python.exe")
            if cand.exists():
                exe = cand
        cmd = [str(exe), str(helper)]
        if initial:
            cmd += ["--initial", str(initial)]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=600, creationflags=flags)
        except subprocess.TimeoutExpired:
            return {"path": "", "cancelled": True}
        except Exception as ex:
            return {"path": "", "error": f"打开文件选择框失败：{ex}"}
        lines = [line for line in proc.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
        if not lines:
            err = proc.stderr.decode("utf-8", "replace").strip()
            return {"path": "", "error": err[:300] or "文件选择框未返回结果"}
        try:
            data = json.loads(lines[-1])
        except Exception as ex:
            return {"path": "", "error": f"文件选择框返回异常：{ex}"}
        if not data.get("ok"):
            return {"path": "", "error": str(data.get("error") or "打开文件选择框失败")}
        return {"path": str(data.get("path") or "")}

    def open_jlc(self, path: str | None = None, headless: bool = False) -> dict[str, Any]:
        path = (path or "").strip() or None
        if path:
            p = Path(path)
            if not p.exists():
                raise JlcError(f"工程文件不存在：{path}", "NOT_FOUND")
            # 同一工程已经在某个运行中的会话里打开时直接复用：嘉立创 EDA 不允许同一工程被两个会话同时打开
            alive, _exe, _err = self._alive_sessions()
            norm = os.path.normcase(os.path.abspath(str(p)))
            existing = next((s for s in alive if s.get("path") and os.path.normcase(os.path.abspath(s["path"])) == norm), None)
            if existing:
                return {"session": existing, "path": path, "reused": True}
        res = self.bridge.open_project(path, headless=headless)
        # 给编辑器一点时间注册会话标题
        time.sleep(0.6)
        alive, _exe, _err = self._alive_sessions()
        sess = next((s for s in alive if s["session_id"] == res["session_id"]), None)
        return {"session": sess or {"session_id": res["session_id"], "status": "alive", "path": path or "", "title": "", "headless": headless, "origin": "cli"}, "path": path, "reused": False}

    def create_new_project(self, name: str, parent_dir: str = "", description: str = "") -> dict[str, Any]:
        """同时新建嘉立创同名空白工程（默认带 Board1/Schematic1/PCB1）与本地工程目录。"""
        nm = str(name or "").strip()
        if not nm:
            raise JlcError("请输入新工程名称。", "BAD_REQUEST")
        if len(nm) > 50:
            raise JlcError("工程名称太长，请控制在 50 个字符以内。", "BAD_REQUEST")
        bad_chars = set('\\/:*?"<>|')
        if any(ch in bad_chars for ch in nm) or nm in (".", "..") or nm.endswith(".") or nm.endswith(" "):
            raise JlcError('工程名称不能包含 \\ / : * ? " < > | 等字符，也不能以点或空格结尾。', "BAD_REQUEST")
        if nm.upper() in {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "LPT1", "LPT2", "LPT3"}:
            raise JlcError("这个名称是系统保留名，请换一个工程名称。", "BAD_REQUEST")

        root_raw = str(parent_dir or "").strip() or str(NEW_PROJECTS_DIR)
        try:
            root = Path(root_raw).expanduser().resolve()
        except Exception as ex:
            raise JlcError(f"本地保存目录无效：{ex}", "BAD_REQUEST") from ex
        target = root / nm
        if target.exists():
            if target.is_file():
                raise JlcError(f"本地保存位置已存在同名文件：{target}", "LOCAL_DIR_EXISTS")
            try:
                has_files = any(target.iterdir())
            except Exception:
                has_files = True
            if has_files:
                raise JlcError(f"本地目录已存在且不为空：{target}。请换一个工程名称，或先整理该目录。", "LOCAL_DIR_EXISTS")
        if not root.exists() or not root.is_dir():
            try:
                root.mkdir(parents=True, exist_ok=True)
            except Exception as ex:
                raise JlcError(f"无法创建本地保存目录：{ex}", "BAD_REQUEST") from ex

        alive, exe, err = self._alive_sessions()
        if not exe:
            raise JlcError(err or "未找到嘉立创 EDA 专业版（lceda-pro.exe），无法新建嘉立创工程。", "NOT_INSTALLED")
        with self.lock:
            attached = dict(self.attached_session) if self.attached_session else None
        session = None
        if attached:
            session = next((s for s in alive if s["session_id"] == attached.get("session_id")), None)
        if session is None:
            session = next((s for s in alive if not s.get("headless")), None) or (alive[0] if alive else None)

        created_session = False
        if session is None:
            try:
                opened = self.open_jlc(None, headless=False)
            except JlcError:
                raise
            except Exception as ex:
                raise JlcError(f"启动嘉立创 EDA 失败：{ex}", "JLC_OPEN_FAILED") from ex
            session = opened.get("session") or {}
            created_session = True
            if not session.get("session_id"):
                raise JlcError("已启动嘉立创 EDA，但没有拿到可用的会话，请稍后重试。", "NO_SESSION")
            time.sleep(0.8)
        sid = str(session.get("session_id") or "")
        if not sid:
            raise JlcError("没有可用的嘉立创 EDA 会话。", "NO_SESSION")

        try:
            raw = self.bridge.create_project(sid, nm, description or "")
        except JlcError:
            raise
        except Exception as ex:
            raise JlcError(f"嘉立创新建工程失败：{ex}", "JLC_CREATE_FAILED") from ex
        project_uuid = str(raw.get("project_uuid") or "")
        if not raw.get("ok"):
            extra = f"（嘉立创工程 UUID：{project_uuid}，可到嘉立创工程列表手动打开）" if project_uuid else ""
            raise JlcError(str(raw.get("error") or "嘉立创新建工程失败") + extra, "JLC_OPEN_FAILED" if project_uuid else "JLC_CREATE_FAILED")

        # 嘉立创侧已成功：建立本地工程目录，保存空白工程导出备份（.epro2）与工程清单
        local_created = False
        backup_path: Path | None = None
        try:
            target.mkdir(parents=True, exist_ok=True)
            local_created = True
            ef = raw.get("export_file")
            if isinstance(ef, dict) and ef.get("base64"):
                try:
                    data = base64.b64decode(str(ef.get("base64") or ""))
                    if data:
                        fname = Path(str(ef.get("name") or f"{nm}.epro2")).name
                        if not fname.lower().endswith(".epro2"):
                            fname = f"{nm}.epro2"
                        backup_path = target / fname
                        backup_path.write_bytes(data)
                except Exception:
                    backup_path = None
        except Exception as ex:
            raise JlcError(f"嘉立创工程已创建，但本地工程目录创建失败：{ex}", "LOCAL_CREATE_FAILED") from ex

        # 刷新会话并挂接到新工程（后续板图/原理图都实时读取新工程）
        alive2, _exe2, _err2 = self._alive_sessions()
        cur_sess = next((s for s in alive2 if s.get("session_id") == sid), None) or session
        with self.lock:
            self.attached_session = cur_sess
            self.state["preview_change_id"] = None
            self.state["selected_component"] = None
            self.state["highlighted_net"] = None

        sync_error = ""
        board_payload: dict[str, Any] | None = None
        try:
            board_payload = self.sync_board()
        except Exception as ex:
            sync_error = str(ex)

        docs = self.project_docs()
        proj = raw.get("project") if isinstance(raw.get("project"), dict) else {}
        board = raw.get("board") if isinstance(raw.get("board"), dict) else {}
        manifest = {
            "schema": "pcb-copilot.project-manifest/v1",
            "name": nm,
            "description": str(description or ""),
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "local_dir": str(target),
            "jlc": {
                "project_uuid": project_uuid,
                "friendly_name": str(proj.get("friendlyName") or nm),
                "full_name": str(proj.get("name") or ""),
                "board_name": str(board.get("name") or ""),
                "pcb_uuid": str(board.get("pcb_uuid") or ""),
                "pcb_name": str(board.get("pcb_name") or ""),
                "schematic_uuid": str(board.get("schematic_uuid") or ""),
                "schematic_name": str(board.get("schematic_name") or ""),
                "page_uuid": str(board.get("page_uuid") or ""),
            },
            "backup_file": backup_path.name if backup_path else "",
            "note": "本地工程目录由 PCB Copilot「新建工程」同步创建；工程本体位于嘉立创 EDA 云端，backup_file 为创建后导出的空白工程备份。",
        }
        manifest_path = target / "project.json"
        try:
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

        try:
            jlc_cfg = self.settings.setdefault("jlc", {})
            dirs = jlc_cfg.get("project_dirs")
            if not isinstance(dirs, list):
                dirs = []
            rs = str(root)
            if rs not in dirs:
                dirs.append(rs)
                jlc_cfg["project_dirs"] = dirs
                save_settings(self.settings)
                self.bridge.project_dirs = dirs
        except Exception:
            pass

        status = self.jlc_status()
        return {
            "ok": True,
            "name": nm,
            "local_dir": str(target),
            "local_created": local_created,
            "manifest_file": str(manifest_path),
            "backup_file": str(backup_path) if backup_path else "",
            "jlc": {
                "project_uuid": project_uuid,
                "friendly_name": str(proj.get("friendlyName") or nm),
                "full_name": str(proj.get("name") or ""),
                "board": board,
                "boards": raw.get("boards") or [],
            },
            "board": board_payload,
            "docs": docs,
            "status": status,
            "sync_error": sync_error,
            "created_session": created_session,
        }

    def sync_board(self, pcb_uuid: str | None = None) -> dict[str, Any]:
        with self.lock:
            attached = self.attached_session
            current_snap = self.snapshot or {}
        # 本地离线工程：不连接 EDA 时“同步板图”= 重新读取磁盘工程文件（只读）
        if not attached and current_snap.get("source") == "local":
            lpath = str(current_snap.get("project_path") or "").strip()
            if not lpath or not Path(lpath).exists():
                raise JlcError("本地工程文件已被移动或删除，请重新选择工程文件打开。", "LOCAL_FILE_MISSING")
            keep_pcb = str(pcb_uuid or current_snap.get("pcb_uuid") or "").strip() or None
            return self.load_local(lpath, pcb_uuid=keep_pcb)
        if not attached:
            raise JlcError("尚未连接嘉立创 EDA 会话，请先在连接中心连接一个会话，或离线打开本地 .eprj3 / .eprj2 工程。", "NO_SESSION")
        sid = attached["session_id"]
        # 刷新会话信息；如果会话已关闭给出明确提示
        alive, _exe, err = self._alive_sessions()
        if err:
            raise JlcError(err, "CLI_ERROR")
        current = next((s for s in alive if s["session_id"] == sid), None)
        if not current:
            with self.lock:
                self.attached_session = None
            raise JlcError("嘉立创 EDA 会话已关闭，请重新打开或重新连接。", "SESSION_CLOSED")
        # 只同步结构化板图快照（器件 / 焊盘 / 网络 / 走线 / 铺铜 / DRC）；不再截取嘉立创原图画面
        snap = self.bridge.sync_board(sid, current, pcb_uuid=pcb_uuid)
        snap.pop("capture_url", None)
        with self.lock:
            self.attached_session = current
            self.snapshot = snap
            self._reset_live_selection_state_locked()
            self._bump(selected_component=None, highlighted_net=None, focus=None, preview_change_id=None,
                       live_selection=None, stale=False)
            self._save_cache()
            payload = self.board_payload()
        return payload

    # ------------------------------------------------------------------
    # 受控写入：变更记录 / 提议 / 确认 / 取消 / 撤销
    # ------------------------------------------------------------------
    def _load_changes(self) -> None:
        try:
            if not CHANGES_FILE.exists():
                return
            raw = json.loads(CHANGES_FILE.read_text(encoding="utf-8"))
            items = raw.get("items") if isinstance(raw, dict) else []
            seq = int(raw.get("seq") or 0) if isinstance(raw, dict) else 0
            migrated = False
            for it in items or []:
                if not isinstance(it, dict) or not it.get("id"):
                    continue
                st = it.get("status")
                if st == "executing":
                    it["status"] = "failed"
                    it["error"] = "上次执行过程中服务被中断，结果未知；请先点「同步嘉立创板图」确认实际状态。"
                elif st == "undoing":
                    it["status"] = "undo_failed"
                    it["error"] = "上次撤销过程中服务被中断，请先同步板图确认实际状态。"
                # 云端/团队工程没有本地工程文件，无法做磁盘落盘指纹核验；
                # 旧记录里的 disk_verified=false 只是“不适用”，迁移为 null，避免卡片误报未保存。
                local_project = str(((it.get("board") or {}).get("project_path") or "")).strip()
                if not local_project:
                    for rk in ("result", "result_undo"):
                        rv = it.get(rk)
                        if isinstance(rv, dict) and rv.get("disk_verified") is False:
                            rv["disk_verified"] = None
                            migrated = True
                self.changes[str(it["id"])] = it
                m = re.search(r"(\d+)$", str(it["id"]))
                if m:
                    seq = max(seq, int(m.group(1)))
            self.change_seq = seq
            if migrated:
                self._save_changes()
        except Exception:
            self.changes = {}
            self.change_seq = 0

    def _save_changes(self) -> None:
        try:
            with self.lock:
                items = sorted(self.changes.values(), key=lambda c: float(c.get("created_ts") or 0), reverse=True)[:80]
                payload = {"seq": self.change_seq, "items": items}
            tmp = CHANGES_FILE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(CHANGES_FILE)
        except Exception:
            pass

    def _public_change(self, c: dict[str, Any]) -> dict[str, Any]:
        d = copy.deepcopy(c)
        b = d.get("board") or {}
        d["board"] = {"title": b.get("title") or "", "board": b.get("board") or "", "pcb": b.get("pcb") or ""}
        d.pop("origin_raw", None)
        d.pop("undo_backup", None)
        bak = d.get("backup")
        if isinstance(bak, dict):
            d["backup"] = {"name": bak.get("name") or "", "files": bak.get("files") or 0}
        d["status_label"] = CHANGE_STATUS_LABELS.get(str(d.get("status") or ""), str(d.get("status") or ""))
        return d

    def list_changes(self) -> list[dict[str, Any]]:
        with self.lock:
            items = sorted(self.changes.values(), key=lambda c: float(c.get("created_ts") or 0), reverse=True)[:30]
            return [self._public_change(c) for c in items]

    @staticmethod
    def _comp_state_from_snap(comp: dict[str, Any]) -> dict[str, Any]:
        return {
            "x_mm": round(float(comp.get("x") or 0.0) * MIL_TO_MM, 3),
            "y_mm": round(float(comp.get("y") or 0.0) * MIL_TO_MM, 3),
            "rotation": round(float(comp.get("rotation") or 0.0) % 360.0, 2),
            "value": str(comp.get("value") or ""),
            "designator": str(comp.get("designator") or ""),
        }

    def _layer_label_for(self, layer: int) -> str:
        lid = int(layer or 0)
        for l in self.snapshot.get("layers") or []:
            try:
                if int(l.get("id", -1)) == lid:
                    return str(l.get("label") or l.get("name") or lid)
            except Exception:
                continue
        return {1: "顶层", 2: "底层", 12: "多层"}.get(lid, f"层 {lid}")

    def _copper_layer_ids(self) -> set[int]:
        ids = set()
        for l in self.snapshot.get("layers") or []:
            if str(l.get("type") or "") == "copper":
                try:
                    ids.add(int(l.get("id")))
                except Exception:
                    pass
        return ids or {1, 2}

    def _track_state_from_snap(self, t: dict[str, Any]) -> dict[str, Any]:
        return {
            "net": str(t.get("net") or ""),
            "layer": int(t.get("layer") or 1),
            "x1_mm": round(float(t.get("x1") or 0.0) * MIL_TO_MM, 3),
            "y1_mm": round(float(t.get("y1") or 0.0) * MIL_TO_MM, 3),
            "x2_mm": round(float(t.get("x2") or 0.0) * MIL_TO_MM, 3),
            "y2_mm": round(float(t.get("y2") or 0.0) * MIL_TO_MM, 3),
            "width_mm": round(float(t.get("width") or 0.0) * MIL_TO_MM, 3),
        }

    def _pour_state_from_snap(self, p: dict[str, Any]) -> dict[str, Any]:
        rings: list[list[list[float]]] = []
        for ring in p.get("zone_rings") or []:
            pts: list[list[float]] = []
            for pt in ring or []:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    try:
                        pts.append([round(float(pt[0]) * MIL_TO_MM, 3), round(float(pt[1]) * MIL_TO_MM, 3)])
                    except Exception:
                        continue
            if len(pts) >= 3:
                rings.append(pts)
        return {
            "net": str(p.get("net") or ""),
            "layer": int(p.get("layer") or 1),
            "name": str(p.get("name") or ""),
            "priority": int(p.get("priority") or 0),
            "fill_method": str(p.get("fill_method") or "solid"),
            "line_width_mm": round(float(p.get("line_width") or 0.0), 3),
            "preserve_silos": bool(p.get("preserve_silos")),
            "rings_mm": rings,
        }

    def _via_state_from_snap(self, v: dict[str, Any]) -> dict[str, Any]:
        return {
            "net": str(v.get("net") or ""),
            "x_mm": round(float(v.get("x") or 0.0) * MIL_TO_MM, 3),
            "y_mm": round(float(v.get("y") or 0.0) * MIL_TO_MM, 3),
            "diameter_mm": round(float(v.get("diameter") or 0.0) * MIL_TO_MM, 3),
            "hole_mm": round(float(v.get("hole") or 0.0) * MIL_TO_MM, 3),
        }

    def _primitive_state_from_snap(self, target: str, obj: dict[str, Any]) -> dict[str, Any]:
        if target == "track":
            return self._track_state_from_snap(obj)
        if target == "via":
            return self._via_state_from_snap(obj)
        return self._pour_state_from_snap(obj)

    @staticmethod
    def _primitive_noun(target: str) -> str:
        return {"track": "走线", "pour": "铺铜", "via": "过孔"}.get(str(target or ""), "图元")

    def _find_track(self, pid: str) -> dict[str, Any] | None:
        for t in self.snapshot.get("tracks") or []:
            if str(t.get("id") or "") == str(pid):
                return t
        return None

    def _find_pour(self, pid: str) -> dict[str, Any] | None:
        for p in self.snapshot.get("pours") or []:
            if str(p.get("id") or "") == str(pid):
                return p
        return None

    def _find_via(self, pid: str) -> dict[str, Any] | None:
        for v in self.snapshot.get("vias") or []:
            if str(v.get("id") or "") == str(pid):
                return v
        return None

    def _find_primitive(self, target: str, pid: str) -> dict[str, Any] | None:
        if target == "track":
            return self._find_track(pid)
        if target == "via":
            return self._find_via(pid)
        return self._find_pour(pid)

    @staticmethod
    def _is_primitive_change(c: dict[str, Any] | None) -> bool:
        return bool(c) and str(c.get("target_type") or "") in ("track", "pour", "via")

    @staticmethod
    def _primitive_state_matches(target: str, a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
        if not isinstance(a, dict) or not isinstance(b, dict):
            return False
        if str(a.get("net") or "") != str(b.get("net") or ""):
            return False
        if target == "via":
            for k in ("x_mm", "y_mm", "diameter_mm", "hole_mm"):
                try:
                    if abs(float(a.get(k, 0.0)) - float(b.get(k, 0.0))) > 0.03:
                        return False
                except Exception:
                    return False
            return True
        if int(a.get("layer") or 0) != int(b.get("layer") or 0):
            return False
        if target == "track":
            for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm", "width_mm"):
                try:
                    if abs(float(a.get(k, 0.0)) - float(b.get(k, 0.0))) > 0.03:
                        return False
                except Exception:
                    return False
            return True
        if str(a.get("name") or "") != str(b.get("name") or ""):
            return False
        if str(a.get("fill_method") or "solid") != str(b.get("fill_method") or "solid"):
            return False
        if bool(a.get("preserve_silos")) != bool(b.get("preserve_silos")):
            return False
        try:
            if abs(float(a.get("line_width_mm", 0.0)) - float(b.get("line_width_mm", 0.0))) > 0.05:
                return False
        except Exception:
            return False
        ra, rb = a.get("rings_mm") or [], b.get("rings_mm") or []
        if not ra or len(ra) != len(rb):
            return False
        for ring_a, ring_b in zip(ra, rb):
            if not isinstance(ring_a, list) or not isinstance(ring_b, list) or len(ring_a) != len(ring_b):
                return False
            for pa, pb in zip(ring_a, ring_b):
                try:
                    if abs(float(pa[0]) - float(pb[0])) > 0.05 or abs(float(pa[1]) - float(pb[1])) > 0.05:
                        return False
                except Exception:
                    return False
        return True

    @staticmethod
    def _state_matches(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
        if not a or not b:
            return False
        if str(a.get("designator", "")) != str(b.get("designator", "")):
            return False
        if str(a.get("value", "")) != str(b.get("value", "")):
            return False
        if abs(float(a.get("x_mm", 0)) - float(b.get("x_mm", 0))) > 0.02:
            return False
        if abs(float(a.get("y_mm", 0)) - float(b.get("y_mm", 0))) > 0.02:
            return False
        dr = abs(((float(a.get("rotation", 0)) - float(b.get("rotation", 0)) + 180.0) % 360.0) - 180.0)
        return dr <= 0.1

    @staticmethod
    def _fmt_deg(v: Any) -> str:
        s = f"{float(v or 0):.2f}".rstrip("0").rstrip(".")
        return (s or "0") + "°"

    def _change_diff(self, action: str, before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, str]]:
        diff: list[dict[str, str]] = []
        if action == "move":
            if abs(before["x_mm"] - after["x_mm"]) > 1e-6 or abs(before["y_mm"] - after["y_mm"]) > 1e-6:
                diff.append({
                    "label": "位置",
                    "from": f"({before['x_mm']:.2f}, {before['y_mm']:.2f}) mm",
                    "to": f"({after['x_mm']:.2f}, {after['y_mm']:.2f}) mm",
                })
            dr = abs(((after["rotation"] - before["rotation"] + 180.0) % 360.0) - 180.0)
            if dr > 0.05:
                diff.append({"label": "旋转角度", "from": self._fmt_deg(before["rotation"]), "to": self._fmt_deg(after["rotation"])})
        elif action == "set_value":
            diff.append({"label": "器件值", "from": before["value"] or "—", "to": after["value"]})
        elif action == "set_designator":
            diff.append({"label": "位号", "from": before["designator"], "to": after["designator"]})
        return diff

    @staticmethod
    def _seg_intersect(p1: list[float], p2: list[float], p3: list[float], p4: list[float]) -> bool:
        def cross(o: list[float], a: list[float], b: list[float]) -> float:
            return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
        d1, d2 = cross(p3, p4, p1), cross(p3, p4, p2)
        d3, d4 = cross(p1, p2, p3), cross(p1, p2, p4)
        return ((d1 > 1e-9 and d2 < -1e-9) or (d1 < -1e-9 and d2 > 1e-9)) and ((d3 > 1e-9 and d4 < -1e-9) or (d3 < -1e-9 and d4 > 1e-9))

    @classmethod
    def _validate_ring(cls, raw: Any, w_mm: float, h_mm: float, label: str = "铺铜轮廓") -> tuple[list[list[float]] | None, str | None]:
        if not isinstance(raw, list):
            return None, f"{label}必须是 [[x_mm, y_mm], ...] 形式的点列（单位 mm）。"
        pts: list[list[float]] = []
        for idx, item in enumerate(raw, 1):
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                return None, f"{label}第 {idx} 个点格式不对，应为 [x_mm, y_mm]。"
            x, y = _fnum(item[0]), _fnum(item[1])
            if x is None or y is None:
                return None, f"{label}第 {idx} 个点不是数字。"
            if x < -1e-6 or y < -1e-6 or x > w_mm + 1e-6 or y > h_mm + 1e-6:
                return None, f"{label}第 {idx} 个点 ({x:.2f}, {y:.2f}) mm 超出板框范围（X 0–{w_mm:.2f} mm，Y 0–{h_mm:.2f} mm）。"
            p = [round(x, 3), round(y, 3)]
            if not pts or p != pts[-1]:
                pts.append(p)
        if len(pts) >= 2 and abs(pts[0][0] - pts[-1][0]) < 1e-6 and abs(pts[0][1] - pts[-1][1]) < 1e-6:
            pts = pts[:-1]
        if len(pts) < 3:
            return None, f"{label}至少需要 3 个不重合的顶点。"
        if len(pts) > 64:
            return None, f"{label}顶点过多（最多 64 个），请简化轮廓。"
        area = 0.0
        n = len(pts)
        for i in range(n):
            p, q = pts[i], pts[(i + 1) % n]
            area += p[0] * q[1] - q[0] * p[1]
        area = abs(area) / 2.0
        if area < 0.5:
            return None, f"{label}面积太小（{area:.3f} mm²），请检查顶点顺序或坐标。"
        for i in range(n):
            a1, a2 = pts[i], pts[(i + 1) % n]
            for j in range(i + 1, n):
                if j == i or (j + 1) % n == i or j == (i + 1) % n:
                    continue
                b1, b2 = pts[j], pts[(j + 1) % n]
                if cls._seg_intersect(a1, a2, b1, b2):
                    return None, f"{label}存在自相交（第 {i + 1} 条边与第 {j + 1} 条边交叉），请改为简单多边形。"
        return pts, None

    @staticmethod
    def _ring_summary(ring: list[list[float]] | None) -> str:
        if not ring:
            return "—"
        xs = [float(p[0]) for p in ring]
        ys = [float(p[1]) for p in ring]
        return f"{len(ring)} 点 · {max(xs) - min(xs):.2f}×{max(ys) - min(ys):.2f} mm @ ({min(xs):.2f}, {min(ys):.2f})"

    def _primitive_diff(self, target: str, action: str, before: dict[str, Any] | None, after: dict[str, Any] | None) -> list[dict[str, str]]:
        diff: list[dict[str, str]] = []
        b = before or {}
        a = after or {}

        def add_row(label: str, old: str, new: str) -> None:
            if action.startswith("add_"):
                diff.append({"label": label, "from": "—", "to": new})
            elif action.startswith("delete_"):
                diff.append({"label": label, "from": old, "to": "—"})
            elif old != new:
                diff.append({"label": label, "from": old, "to": new})

        if target == "track":
            fmt_pt = lambda st, kx, ky: f"({float(st.get(kx, 0)):.2f}, {float(st.get(ky, 0)):.2f}) mm" if st else "—"
            add_row("网络", str(b.get("net") or "未命名"), str(a.get("net") or "未命名"))
            add_row("层", self._layer_label_for(int(b.get("layer") or 0)) if b else "—", self._layer_label_for(int(a.get("layer") or 0)) if a else "—")
            add_row("起点", fmt_pt(b, "x1_mm", "y1_mm"), fmt_pt(a, "x1_mm", "y1_mm"))
            add_row("终点", fmt_pt(b, "x2_mm", "y2_mm"), fmt_pt(a, "x2_mm", "y2_mm"))
            add_row("线宽", f"{float(b.get('width_mm', 0)):.3f} mm" if b else "—", f"{float(a.get('width_mm', 0)):.3f} mm" if a else "—")
            return diff

        if target == "via":
            def fmt_vp(st: dict[str, Any] | None) -> str:
                if not st:
                    return "—"
                return f"({float(st.get('x_mm', 0)):.2f}, {float(st.get('y_mm', 0)):.2f}) mm"
            add_row("网络", str(b.get("net") or "未命名"), str(a.get("net") or "未命名"))
            add_row("坐标", fmt_vp(b), fmt_vp(a))
            add_row("外径", f"{float(b.get('diameter_mm', 0)):.3f} mm" if b else "—", f"{float(a.get('diameter_mm', 0)):.3f} mm" if a else "—")
            add_row("孔径", f"{float(b.get('hole_mm', 0)):.3f} mm" if b else "—", f"{float(a.get('hole_mm', 0)):.3f} mm" if a else "—")
            return diff

        add_row("网络", str(b.get("net") or "未命名"), str(a.get("net") or "未命名"))
        add_row("层", self._layer_label_for(int(b.get("layer") or 0)) if b else "—", self._layer_label_for(int(a.get("layer") or 0)) if a else "—")
        add_row("名称", str(b.get("name") or "—"), str(a.get("name") or "—"))
        add_row("优先级", str(b.get("priority", 0)) if b else "—", str(a.get("priority", 0)) if a else "—")
        add_row("填充方式", str(b.get("fill_method") or "solid"), str(a.get("fill_method") or "solid"))
        add_row("保留孤岛", "是" if b.get("preserve_silos") else "否" if b else "—", "是" if a.get("preserve_silos") else "否" if a else "—")
        add_row("边框线宽", f"{float(b.get('line_width_mm', 0)):.3f} mm" if b else "—", f"{float(a.get('line_width_mm', 0)):.3f} mm" if a else "—")
        rb = (b.get("rings_mm") or [None])[0] if b else None
        ra = (a.get("rings_mm") or [None])[0] if a else None
        add_row("外轮廓", self._ring_summary(rb), self._ring_summary(ra))
        return diff

    def _primitive_stale_reason(self, c: dict[str, Any], phase: str = "pending") -> str | None:
        with self.lock:
            snap = self.snapshot or {}
            if snap.get("source") != "jlc":
                return "当前板图不是嘉立创实时同步的板图。"
            if not self.attached_session:
                return "尚未连接嘉立创 EDA 会话。"
            cpath = str((c.get("board") or {}).get("project_path") or "")
            if cpath and snap.get("project_path") and not _same_path(cpath, str(snap.get("project_path"))):
                return "当前工作台已切换到另一个工程，这条变更已失效。"
            att_path = str(self.attached_session.get("path") or "")
            if cpath and att_path and not _same_path(cpath, att_path):
                return "当前连接的嘉立创会话不是这条变更所属的工程。"
            target = str(c.get("target_type") or "")
            action = str(c.get("action") or "")
            label = self._primitive_noun(target)
            pid = str(c.get("primitive_id") or "")
            noun = f"{label} {pid[:8] or pid}" if pid else label
            if action.startswith("add_"):
                if phase == "pending":
                    return None
                if not pid:
                    return f"找不到新增{noun}的图元 ID，无法撤销。"
                obj = self._find_primitive(target, pid)
                if not obj:
                    return f"新增的{noun}已不在当前板图中（可能被其他操作删除或修改）。"
                cur = self._primitive_state_from_snap(target, obj)
                if not self._primitive_state_matches(target, cur, c.get("after")):
                    return f"新增的{noun}当前状态已与执行时不一致，无法自动撤销。"
                return None
            obj = self._find_primitive(target, pid)
            if action.startswith("delete_"):
                if phase == "pending":
                    if not obj:
                        return f"当前板图中找不到要删除的{noun}（可能已被其他操作删除）。"
                    cur = self._primitive_state_from_snap(target, obj)
                    if not self._primitive_state_matches(target, cur, c.get("before")):
                        return f"{noun} 的当前状态已与生成变更时不一致（板图可能已变化），请让 AI 重新生成变更。"
                    return None
                if obj:
                    return f"待撤销的{noun}仍存在于当前板图（可能已被其他操作恢复或修改），无法撤销。"
                return None
            if not obj:
                return f"当前板图中找不到{noun}（可能已被其他操作删除）。"
            want = c.get("before") if phase == "pending" else c.get("after")
            cur = self._primitive_state_from_snap(target, obj)
            if not self._primitive_state_matches(target, cur, want):
                return f"{noun} 的当前状态已与生成变更时不一致（板图可能已变化），请让 AI 重新生成变更。"
            return None

    def _primitive_target_label(self, target: str, before: dict[str, Any] | None, after: dict[str, Any] | None, pid: str) -> str:
        st = after or before or {}
        if target == "track":
            return f"走线 {pid[:8] if pid else '新增'}（{st.get('net') or '未命名'} / {self._layer_label_for(int(st.get('layer') or 0))}）"
        if target == "via":
            return f"过孔 {pid[:8] if pid else '新增'}（{st.get('net') or '未命名'} @ ({float(st.get('x_mm') or 0):.2f}, {float(st.get('y_mm') or 0):.2f}) mm）"
        return f"铺铜 {st.get('name') or (pid[:8] if pid else '新增')}（{st.get('net') or '未命名'} / {self._layer_label_for(int(st.get('layer') or 0))}）"

    def _write_block_reason(self) -> str | None:
        """当前是否允许写入/提议写入；返回 None 表示允许，否则返回给用户看的原因。"""
        with self.lock:
            snap = self.snapshot or {}
            if snap.get("source") == "local":
                return "当前是本地工程文件离线只读板图，不能直接修改；如需 AI 受控修改，请先连接嘉立创 EDA 并同步最新板图。"
            if snap.get("source") != "jlc":
                return "当前是内置演示板，不能修改；请先在「连接」页打开并同步一个真实的嘉立创 EDA 工程，或离线查看本地 .eprj3 / .eprj2 工程。"
            if not self.attached_session:
                return "当前还是上次同步的缓存板图，尚未连接嘉立创 EDA 会话，无法修改；请先在「连接」页重新连接并同步。"
            if self.state.get("stale"):
                return "板图快照已过期（缓存态），请先同步最新板图后再修改。"
            if not (self.settings.get("jlc") or {}).get("allow_ai_writes", True):
                return "已在「设置 → 嘉立创 EDA」中关闭“允许 AI 提议修改板图”，如需修改请先打开该开关。"
            att_path = str(self.attached_session.get("path") or "")
            proj_path = str(snap.get("project_path") or "")
            if att_path and proj_path and not _same_path(att_path, proj_path):
                return "当前连接的嘉立创会话不是这块板图所属的工程，请重新同步后再试。"
            return None

    def _change_stale_reason(self, c: dict[str, Any], phase: str = "pending") -> str | None:
        """校验变更是否仍适用于当前板图；phase=pending 比对 before，phase=after 比对 after（撤销时）。"""
        if self._is_primitive_change(c):
            return self._primitive_stale_reason(c, phase)
        with self.lock:
            snap = self.snapshot or {}
            if snap.get("source") != "jlc":
                return "当前板图不是嘉立创实时同步的板图。"
            if not self.attached_session:
                return "尚未连接嘉立创 EDA 会话。"
            cpath = str((c.get("board") or {}).get("project_path") or "")
            if cpath and snap.get("project_path") and not _same_path(cpath, str(snap.get("project_path"))):
                return "当前工作台已切换到另一个工程，这条变更已失效。"
            att_path = str(self.attached_session.get("path") or "")
            if cpath and att_path and not _same_path(cpath, att_path):
                return "当前连接的嘉立创会话不是这条变更所属的工程。"
            want = c.get("before") if phase == "pending" else c.get("after")
            if not isinstance(want, dict):
                return "变更记录不完整。"
            comp = self._find_component(str(want.get("designator") or ""))
            if not comp:
                return f"当前板图中找不到位号为 {want.get('designator')} 的器件（可能已被其他操作修改）。"
            cur = self._comp_state_from_snap(comp)
            if not self._state_matches(cur, want):
                return f"{want.get('designator')} 的当前状态已与生成变更时不一致（板图可能已变化），请让 AI 重新生成变更。"
            return None

    def propose_component_change(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = args or {}
        des_in = str(args.get("designator") or "").strip()
        action = str(args.get("action") or "").strip().lower()
        reason = str(args.get("reason") or "").strip() or "（AI 未说明原因）"
        if len(reason) > 300:
            reason = reason[:300] + "…"
        if not des_in:
            return {"ok": False, "error": "缺少 designator（目标器件位号）。", "state": self.state_dict()}
        with self.lock:
            block = self._write_block_reason()
            if block:
                return {"ok": False, "error": block, "state": self.state_dict()}
            comp = self._find_component(des_in)
            if not comp:
                examples = ", ".join(str(c.get("designator")) for c in (self.snapshot.get("components") or [])[:12])
                return {"ok": False, "error": f"板图中没有位号为“{des_in}”的器件。当前器件示例：{examples}", "state": self.state_dict()}
            real_des = str(comp.get("designator") or "")
            before = self._comp_state_from_snap(comp)
            after = dict(before)
            if action == "move":
                x = _fnum(args.get("x_mm"))
                y = _fnum(args.get("y_mm"))
                if x is None or y is None:
                    return {"ok": False, "error": "move 操作需要同时提供数字类型的 x_mm 和 y_mm（单位 mm）。", "state": self.state_dict()}
                stats = self.snapshot.get("stats") or {}
                w_mm = float(stats.get("board_w_mm") or 0) or float((self.snapshot.get("bounds") or {}).get("w", 0)) * MIL_TO_MM
                h_mm = float(stats.get("board_h_mm") or 0) or float((self.snapshot.get("bounds") or {}).get("h", 0)) * MIL_TO_MM
                if x < -1e-6 or y < -1e-6 or x > w_mm + 1e-6 or y > h_mm + 1e-6:
                    return {"ok": False, "error": f"目标坐标 ({x:.2f}, {y:.2f}) mm 超出板框范围（X 0–{w_mm:.2f} mm，Y 0–{h_mm:.2f} mm）。", "state": self.state_dict()}
                after["x_mm"] = round(x, 3)
                after["y_mm"] = round(y, 3)
                if args.get("rotation") is not None:
                    r = _fnum(args.get("rotation"))
                    if r is None:
                        return {"ok": False, "error": "rotation 必须是数字（角度制，0–359.99）。", "state": self.state_dict()}
                    after["rotation"] = round(r % 360.0, 2)
                unchanged = (
                    abs(after["x_mm"] - before["x_mm"]) < 1e-6
                    and abs(after["y_mm"] - before["y_mm"]) < 1e-6
                    and abs(((after["rotation"] - before["rotation"] + 180.0) % 360.0) - 180.0) < 0.01
                )
                if unchanged:
                    return {"ok": False, "error": f"{real_des} 的目标位置与当前状态完全相同，没有需要修改的内容。", "state": self.state_dict()}
            elif action == "set_value":
                val = str(args.get("value") or "").strip()
                if not val:
                    return {"ok": False, "error": "set_value 操作需要提供非空的 value（新器件值）。", "state": self.state_dict()}
                if len(val) > 40:
                    return {"ok": False, "error": "器件值太长（最多 40 个字符）。", "state": self.state_dict()}
                if any(ord(ch) < 32 for ch in val):
                    return {"ok": False, "error": "器件值不能包含换行或控制字符。", "state": self.state_dict()}
                if val == before["value"]:
                    return {"ok": False, "error": f"{real_des} 当前的值已经是“{val}”，无需修改。", "state": self.state_dict()}
                after["value"] = val
            elif action == "set_designator":
                new_des = str(args.get("new_designator") or "").strip()
                if not new_des:
                    return {"ok": False, "error": "set_designator 操作需要提供 new_designator（新位号）。", "state": self.state_dict()}
                if not DESIGNATOR_RE.match(new_des):
                    return {"ok": False, "error": "新位号格式不合法：需以字母开头，只包含字母、数字、下划线，最长 16 个字符（例如 R20、C12）。", "state": self.state_dict()}
                if new_des == real_des:
                    return {"ok": False, "error": f"新位号与当前位号相同（{real_des}），无需修改。", "state": self.state_dict()}
                dup = self._find_component(new_des)
                if dup:
                    return {"ok": False, "error": f"位号 {new_des} 已被器件 {dup.get('designator')} 占用，请换一个。", "state": self.state_dict()}
                after["designator"] = new_des
            else:
                return {"ok": False, "error": "不支持的 action。受控修改目前只支持 move / set_value / set_designator。", "state": self.state_dict()}

            diff = self._change_diff(action, before, after)
            if not diff:
                return {"ok": False, "error": "变更前后没有差异，未生成变更。", "state": self.state_dict()}
            if action == "move":
                title = f"移动器件 {real_des}"
            elif action == "set_value":
                title = f"修改 {real_des} 的值"
            else:
                title = f"修改位号 {real_des} → {after['designator']}"
            self.change_seq += 1
            cid = f"chg{self.change_seq:04d}"
            now_iso = _now_iso()
            att = self.attached_session or {}
            change: dict[str, Any] = {
                "id": cid,
                "created_at": now_iso,
                "created_ts": time.time(),
                "updated_at": now_iso,
                "updated_ts": time.time(),
                "status": "pending",
                "source": "ai",
                "action": action,
                "title": title,
                "reason": reason,
                "designator": real_des,
                "before": before,
                "after": after,
                "diff": diff,
                "origin_raw": copy.deepcopy(self.snapshot.get("origin_raw") or {}),
                "board": {
                    "title": str(self.snapshot.get("title") or ""),
                    "board": str(self.snapshot.get("board") or ""),
                    "pcb": str(self.snapshot.get("pcb") or ""),
                    "pcb_uuid": str(self.snapshot.get("pcb_uuid") or ""),
                    "project_path": str(self.snapshot.get("project_path") or ""),
                    "session_id": str(att.get("session_id") or ""),
                },
                "backup": None,
                "result": None,
                "error": "",
            }
            self.changes[cid] = change
            self._bump(
                selected_component=real_des,
                highlighted_net=None,
                focus={"type": "component", "designator": real_des, "ts": time.time(), "change_id": cid},
                preview_change_id=cid,
            )
            self._save_changes()
            public = self._public_change(change)
            state = self.state_dict()
        return {
            "ok": True,
            "summary": f"已生成待确认变更 {cid}：{title}（尚未执行，等待用户点击「确认执行」）",
            "change": public,
            "info": {"change": public},
            "state": state,
        }

    def list_board_primitives(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = args or {}
        target = str(args.get("target") or "all").strip().lower()
        if target not in ("track", "pour", "via", "all"):
            return {"ok": False, "error": "target 只支持 track / pour / via / all。", "state": self.state_dict()}
        pid = str(args.get("id") or "").strip()
        net_in = str(args.get("net") or "").strip()
        layer_val = _fnum(args.get("layer"))
        layer_in = int(layer_val) if layer_val is not None else None
        limit_raw = _fnum(args.get("limit"))
        limit = int(limit_raw) if limit_raw is not None else 80
        limit = max(1, min(limit, 300))
        with self.lock:
            tracks_all = list(self.snapshot.get("tracks") or [])
            pours_all = list(self.snapshot.get("pours") or [])
            vias_all = list(self.snapshot.get("vias") or [])

            def _match(p: dict[str, Any], check_layer: bool = True) -> bool:
                if pid and str(p.get("id") or "") != pid:
                    return False
                if net_in and str(p.get("net") or "").lower() != net_in.lower():
                    return False
                if check_layer and layer_in is not None and int(p.get("layer") or 0) != layer_in:
                    return False
                return True

            tracks_sel = [t for t in tracks_all if _match(t)] if target in ("track", "all") else []
            pours_sel = [p for p in pours_all if _match(p)] if target in ("pour", "all") else []
            # 过孔贯穿所有铜层，layer 过滤对过孔不生效（仅按 id / net 过滤）。
            vias_sel = [v for v in vias_all if _match(v, check_layer=False)] if target in ("via", "all") else []
            tracks_out = []
            for t in tracks_sel[:limit]:
                st = self._track_state_from_snap(t)
                ln = ((st["x2_mm"] - st["x1_mm"]) ** 2 + (st["y2_mm"] - st["y1_mm"]) ** 2) ** 0.5
                tracks_out.append({
                    "id": str(t.get("id") or ""),
                    "net": st["net"],
                    "layer": st["layer"],
                    "layer_name": self._layer_label_for(st["layer"]),
                    "x1_mm": st["x1_mm"], "y1_mm": st["y1_mm"],
                    "x2_mm": st["x2_mm"], "y2_mm": st["y2_mm"],
                    "width_mm": st["width_mm"],
                    "length_mm": round(ln, 3),
                })
            pours_out = []
            for p in pours_sel[:limit]:
                st = self._pour_state_from_snap(p)
                zb = p.get("zone_bounds") or {}
                zbm = {k: round(float(zb.get(k) or 0.0) * MIL_TO_MM, 3) for k in ("minX", "minY", "maxX", "maxY", "w", "h")}
                pours_out.append({
                    "id": str(p.get("id") or ""),
                    "net": st["net"],
                    "layer": st["layer"],
                    "layer_name": self._layer_label_for(st["layer"]),
                    "name": st["name"],
                    "priority": st["priority"],
                    "fill_method": st["fill_method"],
                    "line_width_mm": st["line_width_mm"],
                    "preserve_silos": st["preserve_silos"],
                    "rings_mm": st["rings_mm"],
                    "ring_count": len(st["rings_mm"]),
                    "ring_points": [len(r) for r in st["rings_mm"]],
                    "zone_bounds_mm": zbm,
                    "fill_count": int(p.get("fill_count") or 0),
                    "area_mm2": p.get("area_mm2"),
                    "poured": bool(p.get("poured")),
                })
            vias_out = []
            for v in vias_sel[:limit]:
                st = self._via_state_from_snap(v)
                vias_out.append({
                    "id": str(v.get("id") or ""),
                    "net": st["net"],
                    "x_mm": st["x_mm"],
                    "y_mm": st["y_mm"],
                    "diameter_mm": st["diameter_mm"],
                    "hole_mm": st["hole_mm"],
                })
            summary = (
                f"板图共有走线 {len(tracks_all)} 段、铺铜 {len(pours_all)} 块、过孔 {len(vias_all)} 个；"
                f"本次返回走线 {len(tracks_out)} 段、铺铜 {len(pours_out)} 块、过孔 {len(vias_out)} 个"
                + ("（已按条件过滤）" if (pid or net_in or layer_in is not None) else "")
                + "。"
            )
            truncated = len(tracks_out) < len(tracks_sel) or len(pours_out) < len(pours_sel) or len(vias_out) < len(vias_sel)
            return {
                "ok": True,
                "summary": summary,
                "tracks": tracks_out,
                "pours": pours_out,
                "vias": vias_out,
                "total_tracks": len(tracks_all),
                "total_pours": len(pours_all),
                "total_vias": len(vias_all),
                "truncated": truncated,
                "info": {
                    "total_tracks": len(tracks_all), "total_pours": len(pours_all), "total_vias": len(vias_all),
                    "returned_tracks": len(tracks_out), "returned_pours": len(pours_out), "returned_vias": len(vias_out),
                },
                "state": self.state_dict(),
            }

    def propose_primitive_change(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = args or {}
        target = str(args.get("target") or "").strip().lower()
        op = str(args.get("action") or "").strip().lower()
        reason = str(args.get("reason") or "").strip() or "（AI 未说明原因）"
        if len(reason) > 300:
            reason = reason[:300] + "…"
        if target not in ("track", "pour", "via"):
            return {"ok": False, "error": "target 必须是 track（走线）、pour（铺铜）或 via（过孔）。", "state": self.state_dict()}
        if op not in ("add", "update", "delete"):
            return {"ok": False, "error": "action 必须是 add / update / delete。", "state": self.state_dict()}
        action = f"{op}_{target}"
        with self.lock:
            block = self._write_block_reason()
            if block:
                return {"ok": False, "error": block, "state": self.state_dict()}
            stats = self.snapshot.get("stats") or {}
            w_mm = float(stats.get("board_w_mm") or 0) or float((self.snapshot.get("bounds") or {}).get("w", 0)) * MIL_TO_MM
            h_mm = float(stats.get("board_h_mm") or 0) or float((self.snapshot.get("bounds") or {}).get("h", 0)) * MIL_TO_MM
            if w_mm <= 0 or h_mm <= 0:
                return {"ok": False, "error": "当前板图缺少板框尺寸，无法校验修改坐标，请先同步板图。", "state": self.state_dict()}
            copper_ids = self._copper_layer_ids()

            def canon_net(raw: Any) -> str | None:
                s = str(raw or "").strip()
                if not s:
                    return ""
                for n in self.snapshot.get("nets") or []:
                    nm = str(n.get("name") or "")
                    if nm == s:
                        return nm
                for n in self.snapshot.get("nets") or []:
                    nm = str(n.get("name") or "")
                    if nm.lower() == s.lower():
                        return nm
                return None

            def fail(msg: str) -> dict[str, Any]:
                return {"ok": False, "error": msg, "state": self.state_dict()}

            def parse_layer(raw: Any) -> tuple[int | None, str | None]:
                v = _fnum(raw)
                if v is None or int(v) != v:
                    return None, "layer 必须是整数层号（1=顶层，2=底层，内层为 15 等）。"
                lid = int(v)
                if lid not in copper_ids:
                    return None, f"layer={lid} 不是当前板图的铜层。可用的铜层：{', '.join(str(x) for x in sorted(copper_ids))}。"
                return lid, None

            pid_in = str(args.get("id") or "").strip()
            before: dict[str, Any] | None = None
            if op in ("update", "delete"):
                if not pid_in:
                    return fail(f"{action} 需要提供 id（可先调用 list_board_primitives 查询图元 id）。")
                obj = self._find_primitive(target, pid_in)
                if not obj:
                    hint = "可先调用 list_board_primitives 查看现有图元 id"
                    if target in ("pour", "via"):
                        hint += "（图元可能没有 id 或已变化，请重新同步板图）"
                    return fail(f"当前板图中找不到{self._primitive_noun(target)} id={pid_in}。{hint}。")
                before = self._primitive_state_from_snap(target, obj)

            after: dict[str, Any] | None = None
            if target == "track":
                if op == "delete":
                    after = None
                elif op == "add":
                    missing = [k for k in ("net", "layer", "x1_mm", "y1_mm", "x2_mm", "y2_mm", "width_mm") if args.get(k) is None]
                    if missing:
                        return fail("新增走线需要提供 net、layer、x1_mm、y1_mm、x2_mm、y2_mm、width_mm。缺少：" + "、".join(missing) + "。")
                    net = canon_net(args.get("net"))
                    if net is None:
                        return fail(f"网络“{args.get('net')}”不在当前板图网络列表中，请先从板图上下文或 list_board_primitives 确认网络名称。")
                    if not net:
                        return fail("新增走线必须指定 net（网络名称）。")
                    lid, lerr = parse_layer(args.get("layer"))
                    if lerr:
                        return fail(lerr)
                    nums: dict[str, float] = {}
                    for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm", "width_mm"):
                        v = _fnum(args.get(k))
                        if v is None:
                            return fail(f"{k} 必须是数字（单位 mm）。")
                        nums[k] = round(v, 3)
                    after = {"net": net, "layer": lid, **nums}
                else:
                    after = dict(before or {})
                    if args.get("net") is not None:
                        net = canon_net(args.get("net"))
                        if net is None:
                            return fail(f"网络“{args.get('net')}”不在当前板图网络列表中。")
                        after["net"] = net
                    if args.get("layer") is not None:
                        lid, lerr = parse_layer(args.get("layer"))
                        if lerr:
                            return fail(lerr)
                        after["layer"] = lid
                    for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm", "width_mm"):
                        if args.get(k) is not None:
                            v = _fnum(args.get(k))
                            if v is None:
                                return fail(f"{k} 必须是数字（单位 mm）。")
                            after[k] = round(v, 3)
                if after is not None:
                    if int(after["layer"]) not in copper_ids:
                        return fail(f"layer={after['layer']} 不是当前板图的铜层。")
                    for kx, ky in (("x1_mm", "y1_mm"), ("x2_mm", "y2_mm")):
                        x, y = float(after[kx]), float(after[ky])
                        if x < -1e-6 or y < -1e-6 or x > w_mm + 1e-6 or y > h_mm + 1e-6:
                            return fail(f"走线端点 ({x:.2f}, {y:.2f}) mm 超出板框范围（X 0–{w_mm:.2f} mm，Y 0–{h_mm:.2f} mm）。")
                    length = ((after["x2_mm"] - after["x1_mm"]) ** 2 + (after["y2_mm"] - after["y1_mm"]) ** 2) ** 0.5
                    if length < 0.1:
                        return fail("走线起点和终点几乎重合（长度 < 0.1 mm），请检查坐标。")
                    if not (0.05 <= after["width_mm"] <= 5.0):
                        return fail("走线线宽 width_mm 需在 0.05–5.0 mm 之间。")
                    if len(str(after.get("net") or "")) > 80 or any(ord(ch) < 32 for ch in str(after.get("net") or "")):
                        return fail("网络名称不合法。")
            elif target == "via":
                def validate_via(st: dict[str, Any]) -> str | None:
                    if not str(st.get("net") or ""):
                        return "过孔必须指定 net（网络名称）。"
                    x, y = float(st.get("x_mm") or 0.0), float(st.get("y_mm") or 0.0)
                    if x < -1e-6 or y < -1e-6 or x > w_mm + 1e-6 or y > h_mm + 1e-6:
                        return f"过孔坐标 ({x:.2f}, {y:.2f}) mm 超出板框范围（X 0–{w_mm:.2f} mm，Y 0–{h_mm:.2f} mm）。"
                    d, h = float(st.get("diameter_mm") or 0.0), float(st.get("hole_mm") or 0.0)
                    if not (0.2 <= d <= 5.0):
                        return "过孔外径 diameter_mm 需在 0.2–5.0 mm 之间。"
                    if not (0.1 <= h <= 4.0):
                        return "过孔孔径 hole_mm 需在 0.1–4.0 mm 之间。"
                    if h > d - 0.05:
                        return f"过孔孔径 hole_mm（{h:.3f} mm）必须小于外径 diameter_mm（{d:.3f} mm），且至少留 0.05 mm 环宽。"
                    return None

                if op == "delete":
                    after = None
                elif op == "add":
                    missing = [k for k in ("net", "x_mm", "y_mm", "diameter_mm", "hole_mm") if args.get(k) is None]
                    if missing:
                        return fail("新增过孔需要提供 net、x_mm、y_mm、diameter_mm、hole_mm。缺少：" + "、".join(missing) + "。")
                    net = canon_net(args.get("net"))
                    if net is None:
                        return fail(f"网络“{args.get('net')}”不在当前板图网络列表中，请先确认网络名称。")
                    if not net:
                        return fail("新增过孔必须指定 net（网络名称）。")
                    nums: dict[str, float] = {}
                    for k in ("x_mm", "y_mm", "diameter_mm", "hole_mm"):
                        v = _fnum(args.get(k))
                        if v is None:
                            return fail(f"{k} 必须是数字（单位 mm）。")
                        nums[k] = round(v, 3)
                    after = {"net": net, **nums}
                else:
                    after = dict(before or {})
                    if args.get("net") is not None:
                        net = canon_net(args.get("net"))
                        if net is None:
                            return fail(f"网络“{args.get('net')}”不在当前板图网络列表中。")
                        if not net:
                            return fail("过孔必须指定 net（网络名称）。")
                        after["net"] = net
                    for k in ("x_mm", "y_mm", "diameter_mm", "hole_mm"):
                        if args.get(k) is not None:
                            v = _fnum(args.get(k))
                            if v is None:
                                return fail(f"{k} 必须是数字（单位 mm）。")
                            after[k] = round(v, 3)
                    if after == before:
                        return fail(f"过孔 {pid_in[:8]} 的目标状态与当前完全相同，没有需要修改的内容。")
                if after is not None:
                    verr = validate_via(after)
                    if verr:
                        return fail(verr)
            else:
                valid_fill = {"solid", "90grid", "45grid"}
                if op == "delete":
                    after = None
                elif op == "add":
                    missing = [k for k in ("net", "layer", "polygon_mm") if args.get(k) is None]
                    if missing:
                        return fail("新增铺铜需要提供 net、layer、polygon_mm（外轮廓 [[x_mm,y_mm],...]，至少 3 个点）。缺少：" + "、".join(missing) + "。")
                    net = canon_net(args.get("net"))
                    if net is None:
                        return fail(f"网络“{args.get('net')}”不在当前板图网络列表中。")
                    if not net:
                        return fail("新增铺铜必须指定 net（网络名称，通常为 GND 或电源网络）。")
                    lid, lerr = parse_layer(args.get("layer"))
                    if lerr:
                        return fail(lerr)
                    ring, rerr = self._validate_ring(args.get("polygon_mm"), w_mm, h_mm)
                    if rerr:
                        return fail(rerr)
                    name = str(args.get("name") or "").strip()
                    existing_names = {str(p.get("name") or "") for p in (self.snapshot.get("pours") or [])}
                    if not name:
                        k = 1
                        while f"AI_POUR_{k}" in existing_names:
                            k += 1
                        name = f"AI_POUR_{k}"
                    if len(name) > 32 or any(ord(ch) < 32 for ch in name):
                        return fail("铺铜名称最长 32 个字符，且不能包含控制字符。")
                    if name in existing_names:
                        return fail(f"铺铜名称“{name}”已被占用，请换一个名称。")
                    pr_raw = args.get("priority")
                    pr = 0 if pr_raw is None else _fnum(pr_raw)
                    if pr is None or int(pr) != pr or not (0 <= int(pr) <= 10):
                        return fail("铺铜 priority 必须是 0–10 的整数。")
                    lw = 0.2 if args.get("line_width_mm") is None else _fnum(args.get("line_width_mm"))
                    if lw is None or not (0.05 <= lw <= 1.0):
                        return fail("铺铜边框线宽 line_width_mm 需在 0.05–1.0 mm 之间。")
                    # 实测嘉立创 EDA 的 PCB_PrimitivePour.create 不保存自定义 lineWidth（传 0.6 读回仍是 0.2）。
                    if abs(float(lw) - 0.2) > 0.015:
                        return fail("嘉立创 EDA 当前创建铺铜时不会保存自定义边框线宽（实测固定为 0.2 mm），请省略 line_width_mm 或保持 0.2。")
                    fm = str(args.get("fill_method") or "solid").strip().lower()
                    if fm not in valid_fill:
                        return fail("fill_method 只支持 solid / 90grid / 45grid。")
                    after = {
                        "net": net, "layer": lid, "name": name, "priority": int(pr),
                        "fill_method": fm, "line_width_mm": 0.2,
                        "preserve_silos": bool(args.get("preserve_silos", False)),
                        "rings_mm": [ring],
                    }
                else:
                    after = dict(before or {})
                    if args.get("net") is not None:
                        net = canon_net(args.get("net"))
                        if net is None:
                            return fail(f"网络“{args.get('net')}”不在当前板图网络列表中。")
                        if not net:
                            return fail("铺铜必须指定 net（网络名称）。")
                        after["net"] = net
                    if args.get("layer") is not None:
                        lid, lerr = parse_layer(args.get("layer"))
                        if lerr:
                            return fail(lerr)
                        after["layer"] = lid
                    if args.get("name") is not None:
                        name = str(args.get("name") or "").strip()
                        if not name or len(name) > 32 or any(ord(ch) < 32 for ch in name):
                            return fail("铺铜名称不能为空，最长 32 个字符且不能包含控制字符。")
                        dup = [p for p in (self.snapshot.get("pours") or []) if str(p.get("name") or "") == name and str(p.get("id") or "") != pid_in]
                        if dup:
                            return fail(f"铺铜名称“{name}”已被另一块铺铜占用。")
                        after["name"] = name
                    if args.get("priority") is not None:
                        pr = _fnum(args.get("priority"))
                        if pr is None or int(pr) != pr or not (0 <= int(pr) <= 10):
                            return fail("铺铜 priority 必须是 0–10 的整数。")
                        after["priority"] = int(pr)
                    if args.get("line_width_mm") is not None:
                        lw = _fnum(args.get("line_width_mm"))
                        if lw is None or not (0.05 <= lw <= 1.0):
                            return fail("铺铜边框线宽 line_width_mm 需在 0.05–1.0 mm 之间。")
                        # 实测嘉立创 EDA 的 PCB_PrimitivePour.modify 不会保存 lineWidth（返回值变了，getAll 读回仍是旧值）。
                        # 为避免“提示成功但实际没变”，修改铺铜时禁止调整线宽；需要改线宽可删除后重建。
                        if abs(float(lw) - float(before.get("line_width_mm") or 0.2)) > 0.015:
                            return fail("嘉立创 EDA 当前创建/修改铺铜时都不会保存边框线宽（实测固定为 0.2 mm），因此不支持调整 line_width_mm；请省略该字段并保持原线宽。")
                        after["line_width_mm"] = round(float(before.get("line_width_mm") or 0.2), 3)
                    if args.get("fill_method") is not None:
                        fm = str(args.get("fill_method") or "").strip().lower()
                        if fm not in valid_fill:
                            return fail("fill_method 只支持 solid / 90grid / 45grid。")
                        after["fill_method"] = fm
                    if args.get("preserve_silos") is not None:
                        after["preserve_silos"] = bool(args.get("preserve_silos"))
                    poly_in = args.get("polygon_mm")
                    if poly_in is None and args.get("rings_mm") is not None:
                        rings_in = args.get("rings_mm")
                        if isinstance(rings_in, list) and len(rings_in) == 1 and isinstance(rings_in[0], list):
                            poly_in = rings_in[0]
                        else:
                            return fail("rings_mm 当前只支持单个外轮廓；请改用 polygon_mm 提供 [[x_mm, y_mm], ...]。")
                    if poly_in is not None:
                        if len(before.get("rings_mm") or []) != 1:
                            return fail("该铺铜包含多个轮廓/挖空区域，当前只支持修改网络/层/名称/优先级/填充方式，不能直接替换轮廓；如需改轮廓请先在嘉立创中整理为单轮廓。")
                        ring, rerr = self._validate_ring(poly_in, w_mm, h_mm)
                        if rerr:
                            return fail(rerr)
                        after["rings_mm"] = [ring]
                    if after == before:
                        return fail(f"铺铜 {before.get('name') or pid_in[:8]} 的目标状态与当前完全相同，没有需要修改的内容。")
                if after is not None:
                    if int(after["layer"]) not in copper_ids:
                        return fail(f"layer={after['layer']} 不是当前板图的铜层。")
                    if not (after.get("rings_mm") or []):
                        return fail("铺铜轮廓为空，无法生成变更。")

            if op == "update" and after == before:
                return fail(f"{self._primitive_noun(target)} {pid_in[:8]} 的目标状态与当前完全相同，没有需要修改的内容。")
            diff = self._primitive_diff(target, action, before, after)
            if not diff:
                return fail("变更前后没有差异，未生成变更。")
            if target == "track":
                label_layer = self._layer_label_for(int((after or before or {}).get("layer") or 0))
                if op == "add":
                    title = f"新增走线（{after['net']} / {label_layer}）"
                elif op == "update":
                    title = f"修改走线 {pid_in[:8]}"
                else:
                    title = f"删除走线 {pid_in[:8]}（{before['net']} / {self._layer_label_for(int(before['layer']))}）"
            elif target == "via":
                vst = after or before or {}
                if op == "add":
                    title = f"新增过孔（{vst.get('net') or '未命名'} @ ({float(vst.get('x_mm') or 0):.2f}, {float(vst.get('y_mm') or 0):.2f}) mm）"
                elif op == "update":
                    title = f"修改过孔 {pid_in[:8]}"
                else:
                    title = f"删除过孔 {pid_in[:8]}（{vst.get('net') or '未命名'} @ ({float(vst.get('x_mm') or 0):.2f}, {float(vst.get('y_mm') or 0):.2f}) mm）"
            else:
                if op == "add":
                    title = f"新增铺铜 {after['name']}"
                elif op == "update":
                    title = f"修改铺铜 {before.get('name') or pid_in[:8]}"
                else:
                    title = f"删除铺铜 {before.get('name') or pid_in[:8]}"
            self.change_seq += 1
            cid = f"chg{self.change_seq:04d}"
            now_iso = _now_iso()
            att = self.attached_session or {}
            target_label = self._primitive_target_label(target, before, after, pid_in)
            change: dict[str, Any] = {
                "id": cid,
                "created_at": now_iso,
                "created_ts": time.time(),
                "updated_at": now_iso,
                "updated_ts": time.time(),
                "status": "pending",
                "source": "ai",
                "action": action,
                "target_type": target,
                "title": title,
                "reason": reason,
                "designator": "",
                "primitive_id": pid_in if op in ("update", "delete") else "",
                "target_label": target_label,
                "before": before,
                "after": after,
                "diff": diff,
                "origin_raw": copy.deepcopy(self.snapshot.get("origin_raw") or {}),
                "board": {
                    "title": str(self.snapshot.get("title") or ""),
                    "board": str(self.snapshot.get("board") or ""),
                    "pcb": str(self.snapshot.get("pcb") or ""),
                    "pcb_uuid": str(self.snapshot.get("pcb_uuid") or ""),
                    "project_path": str(self.snapshot.get("project_path") or ""),
                    "session_id": str(att.get("session_id") or ""),
                },
                "backup": None,
                "result": None,
                "error": "",
            }
            self.changes[cid] = change
            self._bump(
                selected_component=None,
                highlighted_net=(after or before or {}).get("net"),
                focus={"type": "primitive", "target": target, "id": pid_in, "ts": time.time(), "change_id": cid},
                preview_change_id=cid,
            )
            self._save_changes()
            public = self._public_change(change)
            state = self.state_dict()
        return {
            "ok": True,
            "summary": f"已生成待确认变更 {cid}：{title}（尚未执行，等待用户点击「确认执行」；执行后会保存工程并自动同步板图）",
            "change": public,
            "info": {"change": public},
            "state": state,
        }

    def _backup_project(self, c: dict[str, Any], suffix: str = "") -> dict[str, Any]:
        """修改前把工程文件（.eprj3 + pcb/sch/panel 目录）复制到 data/backups/ 下。
        本地路径缺失（如通过客户端打开的云端/团队工程）时跳过文件级备份并返回 skipped 标记，不中止执行。"""
        proj = str((c.get("board") or {}).get("project_path") or "")
        if not proj:
            return {"skipped": True, "name": "", "files": 0, "reason": "变更记录缺少本地工程路径（例如通过客户端直接打开的云端/团队工程），未做文件级备份。"}
        p = Path(proj)
        if not p.exists():
            return {"skipped": True, "name": "", "files": 0, "reason": f"找不到本地工程文件 {p}，未做文件级备份。"}
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        name = f"{c['id']}{suffix}_{stamp}"
        dst = BACKUP_DIR / name
        dst.mkdir(parents=True, exist_ok=True)
        files = 0

        def _copy(src: Path, rel: Path) -> None:
            nonlocal files
            target = dst / rel
            if src.is_dir():
                shutil.copytree(src, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("node_modules", ".git", "__pycache__"))
                files += sum(1 for f in target.rglob("*") if f.is_file())
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                files += 1

        _copy(p, Path(p.name))
        if p.is_file():
            base = p.parent
            for sub in ("pcb", "sch", "panel"):
                sp = base / sub
                if sp.is_dir():
                    _copy(sp, Path(sub))
        return {"name": name, "files": files}

    def _build_transition_js(self, change: dict[str, Any], from_st: dict[str, Any], to_st: dict[str, Any]) -> str:
        origin = change.get("origin_raw") or {}
        min_x = float(origin.get("minX") or 0.0)
        max_y = float(origin.get("maxY") or 0.0)
        raw = {
            "x": (float(to_st["x_mm"]) / MIL_TO_MM) + min_x,
            "y": max_y - (float(to_st["y_mm"]) / MIL_TO_MM),
            "rotation": (-float(to_st["rotation"])) % 360.0,
        }
        return f"""
const FROM = {json.dumps(from_st, ensure_ascii=False)};
const TO = {json.dumps(to_st, ensure_ascii=False)};
const RAW = {json.dumps(raw, ensure_ascii=False)};
const ACTION = {json.dumps(change["action"])};
const comps = await eda.pcb_PrimitiveComponent.getAll();
const c = comps.find((x) => x.designator === FROM.designator);
if (!c) throw new Error('当前工程中找不到位号为 ' + FROM.designator + ' 的器件');
const patch = {{}};
if (ACTION === 'move') {{
  patch.x = RAW.x;
  patch.y = RAW.y;
  patch.rotation = RAW.rotation;
}} else if (ACTION === 'set_value') {{
  const other = Object.assign({{}}, c.otherProperty || {{}});
  other.Value = TO.value;
  patch.otherProperty = other;
  const nm = String(c.name || '');
  if (nm && nm.charAt(0) !== '=') patch.name = TO.value;
}} else if (ACTION === 'set_designator') {{
  const clash = comps.find((x) => x.designator === TO.designator && x.primitiveId !== c.primitiveId);
  if (clash) throw new Error('位号 ' + TO.designator + ' 已被占用');
  patch.designator = TO.designator;
}} else {{
  throw new Error('不支持的修改类型: ' + ACTION);
}}
await eda.pcb_PrimitiveComponent.modify(c.primitiveId, patch);
const g = await eda.pcb_PrimitiveComponent.get(c.primitiveId);
const saved = await eda.pcb_Document.save();
return {{
  primitiveId: c.primitiveId,
  saved: saved !== false,
  x: g.getState_X(),
  y: g.getState_Y(),
  rotation: g.getState_Rotation(),
  designator: g.getState_Designator(),
  name: g.getState_Name(),
  value: (g.getState_OtherProperty() || {{}}).Value || '',
}};
"""

    def _exec_via_mcp(self, change: dict[str, Any], from_st: dict[str, Any], to_st: dict[str, Any], session_id: str) -> dict[str, Any]:
        origin = change.get("origin_raw") or {}
        min_x = float(origin.get("minX") or 0.0)
        max_y = float(origin.get("maxY") or 0.0)
        js = self._build_transition_js(change, from_st, to_st)
        raw = self.mcp.invoke(session_id, js, timeout_ms=60000)
        if not isinstance(raw, dict):
            raise McpError("嘉立创执行结果格式异常。", "BAD_WRITE_RESULT")
        if raw.get("saved") is False:
            raise McpError("嘉立创 pcb_Document.save() 返回 false，修改未能保存。", "SAVE_FAILED")
        actual = {
            "x_mm": round((float(raw.get("x") or 0.0) - min_x) * MIL_TO_MM, 3),
            "y_mm": round((max_y - float(raw.get("y") or 0.0)) * MIL_TO_MM, 3),
            "rotation": round((-float(raw.get("rotation") or 0.0)) % 360.0, 2),
            "value": str(raw.get("value") or ""),
            "designator": str(raw.get("designator") or ""),
        }
        action = change["action"]
        if action == "move":
            if abs(actual["x_mm"] - to_st["x_mm"]) > 0.03 or abs(actual["y_mm"] - to_st["y_mm"]) > 0.03:
                raise McpError(f"位置校验未通过：期望 ({to_st['x_mm']:.2f}, {to_st['y_mm']:.2f}) mm，实际 ({actual['x_mm']:.2f}, {actual['y_mm']:.2f}) mm。", "VERIFY_FAILED")
            if abs(((actual["rotation"] - to_st["rotation"] + 180.0) % 360.0) - 180.0) > 0.15:
                raise McpError(f"旋转角度校验未通过：期望 {to_st['rotation']}°，实际 {actual['rotation']}°。", "VERIFY_FAILED")
        elif action == "set_value":
            if actual["value"] != to_st["value"]:
                raise McpError(f"器件值校验未通过：期望“{to_st['value']}”，实际“{actual['value']}”。", "VERIFY_FAILED")
        elif action == "set_designator":
            if actual["designator"] != to_st["designator"]:
                raise McpError(f"位号校验未通过：期望 {to_st['designator']}，实际 {actual['designator']}。", "VERIFY_FAILED")
        return {"saved": True, "actual": actual}

    def _build_primitive_transition_js(self, change: dict[str, Any], from_st: dict[str, Any] | None, to_st: dict[str, Any] | None, mode: str) -> str:
        payload = {
            "action": str(change.get("action") or ""),
            "mode": str(mode or "execute"),
            "id": str(change.get("primitive_id") or (from_st or {}).get("id") or ""),
            "from": from_st,
            "to": to_st,
            "origin": change.get("origin_raw") or {},
            "has_pours": bool(self.snapshot.get("pours")),
        }
        return r"""
const P = __PAYLOAD__;
const ACTION = P.action;
const MODE = P.mode;
const ID = P.id || '';
const FROM = P.from;
const TO = P.to;
const ORIGIN = { minX: Number(P.origin.minX || 0), maxY: Number(P.origin.maxY || 0) };
const MIL = 0.0254;
const HAS_POURS = !!P.has_pours;
const r3 = (v) => Math.round(Number(v) * 1000) / 1000;
const rawX = (mm) => ORIGIN.minX + Number(mm) / MIL;
const rawY = (mm) => ORIGIN.maxY - Number(mm) / MIL;
const mmX = (raw) => (Number(raw) - ORIGIN.minX) * MIL;
const mmY = (raw) => (ORIGIN.maxY - Number(raw)) * MIL;

function linePatch(st) {
  return {
    net: String(st.net || ''),
    layer: Number(st.layer),
    startX: rawX(st.x1_mm),
    startY: rawY(st.y1_mm),
    endX: rawX(st.x2_mm),
    endY: rawY(st.y2_mm),
    lineWidth: Number(st.width_mm) / MIL,
  };
}
function lineState(l) {
  const sxv = l.startX !== undefined ? l.startX : l.x1;
  const syv = l.startY !== undefined ? l.startY : l.y1;
  const exv = l.endX !== undefined ? l.endX : l.x2;
  const eyv = l.endY !== undefined ? l.endY : l.y2;
  return {
    net: String(l.net || ''),
    layer: Number(l.layer),
    x1_mm: r3(mmX(sxv)), y1_mm: r3(mmY(syv)),
    x2_mm: r3(mmX(exv)), y2_mm: r3(mmY(eyv)),
    width_mm: r3(Number(l.lineWidth !== undefined ? l.lineWidth : (l.width || 0)) * MIL),
  };
}
function ringsFromComplex(cp) {
  let poly = cp && cp.polygon !== undefined ? cp.polygon : cp;
  if (!poly) return [];
  let sources;
  if (Array.isArray(poly) && poly.length && Array.isArray(poly[0])) sources = poly;
  else sources = [poly];
  const rings = [];
  for (const src of sources) {
    if (!Array.isArray(src) || src.length < 2) throw new Error('铺铜轮廓数据为空');
    if (src[0] === 'R') {
      const x = Number(src[1]), y = Number(src[2]), w = Number(src[3]), h = Number(src[4]);
      if (![x, y, w, h].every(Number.isFinite)) throw new Error('铺铜矩形轮廓参数异常');
      rings.push([[x, y], [x + w, y], [x + w, y - h], [x, y - h]].map(([px, py]) => [r3(mmX(px)), r3(mmY(py))]));
    } else if (src[0] === 'CIRCLE') {
      const cx = Number(src[1]), cy = Number(src[2]), rad = Number(src[3]);
      const pts = [];
      for (let k = 0; k < 24; k++) {
        const a = 2 * Math.PI * k / 24;
        pts.push([r3(mmX(cx + rad * Math.cos(a))), r3(mmY(cy + rad * Math.sin(a)))]);
      }
      rings.push(pts);
    } else {
      const pts = [];
      let i = 0;
      while (i < src.length) {
        const t = src[i];
        if (t === 'L') { i++; continue; }
        if (t === 'ARC' || t === 'CARC' || t === 'C') {
          throw new Error('该铺铜轮廓包含圆弧或贝塞尔曲线，当前受控修改只支持矩形直线多边形');
        }
        const px = Number(t), py = Number(src[i + 1]);
        if (!Number.isFinite(px) || !Number.isFinite(py)) throw new Error('铺铜轮廓包含无法解析的图元：' + String(t));
        pts.push([px, py]); i += 2;
      }
      if (pts.length >= 2 && Math.abs(pts[0][0] - pts[pts.length - 1][0]) < 1e-6 && Math.abs(pts[0][1] - pts[pts.length - 1][1]) < 1e-6) pts.pop();
      if (pts.length < 3) throw new Error('铺铜轮廓顶点不足');
      rings.push(pts.map(([px, py]) => [r3(mmX(px)), r3(mmY(py))]));
    }
  }
  return rings;
}
function polyFromRing(ring) {
  const pts = Array.isArray(ring) ? ring.map((p) => [Number(p[0]), Number(p[1])]) : [];
  if (pts.length < 3 || !pts.every((p) => p.every(Number.isFinite))) throw new Error('铺铜轮廓无效');
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const minx = Math.min(...xs), maxx = Math.max(...xs), miny = Math.min(...ys), maxy = Math.max(...ys);
  const ux = new Set(xs.map((v) => Math.round(v * 100))), uy = new Set(ys.map((v) => Math.round(v * 100)));
  let poly;
  if (pts.length === 4 && ux.size === 2 && uy.size === 2) {
    poly = eda.pcb_MathPolygon.createPolygon(['R', rawX(minx), rawY(miny), (maxx - minx) / MIL, (maxy - miny) / MIL, 0, 0]);
  } else {
    const src = [rawX(pts[0][0]), rawY(pts[0][1]), 'L'];
    for (let i = 1; i < pts.length; i++) src.push(rawX(pts[i][0]), rawY(pts[i][1]));
    poly = eda.pcb_MathPolygon.createPolygon(src);
  }
  if (!poly) throw new Error('生成铺铜多边形失败');
  return poly;
}
function pourState(p) {
  if (!p) return null;
  return {
    net: String(p.net || ''),
    layer: Number(p.layer),
    name: String(p.pourName || ''),
    priority: Number(p.pourPriority || 0),
    fill_method: String(p.pourFillMethod || 'solid'),
    line_width_mm: r3(Number(p.lineWidth || 0)),
    preserve_silos: !!p.preserveSilos,
    rings_mm: ringsFromComplex(p.complexPolygon),
  };
}
function pourPatch(st) {
  const rings = st.rings_mm || [];
  if (!rings.length) throw new Error('铺铜轮廓为空，无法修改');
  return {
    net: String(st.net || ''),
    layer: Number(st.layer),
    complexPolygon: polyFromRing(rings[0]),
    pourFillMethod: String(st.fill_method || 'solid'),
    preserveSilos: !!st.preserve_silos,
    pourName: String(st.name || ''),
    pourPriority: Number(st.priority || 0),
    lineWidth: Number(st.line_width_mm || 0.2),
  };
}
async function rebuildPours() {
  try {
    const res = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
    return Array.isArray(res) ? res.length : 0;
  } catch (e) {
    throw new Error('重建覆铜失败：' + (e && e.message ? e.message : String(e)));
  }
}
function viaState(v) {
  if (!v) return null;
  const gx = v.x !== undefined ? v.x : (typeof v.getState_X === 'function' ? v.getState_X() : 0);
  const gy = v.y !== undefined ? v.y : (typeof v.getState_Y === 'function' ? v.getState_Y() : 0);
  const gd = v.diameter !== undefined ? v.diameter : (typeof v.getState_Diameter === 'function' ? v.getState_Diameter() : 0);
  let gh = v.holeDiameter !== undefined ? v.holeDiameter : (typeof v.getState_HoleDiameter === 'function' ? v.getState_HoleDiameter() : undefined);
  if (gh === undefined) gh = v.hole !== undefined ? v.hole : 0;
  return {
    net: String(v.net || ''),
    x_mm: r3(mmX(gx)), y_mm: r3(mmY(gy)),
    diameter_mm: r3(Number(gd) * MIL), hole_mm: r3(Number(gh) * MIL),
  };
}
function viaPatch(st) {
  return {
    net: String(st.net || ''),
    x: rawX(st.x_mm), y: rawY(st.y_mm),
    holeDiameter: Number(st.hole_mm) / MIL,
    diameter: Number(st.diameter_mm) / MIL,
  };
}
async function linesAll() { return (await eda.pcb_PrimitiveLine.getAll()) || []; }
async function poursAll() { return (await eda.pcb_PrimitivePour.getAll()) || []; }
async function viasAll() { return (await eda.pcb_PrimitiveVia.getAll()) || []; }

let actual = null, createdId = '', rebuilt = 0;

if (ACTION === 'add_track') {
  if (MODE === 'undo') {
    if (!ID) throw new Error('缺少要删除的走线图元 ID');
    const ret = await eda.pcb_PrimitiveLine.delete(ID);
    if (ret === false) throw new Error('删除走线失败：API 返回 false');
    if (HAS_POURS) rebuilt = await rebuildPours();
    if ((await linesAll()).some((x) => x.primitiveId === ID)) throw new Error('撤销新增后仍能读取到该走线');
    actual = null;
  } else {
    const lp = linePatch(TO);
    const created = await eda.pcb_PrimitiveLine.create(lp.net, lp.layer, lp.startX, lp.startY, lp.endX, lp.endY, lp.lineWidth, false);
    if (!created || !created.primitiveId) throw new Error('创建走线失败：API 未返回图元 ID');
    createdId = created.primitiveId;
    if (HAS_POURS) rebuilt = await rebuildPours();
    const found = (await linesAll()).find((x) => x.primitiveId === createdId);
    if (!found) throw new Error('创建后未能在画布中读到新走线');
    actual = Object.assign({ id: createdId }, lineState(found));
  }
} else if (ACTION === 'update_track') {
  if (!ID) throw new Error('缺少走线图元 ID');
  const cur = (await linesAll()).find((x) => x.primitiveId === ID);
  if (!cur) throw new Error('当前工程中找不到走线 ' + ID);
  // 只发送真正发生变化的字段：如果只是改线宽却把四舍五入后的坐标一起传回，EDA 可能微调端点并触发自动分段、更换图元 ID。
  const curSt = lineState(cur);
  const patch = {};
  if (String(TO.net || '') !== curSt.net) patch.net = String(TO.net || '');
  if (Number(TO.layer) !== curSt.layer) patch.layer = Number(TO.layer);
  for (const [k, rawKey, fn] of [['x1_mm', 'startX', rawX], ['y1_mm', 'startY', rawY], ['x2_mm', 'endX', rawX], ['y2_mm', 'endY', rawY]]) {
    if (Math.abs(Number(TO[k]) - Number(curSt[k])) > 0.01) patch[rawKey] = fn(TO[k]);
  }
  if (Math.abs(Number(TO.width_mm) - Number(curSt.width_mm)) > 0.005) patch.lineWidth = Number(TO.width_mm) / MIL;
  if (Object.keys(patch).length) {
    await eda.pcb_PrimitiveLine.modify(ID, patch);
    if (HAS_POURS) rebuilt = await rebuildPours();
  }
  let found = (await linesAll()).find((x) => x.primitiveId === ID);
  if (!found) {
    // 修改几何后 EDA 可能把相邻线段合并/重分段并分配新的图元 ID：按目标状态匹配替代图元，便于后续撤销。
    const cands = (await linesAll()).filter((x) => {
      const s = lineState(x);
      return s.net === String(TO.net || '') && s.layer === Number(TO.layer) &&
        Math.abs(s.x1_mm - Number(TO.x1_mm)) <= 0.05 && Math.abs(s.y1_mm - Number(TO.y1_mm)) <= 0.05 &&
        Math.abs(s.x2_mm - Number(TO.x2_mm)) <= 0.05 && Math.abs(s.y2_mm - Number(TO.y2_mm)) <= 0.05 &&
        Math.abs(s.width_mm - Number(TO.width_mm)) <= 0.05;
    });
    if (cands.length) {
      const tx = (Number(TO.x1_mm) + Number(TO.x2_mm)) / 2, ty = (Number(TO.y1_mm) + Number(TO.y2_mm)) / 2;
      cands.sort((a, b) => {
        const sa = lineState(a), sb = lineState(b);
        return Math.hypot((sa.x1_mm + sa.x2_mm) / 2 - tx, (sa.y1_mm + sa.y2_mm) / 2 - ty) - Math.hypot((sb.x1_mm + sb.x2_mm) / 2 - tx, (sb.y1_mm + sb.y2_mm) / 2 - ty);
      });
      found = cands[0];
    }
  }
  if (!found) throw new Error('修改后未能在画布中读到该走线');
  actual = Object.assign({ id: found.primitiveId }, lineState(found));
} else if (ACTION === 'delete_track') {
  if (MODE === 'undo') {
    const lp = linePatch(TO);
    const created = await eda.pcb_PrimitiveLine.create(lp.net, lp.layer, lp.startX, lp.startY, lp.endX, lp.endY, lp.lineWidth, false);
    if (!created || !created.primitiveId) throw new Error('恢复走线失败：API 未返回图元 ID');
    createdId = created.primitiveId;
    if (HAS_POURS) rebuilt = await rebuildPours();
    const found = (await linesAll()).find((x) => x.primitiveId === createdId);
    if (!found) throw new Error('恢复后未能在画布中读到走线');
    actual = Object.assign({ id: createdId }, lineState(found));
  } else {
    if (!ID) throw new Error('缺少要删除的走线图元 ID');
    const ret = await eda.pcb_PrimitiveLine.delete(ID);
    if (ret === false) throw new Error('删除走线失败：API 返回 false');
    if (HAS_POURS) rebuilt = await rebuildPours();
    if ((await linesAll()).some((x) => x.primitiveId === ID)) throw new Error('删除走线后仍能读取到该图元');
    actual = null;
  }
} else if (ACTION === 'add_via') {
  if (MODE === 'undo') {
    if (!ID) throw new Error('缺少要删除的过孔图元 ID');
    const ret = await eda.pcb_PrimitiveVia.delete(ID);
    if (ret === false) throw new Error('删除过孔失败：API 返回 false');
    if ((await viasAll()).some((x) => x.primitiveId === ID)) throw new Error('撤销新增后仍能读取到该过孔');
    actual = null;
  } else {
    const vp = viaPatch(TO);
    const created = await eda.pcb_PrimitiveVia.create(vp.net, vp.x, vp.y, vp.holeDiameter, vp.diameter);
    if (!created || !created.primitiveId) throw new Error('创建过孔失败：API 未返回图元 ID');
    createdId = created.primitiveId;
    const found = (await viasAll()).find((x) => x.primitiveId === createdId);
    if (!found) throw new Error('创建后未能在画布中读到新过孔');
    actual = Object.assign({ id: createdId }, viaState(found));
  }
} else if (ACTION === 'update_via') {
  if (!ID) throw new Error('缺少过孔图元 ID');
  const cur = (await viasAll()).find((x) => x.primitiveId === ID);
  if (!cur) throw new Error('当前工程中找不到过孔 ' + ID);
  const curSt = viaState(cur);
  const patch = {};
  if (String(TO.net || '') !== curSt.net) patch.net = String(TO.net || '');
  if (Math.abs(Number(TO.x_mm) - curSt.x_mm) > 0.005) patch.x = rawX(TO.x_mm);
  if (Math.abs(Number(TO.y_mm) - curSt.y_mm) > 0.005) patch.y = rawY(TO.y_mm);
  if (Math.abs(Number(TO.hole_mm) - curSt.hole_mm) > 0.002) patch.holeDiameter = Number(TO.hole_mm) / MIL;
  if (Math.abs(Number(TO.diameter_mm) - curSt.diameter_mm) > 0.002) patch.diameter = Number(TO.diameter_mm) / MIL;
  if (Object.keys(patch).length) await eda.pcb_PrimitiveVia.modify(ID, patch);
  let found = (await viasAll()).find((x) => x.primitiveId === ID);
  if (!found) {
    const cands = (await viasAll()).filter((x) => {
      const s = viaState(x);
      return s.net === String(TO.net || '') &&
        Math.abs(s.x_mm - Number(TO.x_mm)) <= 0.03 && Math.abs(s.y_mm - Number(TO.y_mm)) <= 0.03 &&
        Math.abs(s.diameter_mm - Number(TO.diameter_mm)) <= 0.03 && Math.abs(s.hole_mm - Number(TO.hole_mm)) <= 0.03;
    });
    if (cands.length) found = cands[0];
  }
  if (!found) throw new Error('修改后未能在画布中读到该过孔');
  actual = Object.assign({ id: found.primitiveId }, viaState(found));
} else if (ACTION === 'delete_via') {
  if (MODE === 'undo') {
    const vp = viaPatch(TO);
    const created = await eda.pcb_PrimitiveVia.create(vp.net, vp.x, vp.y, vp.holeDiameter, vp.diameter);
    if (!created || !created.primitiveId) throw new Error('恢复过孔失败：API 未返回图元 ID');
    createdId = created.primitiveId;
    const found = (await viasAll()).find((x) => x.primitiveId === createdId);
    if (!found) throw new Error('恢复后未能在画布中读到过孔');
    actual = Object.assign({ id: createdId }, viaState(found));
  } else {
    if (!ID) throw new Error('缺少要删除的过孔图元 ID');
    const ret = await eda.pcb_PrimitiveVia.delete(ID);
    if (ret === false) throw new Error('删除过孔失败：API 返回 false');
    if ((await viasAll()).some((x) => x.primitiveId === ID)) throw new Error('删除过孔后仍能读取到该图元');
    actual = null;
  }
} else if (ACTION === 'add_pour') {
  if (MODE === 'undo') {
    if (!ID) throw new Error('缺少要删除的铺铜图元 ID');
    const ret = await eda.pcb_PrimitivePour.delete(ID);
    if (ret === false) throw new Error('删除铺铜失败：API 返回 false');
    rebuilt = await rebuildPours();
    if ((await poursAll()).some((x) => x.primitiveId === ID)) throw new Error('撤销新增后仍能读取到该铺铜');
    actual = null;
  } else {
    const rings = TO.rings_mm || [];
    const created = await eda.pcb_PrimitivePour.create(
      TO.net, TO.layer, polyFromRing(rings[0]), TO.fill_method || 'solid', !!TO.preserve_silos,
      TO.name, Number(TO.priority || 0), Number(TO.line_width_mm || 0.2), false
    );
    if (!created || !created.primitiveId) throw new Error('创建铺铜失败：API 未返回图元 ID');
    createdId = created.primitiveId;
    rebuilt = await rebuildPours();
    const found = (await poursAll()).find((x) => x.primitiveId === createdId);
    if (!found) throw new Error('创建铺铜后重建覆铜时未能保留该铺铜（可能与现有铺铜或设计规则冲突）');
    actual = Object.assign({ id: createdId }, pourState(found));
  }
} else if (ACTION === 'update_pour') {
  if (!ID) throw new Error('缺少铺铜图元 ID');
  const cur = (await poursAll()).find((x) => x.primitiveId === ID);
  if (!cur) throw new Error('当前工程中找不到铺铜 ' + ID);
  // 只发送实际变化的字段；lineWidth 在嘉立创 modify 中不会持久化，传了也不生效，直接忽略。
  const curSt = pourState(cur);
  const patch = {};
  if (String(TO.net || '') !== curSt.net) patch.net = String(TO.net || '');
  if (Number(TO.layer) !== curSt.layer) patch.layer = Number(TO.layer);
  if (String(TO.name || '') !== curSt.name) patch.pourName = String(TO.name || '');
  if (String(TO.fill_method || 'solid') !== curSt.fill_method) patch.pourFillMethod = String(TO.fill_method || 'solid');
  if (Number(TO.priority || 0) !== curSt.priority) patch.pourPriority = Number(TO.priority || 0);
  if (!!TO.preserve_silos !== curSt.preserve_silos) patch.preserveSilos = !!TO.preserve_silos;
  const toRings = JSON.stringify(TO.rings_mm || []);
  const curRings = JSON.stringify(curSt.rings_mm || []);
  if (toRings !== curRings) patch.complexPolygon = polyFromRing((TO.rings_mm || [])[0]);
  if (Object.keys(patch).length) await eda.pcb_PrimitivePour.modify(ID, patch);
  rebuilt = await rebuildPours();
  let found = (await poursAll()).find((x) => x.primitiveId === ID);
  if (!found) {
    const cands = (await poursAll()).filter((x) => {
      const s = pourState(x);
      return s.net === String(TO.net || '') && s.layer === Number(TO.layer) && s.name === String(TO.name || '') &&
        Math.abs(s.line_width_mm - Number(TO.line_width_mm || 0.2)) <= 0.05 && JSON.stringify(s.rings_mm || []) === toRings;
    });
    if (cands.length) found = cands[0];
  }
  if (!found) throw new Error('修改铺铜后重建覆铜时未能保留该铺铜（可能与现有铺铜/层或设计规则冲突）');
  actual = Object.assign({ id: found.primitiveId }, pourState(found));
} else if (ACTION === 'delete_pour') {
  if (MODE === 'undo') {
    const rings = TO.rings_mm || [];
    const created = await eda.pcb_PrimitivePour.create(
      TO.net, TO.layer, polyFromRing(rings[0]), TO.fill_method || 'solid', !!TO.preserve_silos,
      TO.name, Number(TO.priority || 0), Number(TO.line_width_mm || 0.2), false
    );
    if (!created || !created.primitiveId) throw new Error('恢复铺铜失败：API 未返回图元 ID');
    createdId = created.primitiveId;
    rebuilt = await rebuildPours();
    const found = (await poursAll()).find((x) => x.primitiveId === createdId);
    if (!found) throw new Error('恢复铺铜后未能保留该铺铜（可能与现有铺铜或设计规则冲突）');
    actual = Object.assign({ id: createdId }, pourState(found));
  } else {
    if (!ID) throw new Error('缺少要删除的铺铜图元 ID');
    const ret = await eda.pcb_PrimitivePour.delete(ID);
    if (ret === false) throw new Error('删除铺铜失败：API 返回 false');
    rebuilt = await rebuildPours();
    if ((await poursAll()).some((x) => x.primitiveId === ID)) throw new Error('删除铺铜后仍能读取到该图元');
    actual = null;
  }
} else {
  throw new Error('不支持的图元修改类型: ' + ACTION);
}

const saved = await eda.pcb_Document.save();
if (saved === false) throw new Error('pcb_Document.save() 返回 false，修改未能保存');
return { saved: true, actual, created_id: createdId, rebuilt };
""".replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))

    def _exec_primitive_via_mcp(self, change: dict[str, Any], from_st: dict[str, Any] | None, to_st: dict[str, Any] | None, session_id: str, mode: str = "execute") -> dict[str, Any]:
        target = str(change.get("target_type") or "")
        action = str(change.get("action") or "")
        js = self._build_primitive_transition_js(change, from_st, to_st, mode)
        raw = self.mcp.invoke(session_id, js, timeout_ms=120000)
        if not isinstance(raw, dict):
            raise McpError("嘉立创执行结果格式异常。", "BAD_WRITE_RESULT")
        if raw.get("saved") is False:
            raise McpError("嘉立创 pcb_Document.save() 返回 false，修改未能保存。", "SAVE_FAILED")
        actual = raw.get("actual")
        if to_st is None:
            if actual is not None:
                raise McpError(f"删除校验未通过：{target} 图元仍存在。", "VERIFY_FAILED")
            return {"saved": True, "actual": None}
        if not isinstance(actual, dict):
            raise McpError("嘉立创执行结果缺少图元状态，无法核验写入结果。", "BAD_WRITE_RESULT")
        new_id = str(actual.get("id") or "")
        if mode == "execute" and action.startswith("add_"):
            if not new_id:
                raise McpError("新增图元未返回 primitiveId，无法确认写入结果。", "VERIFY_FAILED")
        if not self._primitive_state_matches(target, actual, to_st):
            detail = json.dumps(actual, ensure_ascii=False)[:260]
            raise McpError(f"{self._primitive_noun(target)}状态校验未通过：实际 {detail}", "VERIFY_FAILED")
        return {"saved": True, "actual": actual}

    def _wait_disk_change(self, project_path: str, fp_before: str) -> bool:
        if not fp_before:
            return False
        for _ in range(4):
            time.sleep(0.25)
            if _project_pcb_fingerprint(project_path) != fp_before:
                return True
        return False

    def confirm_change(self, change_id: str) -> dict[str, Any]:
        cid = str(change_id or "").strip()
        with self.lock:
            c = self.changes.get(cid)
            if not c:
                return {"ok": False, "error": {"message": f"找不到变更 {cid}。", "code": "CHANGE_NOT_FOUND"}}
            if c.get("status") in ("executing", "undoing"):
                return {"ok": False, "error": {"message": "该变更正在执行中，请稍候。", "code": "CHANGE_BUSY"}, "change": self._public_change(c)}
            if c.get("status") != "pending":
                return {"ok": False, "error": {"message": f"该变更当前状态为「{CHANGE_STATUS_LABELS.get(str(c.get('status')), c.get('status'))}」，不能再次执行。", "code": "CHANGE_NOT_PENDING"}, "change": self._public_change(c)}
            block = self._write_block_reason()
            if block:
                return {"ok": False, "error": {"message": block, "code": "WRITE_BLOCKED"}, "change": self._public_change(c), "state": self.state_dict()}
            stale = self._change_stale_reason(c, "pending")
            if stale:
                c["status"] = "stale"
                c["error"] = stale
                c["updated_at"] = _now_iso()
                c["updated_ts"] = time.time()
                self._save_changes()
                return {"ok": False, "error": {"message": stale, "code": "CHANGE_STALE"}, "change": self._public_change(c), "state": self.state_dict()}
            session_id = str((self.attached_session or {}).get("session_id") or "")
            project_path = str((c.get("board") or {}).get("project_path") or "")
            c["status"] = "executing"
            c["error"] = ""
            c["updated_at"] = _now_iso()
            c["updated_ts"] = time.time()
            self._save_changes()
        try:
            backup = self._backup_project(c)
            with self.lock:
                c["backup"] = backup
                self._save_changes()
            fp_before = _project_pcb_fingerprint(project_path) if project_path and Path(project_path).exists() else ""
            is_prim = self._is_primitive_change(c)
            res = self._exec_primitive_via_mcp(c, c["before"], c["after"], session_id, "execute") if is_prim else self._exec_via_mcp(c, c["before"], c["after"], session_id)
            disk_ok = self._wait_disk_change(project_path, fp_before) if fp_before else None
            sync_err = ""
            try:
                self.sync_board()
            except Exception as ex:
                sync_err = getattr(ex, "message", str(ex))
            with self.lock:
                now_iso = _now_iso()
                after_actual = res.get("actual") or {}
                if is_prim and isinstance(after_actual, dict) and after_actual.get("id"):
                    # 新增图元拿到新 ID；修改图元时如果 EDA 自动重分段换了 ID，也记录下来供撤销时定位。
                    c["primitive_id"] = str(after_actual.get("id") or "")
                c["status"] = "executed"
                c["executed_at"] = now_iso
                c["updated_at"] = now_iso
                c["updated_ts"] = time.time()
                c["result"] = {"saved": True, "disk_verified": disk_ok, "after_actual": after_actual, "sync_error": sync_err}
                if not sync_err:
                    if is_prim:
                        self._bump(
                            selected_component=None,
                            highlighted_net=None,
                            focus=None,
                            preview_change_id=None,
                            stale=False,
                        )
                    else:
                        new_des = str(c["after"].get("designator") or "")
                        self._bump(
                            selected_component=new_des,
                            highlighted_net=None,
                            focus={"type": "component", "designator": new_des, "ts": time.time()},
                            preview_change_id=None,
                            stale=False,
                        )
                self._save_changes()
                payload = self.board_payload()
                pub = self._public_change(c)
            out: dict[str, Any] = {"ok": True, "summary": f"{c.get('title')} · 已执行并保存", "change": pub, "board": payload}
            warns: list[str] = []
            if isinstance(backup, dict) and backup.get("skipped") and backup.get("reason"):
                warns.append(str(backup.get("reason")))
            if not disk_ok and fp_before:
                warns.append("修改已写入编辑器并调用保存，但未检测到工程磁盘文件变化，请确认工程是否已真正保存。")
            if sync_err:
                warns.append(f"修改已执行，但自动刷新板图失败：{sync_err}。请稍后手动点一次「同步嘉立创板图」。")
            if warns:
                out["warning"] = "；".join(warns)
            return out
        except Exception as ex:
            msg = getattr(ex, "message", str(ex)) or "执行失败"
            with self.lock:
                c["status"] = "failed"
                c["error"] = msg
                c["updated_at"] = _now_iso()
                c["updated_ts"] = time.time()
                self._save_changes()
                pub = self._public_change(c)
                state = self.state_dict()
            return {"ok": False, "error": {"message": msg, "code": getattr(ex, "code", "WRITE_FAILED")}, "change": pub, "state": state}

    def cancel_change(self, change_id: str) -> dict[str, Any]:
        cid = str(change_id or "").strip()
        with self.lock:
            c = self.changes.get(cid)
            if not c:
                return {"ok": False, "error": {"message": f"找不到变更 {cid}。", "code": "CHANGE_NOT_FOUND"}}
            if c.get("status") == "cancelled":
                return {"ok": True, "summary": "变更已取消", "change": self._public_change(c), "state": self.state_dict()}
            if c.get("status") != "pending":
                return {"ok": False, "error": {"message": "只有「待确认」的变更可以取消。", "code": "CHANGE_NOT_PENDING"}, "change": self._public_change(c)}
            c["status"] = "cancelled"
            c["updated_at"] = _now_iso()
            c["updated_ts"] = time.time()
            if self.state.get("preview_change_id") == cid:
                self._bump(preview_change_id=None, focus=None)
            self._save_changes()
            return {"ok": True, "summary": f"已取消变更 {cid}", "change": self._public_change(c), "state": self.state_dict()}

    def undo_change(self, change_id: str) -> dict[str, Any]:
        cid = str(change_id or "").strip()
        with self.lock:
            c = self.changes.get(cid)
            if not c:
                return {"ok": False, "error": {"message": f"找不到变更 {cid}。", "code": "CHANGE_NOT_FOUND"}}
            if c.get("status") in ("executing", "undoing"):
                return {"ok": False, "error": {"message": "该变更正在处理中，请稍候。", "code": "CHANGE_BUSY"}, "change": self._public_change(c)}
            if c.get("status") not in ("executed", "undo_failed"):
                return {"ok": False, "error": {"message": "只有「已执行」的变更可以撤销。", "code": "CHANGE_NOT_UNDOABLE"}, "change": self._public_change(c)}
            block = self._write_block_reason()
            if block:
                return {"ok": False, "error": {"message": block, "code": "WRITE_BLOCKED"}, "change": self._public_change(c), "state": self.state_dict()}
            stale = self._change_stale_reason(c, "after")
            if stale:
                return {"ok": False, "error": {"message": f"无法撤销：{stale}", "code": "CHANGE_STALE"}, "change": self._public_change(c), "state": self.state_dict()}
            session_id = str((self.attached_session or {}).get("session_id") or "")
            project_path = str((c.get("board") or {}).get("project_path") or "")
            c["status"] = "undoing"
            c["error"] = ""
            c["updated_at"] = _now_iso()
            c["updated_ts"] = time.time()
            self._save_changes()
        try:
            backup = self._backup_project(c, suffix="_undo")
            with self.lock:
                c["undo_backup"] = backup
                self._save_changes()
            fp_before = _project_pcb_fingerprint(project_path) if project_path and Path(project_path).exists() else ""
            is_prim = self._is_primitive_change(c)
            if is_prim:
                p_action = str(c.get("action") or "")
                if p_action.startswith("add_"):
                    from_st = dict(c.get("after") or {})
                    from_st["id"] = str(c.get("primitive_id") or "")
                    to_st = None
                elif p_action.startswith("delete_"):
                    from_st = None
                    to_st = c.get("before")
                else:
                    from_st = dict(c.get("after") or {})
                    from_st["id"] = str(c.get("primitive_id") or "")
                    to_st = c.get("before")
                res = self._exec_primitive_via_mcp(c, from_st, to_st, session_id, "undo")
            else:
                res = self._exec_via_mcp(c, c["after"], c["before"], session_id)
            disk_ok = self._wait_disk_change(project_path, fp_before) if fp_before else None
            sync_err = ""
            try:
                self.sync_board()
            except Exception as ex:
                sync_err = getattr(ex, "message", str(ex))
            with self.lock:
                now_iso = _now_iso()
                c["status"] = "undone"
                c["undone_at"] = now_iso
                c["updated_at"] = now_iso
                c["updated_ts"] = time.time()
                c["result_undo"] = {"saved": True, "disk_verified": disk_ok, "after_actual": res.get("actual") or {}, "sync_error": sync_err}
                if not sync_err:
                    if is_prim:
                        self._bump(
                            selected_component=None,
                            highlighted_net=None,
                            focus=None,
                            preview_change_id=None,
                            stale=False,
                        )
                    else:
                        back_des = str(c["before"].get("designator") or "")
                        self._bump(
                            selected_component=back_des,
                            highlighted_net=None,
                            focus={"type": "component", "designator": back_des, "ts": time.time()},
                            preview_change_id=None,
                            stale=False,
                        )
                self._save_changes()
                payload = self.board_payload()
                pub = self._public_change(c)
            out: dict[str, Any] = {"ok": True, "summary": f"已撤销：{c.get('title')}", "change": pub, "board": payload}
            warns_u: list[str] = []
            if not disk_ok and fp_before:
                warns_u.append("撤销已写入编辑器并调用保存，但未检测到工程磁盘文件变化，请确认工程是否已真正保存。")
            if sync_err:
                warns_u.append(f"撤销已执行，但自动刷新板图失败：{sync_err}。请稍后手动点一次「同步嘉立创板图」。")
            if warns_u:
                out["warning"] = "；".join(warns_u)
            return out
        except Exception as ex:
            msg = getattr(ex, "message", str(ex)) or "撤销失败"
            with self.lock:
                c["status"] = "undo_failed"
                c["error"] = msg
                c["updated_at"] = _now_iso()
                c["updated_ts"] = time.time()
                self._save_changes()
                pub = self._public_change(c)
                state = self.state_dict()
            return {"ok": False, "error": {"message": msg, "code": getattr(ex, "code", "WRITE_FAILED")}, "change": pub, "state": state}

    # ---------- AI 工具 ----------
    def _find_component(self, designator: str) -> dict[str, Any] | None:
        d = (designator or "").strip().upper()
        for c in self.snapshot.get("components") or []:
            if str(c.get("designator", "")).upper() == d:
                return c
        return None

    def _jlc_view_enabled(self) -> bool:
        return bool(self.attached_session) and (self.settings.get("ui") or {}).get("allow_view_actions", True) and self.snapshot.get("source") == "jlc"

    def _jlc_control(self, method: str, *args: Any) -> tuple[bool, str]:
        if not self.attached_session:
            return False, "未连接嘉立创 EDA"
        if self.snapshot.get("source") == "local":
            return False, "当前离线板图为只读，未联动嘉立创 EDA"
        if self.snapshot.get("source") != "jlc":
            return False, "当前是演示板，未联动嘉立创"
        if not (self.settings.get("ui") or {}).get("allow_view_actions", True):
            return False, "已在设置中关闭“允许 AI 联动视图”"
        fn = getattr(self.bridge, method)
        try:
            fn(self.attached_session["session_id"], *args)
            return True, ""
        except JlcError as ex:
            return False, ex.message
        except Exception as ex:
            return False, str(ex)

    def execute_tool(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = args or {}
        name = str(name or "")
        if name == "select_component":
            des = str(args.get("designator") or "").strip()
            with self.lock:
                comp = self._find_component(des)
                if not comp:
                    return {"ok": False, "error": f"板图中没有找到位号为“{des}”的器件。", "state": self.state_dict()}
                real_des = comp.get("designator")
                self._bump(selected_component=real_des, focus={"type": "component", "designator": real_des, "ts": time.time()})
            located, jerr = self._jlc_control("select_component", real_des) if self._jlc_view_enabled() else (False, "")
            if located:
                summary = f"已选中 {real_des}，并在嘉立创 EDA 中定位"
            elif jerr and self._jlc_view_enabled():
                summary = f"已在本地工作台选中 {real_des}（嘉立创联动失败：{jerr}）"
            else:
                summary = f"已在本地工作台选中 {real_des}"
            with self.lock:
                info = {"designator": real_des, "jlc_located": located}
                if jerr:
                    info["jlc_error"] = jerr
                return {
                    "ok": True,
                    "summary": summary,
                    "designator": real_des,
                    "value": comp.get("value"),
                    "footprint": comp.get("footprint"),
                    "info": info,
                    "state": self.state_dict(),
                }

        if name == "highlight_net":
            net_in = str(args.get("net") or "").strip()
            with self.lock:
                matched = None
                for n in self.snapshot.get("nets") or []:
                    if n.get("name") == net_in:
                        matched = n["name"]
                        break
                if matched is None:
                    for n in self.snapshot.get("nets") or []:
                        if str(n.get("name", "")).lower() == net_in.lower():
                            matched = n["name"]
                            break
                if matched is None:
                    return {"ok": False, "error": f"板图中没有网络“{net_in}”。可用网络示例：{', '.join(str(n.get('name')) for n in (self.snapshot.get('nets') or [])[:10])}", "state": self.state_dict()}
                self._bump(highlighted_net=matched, focus={"type": "net", "net": matched, "ts": time.time()})
            located, jerr = self._jlc_control("highlight_net", matched) if self._jlc_view_enabled() else (False, "")
            if located:
                summary = f"已高亮网络 {matched}（工作台 + 嘉立创 EDA）"
            elif jerr and self._jlc_view_enabled():
                summary = f"已在本地工作台高亮 {matched}（嘉立创联动失败：{jerr}）"
            else:
                summary = f"已在本地工作台高亮网络 {matched}"
            with self.lock:
                info = {"net": matched, "jlc_highlighted": located}
                if jerr:
                    info["jlc_error"] = jerr
                return {"ok": True, "summary": summary, "net": matched, "info": info, "state": self.state_dict()}

        if name == "clear_focus":
            with self.lock:
                self._reset_live_selection_state_locked()
                self._bump(selected_component=None, highlighted_net=None, focus=None, preview_change_id=None,
                           live_selection=None)
            cleared, jerr = self._jlc_control("clear_highlight") if self._jlc_view_enabled() else (False, "")
            summary = "已清除选中与网络高亮" + ("（嘉立创 EDA 已同步）" if cleared else "")
            return {"ok": True, "summary": summary, "info": {"jlc_cleared": cleared}, "state": self.state_dict()}

        if name == "run_drc":
            with self.lock:
                is_demo = self.snapshot.get("source") == "demo"
                is_local = self.snapshot.get("source") == "local"
                attached = self.attached_session
            if is_local:
                return {
                    "ok": False,
                    "error": "当前离线板图来自本地工程文件（只读），没有嘉立创实时 DRC 数据；请连接嘉立创 EDA 并同步后再运行实时 DRC。",
                    "state": self.state_dict(),
                }
            if is_demo:
                with self.lock:
                    self.snapshot["checks"] = self.snapshot.get("checks") or []
                    drc = self.snapshot.get("drc") or {}
                    total = int(drc.get("total") or 0)
                    return {
                        "ok": True,
                        "summary": f"演示板 DRC：{total} 项示例违规（合成的演示结果，不会调用嘉立创 EDA）",
                        "info": {"drc_total": total, "drc_state": drc.get("state"), "demo": True},
                        "state": self.state_dict(),
                    }
            if not attached:
                return {"ok": False, "error": "当前是上次同步的缓存板图，尚未连接嘉立创 EDA，无法运行实时 DRC。", "state": self.state_dict()}
            try:
                raw = self.bridge.run_drc(attached["session_id"])
            except JlcError as ex:
                return {"ok": False, "error": f"嘉立创 DRC 运行失败：{ex.message}", "state": self.state_dict()}
            with self.lock:
                drc = apply_jlc_drc(self.snapshot, raw or {})
                self._bump()
                self._save_cache()
                groups = [f"{g.get('label') or g.get('name')}×{g.get('count')}" for g in (drc.get("groups") or [])]
                top = [f"{v.get('type_label') or v.get('type')} @ {v.get('designator') or '—'}: {v.get('explanation') or ''}" for v in (drc.get("violations") or [])[:15]]
                total = int(drc.get("total") or 0)
                summary = f"DRC 完成：{'未发现违规' if total == 0 else f'发现 {total} 项违规'}"
                return {
                    "ok": True,
                    "summary": summary,
                    "drc": {"state": drc.get("state"), "total": total, "groups": groups, "violations": top},
                    "info": {"drc_total": total, "drc_state": drc.get("state")},
                    "state": self.state_dict(),
                }

        if name == "get_component":
            des = str(args.get("designator") or "").strip()
            with self.lock:
                comp = self._find_component(des)
                if not comp:
                    return {"ok": False, "error": f"板图中没有找到位号为“{des}”的器件。", "state": self.state_dict()}
                pads = [{"number": p.get("number"), "net": p.get("net") or "", "layer": p.get("layer"), "x_mm": round(p.get("x", 0) * MIL_TO_MM, 2), "y_mm": round(p.get("y", 0) * MIL_TO_MM, 2), "size_mm": [round(p.get("w", 0) * MIL_TO_MM, 2), round(p.get("h", 0) * MIL_TO_MM, 2)]} for p in (comp.get("pads") or [])]
                detail = {
                    "designator": comp.get("designator"), "value": comp.get("value"), "name": comp.get("name"),
                    "footprint": comp.get("footprint"), "layer": comp.get("layer"),
                    "position_mm": [round(comp.get("x", 0) * MIL_TO_MM, 2), round(comp.get("y", 0) * MIL_TO_MM, 2)],
                    "rotation": comp.get("rotation"), "manufacturer": comp.get("manufacturer"),
                    "supplier": comp.get("supplier"), "supplier_id": comp.get("supplier_id"),
                    "attrs": comp.get("attrs") or {}, "pads": pads,
                }
                return {"ok": True, "summary": f"已读取 {comp.get('designator')} 的详情", "component": detail, "state": self.state_dict()}

        if name == "propose_component_change":
            return self.propose_component_change(args)

        if name == "list_board_primitives":
            return self.list_board_primitives(args)

        if name == "propose_primitive_change":
            return self.propose_primitive_change(args)

        if name == "jlc_api_doc":
            search = str(args.get("search") or "").strip() or None
            class_name = str(args.get("class_name") or "").strip() or None
            method_name = str(args.get("method_name") or "").strip() or None
            if class_name and search:
                search, class_name = None, class_name  # search 与 className 互斥，优先 className
            try:
                doc = self.mcp.doc_api(search=search, class_name=class_name, method_name=method_name)
            except McpError as ex:
                return {"ok": False, "error": f"查询嘉立创 API 文档失败：{ex.message}", "state": self.state_dict()}
            compact = _compact_doc(doc)
            names = ""
            if isinstance(compact, dict):
                keys = list(compact.keys())
                names = ", ".join(str(k) for k in keys[:25])
            elif isinstance(compact, list):
                names = ", ".join(str((x or {}).get("name") or (x or {}).get("methodName") or "") for x in compact[:25] if isinstance(x, dict))
            return {"ok": True, "summary": f"已从嘉立创 API 文档取出内容（{names or '无条目'}）", "doc": compact, "state": self.state_dict()}

        if name == "jlc_mcp":
            action = str(args.get("action") or "").strip().lower()
            try:
                if action == "help":
                    path = str(args.get("path") or "").strip()
                    if action == "help" and not path:
                        data = self.mcp.call("lceda-pro.help", {})
                    else:
                        data = self.mcp.help(path)
                    return {"ok": True, "summary": f"已查询嘉立创 MCP 帮助：{path or '总览'}", "result": _compact_doc(data), "state": self.state_dict()}
                if action == "discover":
                    query = str(args.get("query") or "").strip()
                    limit = int(args.get("limit") or 20)
                    data = self.mcp.discover(query, limit=max(1, min(limit, 40)))
                    return {"ok": True, "summary": f"已在嘉立创 MCP 中检索“{query}”（最多 {limit} 条）", "result": _compact_doc(data), "state": self.state_dict()}
                if action == "call":
                    path = str(args.get("path") or "").strip()
                    if path not in MCP_READONLY_PATHS:
                        return {"ok": False, "error": f"出于安全考虑，AI 只能通过 jlc_mcp 直接调用只读命令（允许：{', '.join(sorted(MCP_READONLY_PATHS))}）。修改板图请使用 propose_component_change（器件）或 propose_primitive_change（走线/铺铜/过孔）生成待确认变更。", "state": self.state_dict()}
                    inp = args.get("input")
                    if inp is None:
                        inp = {}
                    if not isinstance(inp, dict):
                        return {"ok": False, "error": "jlc_mcp 的 input 必须是 JSON 对象。", "state": self.state_dict()}
                    data = self.mcp.call(path, inp, timeout=45.0)
                    return {"ok": True, "summary": f"已通过 MCP 调用只读命令 {path}", "result": _compact_doc(data), "state": self.state_dict()}
                return {"ok": False, "error": "jlc_mcp 的 action 只支持 help / discover / call。", "state": self.state_dict()}
            except McpError as ex:
                return {"ok": False, "error": f"嘉立创 MCP 调用失败：{ex.message}", "state": self.state_dict()}

        if name == "easyeda_skill":
            if not self.easyeda_skill.enabled:
                return {
                    "ok": False,
                    "error": "EasyEDA 画板约束技能当前未启用；请在板图工作区左侧栏打开「是否启用这个技能」后再调用。",
                    "code": "SKILL_DISABLED",
                    "state": self.state_dict(),
                }
            res = self.easyeda_skill.ai_tool(args)
            res.setdefault("state", self.state_dict())
            return res

        if name.startswith("lcsc_"):
            return lcsc_ai_tool(name, args)

        return {"ok": False, "error": f"未知工具：{name}", "state": self.state_dict()}

    # ---------- 直接操作 / 截屏 ----------
    def run_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        action = str(action or "")
        payload = payload or {}
        if action in ("select_component", "highlight_net", "clear_focus", "run_drc"):
            return self.execute_tool(action, payload)
        if action == "zoom_board":
            ok, jerr = self._jlc_control("zoom_board") if self._jlc_view_enabled() else (False, "")
            return {"ok": True, "summary": "已在嘉立创 EDA 中适应板框" if ok else "已适应板框", "state": self.state_dict(), "info": {"jlc": ok, "jlc_error": jerr}}
        if action == "select_primitive":
            pid = str(payload.get("primitive_id") or payload.get("id") or "").strip()
            if not pid:
                raise JlcError("缺少要定位的图元 id", "BAD_REQUEST")
            if not self._jlc_view_enabled():
                return {"ok": False, "error": "未连接嘉立创 EDA 或当前不是实时板图，无法在嘉立创中定位图元。", "state": self.state_dict()}
            try:
                self.bridge.select_primitive(self.attached_session["session_id"], pid)
            except JlcError as ex:
                return {"ok": False, "error": f"嘉立创定位图元失败：{ex.message}", "state": self.state_dict()}
            self.trigger_live_selection_refresh()
            return {"ok": True, "summary": f"已在嘉立创 EDA 中选中并缩放到图元 {pid}", "state": self.state_dict()}
        raise JlcError(f"不支持的操作：{action}", "BAD_REQUEST")

    # ---------- 导出 ----------
    def export_report(self, conversation: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        with self.lock:
            snap = copy.deepcopy(self.snapshot)
            md = build_report_markdown(snap, conversation=conversation or [])
        safe_name = HTML_ESCAPE_RE.sub("_", str(snap.get("board") or "PCB"))[:40] or "PCB"
        fname = f"PCB审查报告_{safe_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        fpath = EXPORT_DIR / fname
        fpath.write_text(md, encoding="utf-8")
        return {"ok": True, "url": "/api/exports/" + urllib.parse.quote(fname), "file": fname, "path": str(fpath), "size": len(md.encode("utf-8"))}

    def export_bom_csv(self) -> tuple[str, bytes]:
        with self.lock:
            snap = copy.deepcopy(self.snapshot)
        csv_text = bom_csv(snap)
        safe_name = HTML_ESCAPE_RE.sub("_", str(snap.get("board") or "PCB"))[:40] or "PCB"
        fname = f"BOM_{safe_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        return fname, csv_text.encode("utf-8")


# ---------------------------------------------------------------------------
# HTTP Handler
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PBCCopilot/0.1"
    ctx: AppContext

    # ---------- 工具 ----------
    def log_message(self, fmt: str, *args: Any) -> None:  # 安静一点
        pass

    def _send_bytes(self, status: int, data: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: Any, status: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, data, "application/json; charset=utf-8")

    def _error(self, message: str, status: int = 400, *, code: str = "BAD_REQUEST", detail: str = "", hint: str = "") -> None:
        self._json({"ok": False, "error": {"message": message, "code": code, "detail": detail, "hint": hint}}, status)

    def _read_raw(self, max_bytes: int = 16 * 1024 * 1024) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length <= 0:
            return b""
        if length > max_bytes:
            raise ValueError(f"请求体过大（上限 {max_bytes // (1024 * 1024)} MB）")
        return self.rfile.read(length)

    def _read_json(self, max_bytes: int = 8 * 1024 * 1024) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length <= 0:
            return {}
        if length > max_bytes:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as ex:
            raise ValueError(f"请求不是有效 JSON：{ex}") from ex
        return obj if isinstance(obj, dict) else {}

    def _serve_file(self, path: Path, *, download_name: str | None = None, cache: bool = False) -> None:
        if not path.exists() or not path.is_file():
            self._error("文件不存在", 404, code="NOT_FOUND")
            return
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        data = path.read_bytes()
        headers: dict[str, str] = {}
        if download_name:
            quoted = urllib.parse.quote(download_name)
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quoted}"
        if cache:
            headers["Cache-Control"] = "no-store"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if "Cache-Control" not in headers:
            self.send_header("Cache-Control", "no-cache")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------- GET ----------
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        try:
            if path == "/api/health":
                self._json({
                    "ok": True, "app": APP_NAME, "full_name": APP_FULL_NAME, "version": APP_VERSION,
                    "port": self.ctx.port, "pid": os.getpid(), "time": time.time(),
                    "data_dir": str(DATA_DIR),
                })
                return
            if path == "/api/bootstrap":
                self._json({
                    "ok": True,
                    "app": {"name": APP_NAME, "full_name": APP_FULL_NAME, "version": APP_VERSION, "port": self.ctx.port,
                            "data_dir": str(DATA_DIR), "base_dir": str(BASE_DIR), "pid": os.getpid()},
                    "settings": self.ctx.public_settings(),
                    "board": self.ctx.board_payload(),
                    "jlc": self.ctx.jlc_status(include_projects=True),
                    "changes": self.ctx.list_changes(),
                    "inventory": self.ctx.inventory.snapshot(),
                    "easyeda_skill": self.ctx.easyeda_skill.status(),
                    "lcsc": lcsc_status(),
                    "ai_history": self.ctx.get_ai_history(),
                })
                return
            if path == "/api/changes":
                self._json({"ok": True, "changes": self.ctx.list_changes()})
                return
            if path == "/api/inventory":
                self._json({"ok": True, "inventory": self.ctx.inventory.snapshot()})
                return
            if path == "/api/inventory/lcsc/status":
                self._json({"ok": True, **self.ctx.inventory.lcsc_status()})
                return
            if path == "/api/lcsc/status":
                self._json({"ok": True, "lcsc": lcsc_status()})
                return
            if path == "/api/settings":
                self._json({"ok": True, "settings": self.ctx.public_settings()})
                return
            if path == "/api/ai/history":
                qs = urllib.parse.parse_qs(parsed.query or "")
                key = (qs.get("project_key") or [""])[0]
                self._json({"ok": True, "history": self.ctx.get_ai_history(key)})
                return
            if path == "/api/ai/voice/status":
                self._json({"ok": True, "voice": voice_status()})
                return
            if path == "/api/ai/balance":
                try:
                    balance = fetch_balance(self.ctx.settings)
                    self._json({"ok": True, "balance": balance})
                except AiError as ex:
                    self._json({"ok": False, "error": {"message": ex.message, "code": ex.code, "detail": ex.detail, "hint": ex.hint}})
                except Exception as ex:
                    self._json({"ok": False, "error": {"message": f"余额查询失败：{ex}", "code": "BALANCE_FAILED"}})
                return
            if path == "/api/board":
                self._json({"ok": True, **self.ctx.board_payload()})
                return
            if path == "/api/project/docs":
                qs = urllib.parse.parse_qs(parsed.query or "")
                fresh = str((qs.get("fresh") or [""])[0]).strip().lower() in ("1", "true", "yes")
                self._json(self.ctx.project_docs(force=fresh))
                return
            if path == "/api/schematic":
                qs = urllib.parse.parse_qs(parsed.query or "")
                sheet_id = (qs.get("sheet") or [""])[0]
                self._json(self.ctx.schematic_page(sheet_id))
                return
            if path == "/api/jlc/status":
                self._json({"ok": True, **self.ctx.jlc_status(include_projects=True)})
                return
            if path == "/api/jlc/selection":
                self.ctx.trigger_live_selection_refresh()
                self._json({"ok": True, "state": self.ctx.state_dict()})
                return
            if path == "/api/skills/easyeda/status":
                self._json({"ok": True, "skill": self.ctx.easyeda_skill.status()})
                return
            if path == "/api/skills/easyeda/constraint":
                self._json({
                    "ok": True,
                    "constraint": easyeda_skill_constraint(self.ctx.settings),
                    "skill": self.ctx.easyeda_skill.status(),
                })
                return
            if path == "/api/jlc/projects":
                self._json({"ok": True, "projects": self.ctx.bridge.discover_projects(limit=30)})
                return
            if path == "/api/export/bom.csv":
                fname, data = self.ctx.export_bom_csv()
                quoted = urllib.parse.quote(fname)
                self._send_bytes(200, data, "text/csv; charset=utf-8", {"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"})
                return
            if path.startswith("/api/exports/"):
                name = path[len("/api/exports/"):]
                if "/" in name or "\\" in name or ".." in name:
                    self._error("非法文件名", 400)
                    return
                self._serve_file(EXPORT_DIR / name, download_name=name, cache=True)
                return
            # 静态资源
            if path in ("/", "/index.html"):
                self._serve_file(STATIC_DIR / "index.html", cache=True)
                return
            rel = path.lstrip("/")
            target = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() in target.parents and target.exists() and target.is_file():
                self._serve_file(target)
                return
            if path == "/favicon.ico":
                ico = BASE_DIR / "assets" / "icon.ico"
                if ico.exists():
                    self._serve_file(ico)
                    return
            self._error("未找到资源", 404, code="NOT_FOUND")
        except Exception as ex:
            traceback.print_exc()
            self._error(f"服务器内部错误：{ex}", 500, code="INTERNAL")

    # ---------- POST ----------
    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        try:
            if path == "/api/ai/history":
                body = self._read_json(max_bytes=4 * 1024 * 1024)
                res = self.ctx.save_ai_history(body.get("project_key"), body.get("messages"))
                self._json({"ok": True, **res})
                return
            if path == "/api/ai/chat":
                self._handle_chat()
                return
            if path == "/api/ai/transcribe":
                self._handle_transcribe()
                return
            if path == "/api/inventory/import/preview":
                body = self._read_json(max_bytes=48 * 1024 * 1024)
                res = self.ctx.inventory.import_preview(
                    filename=body.get("filename"), data_base64=body.get("data_base64"),
                    upload_id=body.get("upload_id"), sheet=body.get("sheet"),
                    header_row=body.get("header_row"))
                self._json({"ok": True, **res})
                return
            body = self._read_json()
            if path == "/api/settings":
                pub = self.ctx.update_settings(body)
                self._json({"ok": True, "settings": pub, "jlc": self.ctx.jlc_status(include_projects=False)})
                return
            if path == "/api/ai/test":
                temp = self.ctx._ai_settings_with_override(body)
                try:
                    result = test_connection(temp)
                    self._json({"ok": True, "result": result})
                except AiError as ex:
                    self._json({"ok": False, "error": {"message": ex.message, "code": ex.code, "detail": ex.detail, "hint": ex.hint}})
                return
            if path == "/api/ai/models":
                temp = self.ctx._ai_settings_with_override(body)
                try:
                    models = list_models(temp)
                    self._json({"ok": True, "models": models})
                except AiError as ex:
                    self._json({"ok": False, "error": {"message": ex.message, "code": ex.code, "detail": ex.detail, "hint": ex.hint}})
                return
            if path == "/api/board/demo":
                self._json({"ok": True, "board": self.ctx.load_demo()})
                return
            if path == "/api/mcp/start":
                try:
                    self.ctx.mcp.ensure_started()
                    self._json({"ok": True, "mcp": self.ctx.mcp.status()})
                except McpError as ex:
                    self._json({"ok": False, "error": {"message": ex.message, "code": ex.code}, "mcp": self.ctx.mcp.status()})
                return
            if path == "/api/mcp/stop":
                self.ctx.mcp.stop()
                self._json({"ok": True, "mcp": self.ctx.mcp.status()})
                return
            if path == "/api/skills/easyeda/toggle":
                skill_now = self.ctx.easyeda_skill.status()
                if not skill_now.get("installed"):
                    self._json({
                        "ok": False,
                        "error": {"message": "未找到内置的 EasyEDA API Skill（skills/easyeda-api/SKILL.md）。", "code": "NOT_INSTALLED"},
                        "skill": skill_now,
                    })
                    return
                enabled = bool(body.get("enabled", True))
                pub = self.ctx.update_settings({"skills": {"easyeda_api": {"enabled": enabled}}})
                self._json({"ok": True, "skill": self.ctx.easyeda_skill.status(), "settings": pub})
                return
            if path == "/api/skills/easyeda/constraint":
                # text 仅保存用户自己的补充约束；允许留空（留空表示只用内置只读内容）
                text = str(body.get("text") or "").strip()
                if len(text) > 60000:
                    self._json({
                        "ok": False,
                        "error": {"message": "补充约束内容过长（上限 60000 字符），请精简后再保存。", "code": "TOO_LONG"},
                    })
                    return
                pub = self.ctx.update_settings({"skills": {"easyeda_api": {"constraint": text}}})
                self._json({
                    "ok": True,
                    "constraint": easyeda_skill_constraint(self.ctx.settings),
                    "skill": self.ctx.easyeda_skill.status(),
                    "settings": pub,
                })
                return
            if path == "/api/skills/easyeda/constraint/revise":
                try:
                    res = revise_easyeda_skill_constraint(
                        self.ctx.settings,
                        str(body.get("text") or ""),
                        str(body.get("instruction") or ""),
                    )
                    self._json(res)
                except AiError as ex:
                    self._json({
                        "ok": False,
                        "error": {"message": ex.message, "code": ex.code, "detail": ex.detail, "hint": ex.hint},
                    })
                except Exception as ex:
                    self._json({"ok": False, "error": {"message": f"AI 辅助修改失败：{ex}", "code": "REVISE_FAILED"}})
                return
            m_ch = re.match(r"^/api/changes/([A-Za-z0-9_-]+)/(confirm|cancel|undo)$", path)
            if m_ch:
                cid, act = m_ch.group(1), m_ch.group(2)
                if act == "confirm":
                    res = self.ctx.confirm_change(cid)
                elif act == "cancel":
                    res = self.ctx.cancel_change(cid)
                else:
                    res = self.ctx.undo_change(cid)
                self._json(res)
                return
            if path == "/api/jlc/pick-project":
                res = self.ctx.pick_project_file(body.get("initial"))
                if res.get("error"):
                    self._json({"ok": False, "path": "", "error": {"message": res["error"], "code": "PICK_FAILED"}})
                else:
                    self._json({"ok": True, "path": res.get("path") or ""})
                return
            if path == "/api/local/open":
                payload = self.ctx.load_local(str(body.get("path") or ""), pcb_uuid=(str(body.get("pcb_uuid") or "") or None))
                self._json({"ok": True, "board": payload, "docs": self.ctx.project_docs(), "jlc": self.ctx.jlc_status(include_projects=False)})
                return
            if path == "/api/board/select":
                try:
                    res = self.ctx.select_pcb(str(body.get("pcb_uuid") or ""))
                    res["jlc"] = self.ctx.jlc_status(include_projects=False)
                    self._json(res)
                except JlcError as ex:
                    self._json({"ok": False, "error": {"message": ex.message, "code": ex.code}}, 200)
                return
            if path == "/api/project/new":
                try:
                    res = self.ctx.create_new_project(
                        str(body.get("name") or ""),
                        str(body.get("parent_dir") or ""),
                        str(body.get("description") or ""),
                    )
                    self._json(res)
                except JlcError as ex:
                    self._json({"ok": False, "error": {"message": ex.message, "code": ex.code}}, 200)
                except Exception as ex:
                    self._json({"ok": False, "error": {"message": f"新建工程失败：{ex}", "code": "NEW_PROJECT_FAILED"}}, 200)
                return
            if path == "/api/jlc/open":
                res = self.ctx.open_jlc(body.get("path"), bool(body.get("headless")))
                self._json({"ok": True, **res})
                return
            if path == "/api/jlc/attach":
                sync_flag = body.get("sync", True) is not False
                status, board_payload = self.ctx.attach_session(str(body.get("session_id") or ""), sync=sync_flag)
                res = {"ok": True, "jlc": status}
                if board_payload:
                    res["board"] = board_payload
                self._json(res)
                return
            if path == "/api/jlc/disconnect":
                status = self.ctx.disconnect_session()
                self._json({"ok": True, "jlc": status})
                return
            if path == "/api/jlc/sync":
                payload = self.ctx.sync_board()
                self._json({"ok": True, "board": payload, "jlc": self.ctx.jlc_status(include_projects=False)})
                return
            if path == "/api/jlc/action":
                try:
                    res = self.ctx.run_action(str(body.get("action") or ""), body.get("payload") or {})
                    self._json(res)
                except JlcError as ex:
                    self._json({"ok": False, "error": {"message": ex.message, "code": ex.code}}, 200)
                return
            if path == "/api/export/report":
                conv = body.get("conversation") if isinstance(body.get("conversation"), list) else []
                self._json(self.ctx.export_report(conv))
                return
            # ---------- 内嵌「库存 / 硬件物料核对清单」 ----------
            inv = self.ctx.inventory
            if path == "/api/inventory/import/apply":
                res = inv.import_apply(body.get("upload_id"), body.get("sheet"), body.get("header_row"), body.get("mapping"))
                self._json({"ok": True, **res})
                return
            if path == "/api/inventory/import/sample":
                self._json({"ok": True, **inv.import_sample()})
                return
            if path == "/api/inventory/toggle":
                res = inv.toggle(no=body.get("no"), key=body.get("key"), checked=body.get("checked"))
                self._json({"ok": True, **res})
                return
            if path == "/api/inventory/check_stock":
                self._json({"ok": True, **inv.check_stock()})
                return
            if path == "/api/inventory/usage/plan":
                self._json({"ok": True, **inv.usage_plan(sets=body.get("sets", 1), auto_buy=body.get("auto_buy", True))})
                return
            if path == "/api/inventory/usage/confirm":
                res = inv.usage_confirm(mode=body.get("mode", "deduct"), sets=body.get("sets", 1), auto_buy=body.get("auto_buy", True))
                self._json({"ok": True, **res})
                return
            if path == "/api/inventory/reload":
                self._json({"ok": True, **inv.reload_file()})
                return
            if path == "/api/inventory/clear":
                self._json({"ok": True, **inv.clear_checklist()})
                return
            if path == "/api/inventory/export/checklist":
                self._json({"ok": True, **inv.export_checklist(body.get("format", "xlsx"))})
                return
            if path == "/api/inventory/purchase/plan":
                self._json({"ok": True, **inv.purchase_plan(sets=body.get("sets", 1), use_stock=body.get("use_stock", True))})
                return
            if path == "/api/inventory/purchase/confirm":
                self._json({"ok": True, **inv.purchase_confirm(sets=body.get("sets", 1), use_stock=body.get("use_stock", True))})
                return
            if path == "/api/inventory/ledger/update":
                self._json({"ok": True, **inv.ledger_update(body.get("key"), body.get("stock"), body.get("moq"), body.get("step"))})
                return
            if path == "/api/inventory/ledger/delete":
                self._json({"ok": True, **inv.ledger_delete(body.get("key"))})
                return
            if path == "/api/inventory/ledger/clear":
                self._json({"ok": True, **inv.ledger_clear()})
                return
            if path == "/api/inventory/export/ledger":
                self._json({"ok": True, **inv.export_ledger()})
                return
            if path == "/api/inventory/lcsc/start":
                self._json({"ok": True, **inv.lcsc_start()})
                return
            if path == "/api/board/reset_focus":
                res = self.ctx.execute_tool("clear_focus", {})
                self._json(res)
                return
            self._error("接口不存在", 404, code="NOT_FOUND")
        except JlcError as ex:
            self._json({"ok": False, "error": {"message": ex.message, "code": ex.code, "detail": ex.detail}}, 200)
        except ValueError as ex:
            self._error(str(ex), 400, code="BAD_REQUEST")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as ex:
            traceback.print_exc()
            self._error(f"服务器内部错误：{ex}", 500, code="INTERNAL")

    # ---------- 离线语音转文字 ----------
    def _handle_transcribe(self) -> None:
        max_bytes = 16 * 1024 * 1024
        try:
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype == "application/json":
                body = self._read_json(max_bytes=max_bytes)
                b64 = str(body.get("audio_base64") or body.get("data_base64") or "").strip()
                if b64.startswith("data:") and "," in b64:
                    b64 = b64.split(",", 1)[1]
                if not b64:
                    raise SpeechError("没有收到音频数据（audio_base64 为空）", code="INVALID_AUDIO", status=400)
                try:
                    audio = base64.b64decode(b64, validate=True)
                except Exception as ex:
                    raise SpeechError("audio_base64 不是有效的 Base64 音频", code="INVALID_AUDIO", status=400,
                                      detail=str(ex)) from ex
            else:
                audio = self._read_raw(max_bytes=max_bytes)
            if not audio:
                raise SpeechError("没有收到音频数据", code="INVALID_AUDIO", status=400)
            result = transcribe_wav(audio)
            self._json({"ok": True, **result})
        except SpeechError as ex:
            self._error(ex.message, ex.status, code=ex.code, detail=ex.detail, hint=ex.hint)
        except ValueError as ex:
            status = 413 if "过大" in str(ex) else 400
            self._error(str(ex), status, code="PAYLOAD_TOO_LARGE" if status == 413 else "BAD_REQUEST")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as ex:
            traceback.print_exc()
            self._error(f"语音识别失败：{ex}", 500, code="VOICE_FAILED")

    # ---------- SSE 对话 ----------
    def _handle_chat(self) -> None:
        try:
            body = self._read_json()
        except ValueError as ex:
            self._json({"ok": False, "error": {"message": str(ex)}}, 400)
            return
        messages = body.get("messages") if isinstance(body.get("messages"), list) else []
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def sse(ev: dict[str, Any]) -> None:
            if ev.get("type") == "done":
                ev = dict(ev)
                ev["state"] = self.ctx.state_dict()
                ev["offline"] = not ai_is_configured(self.ctx.settings)
            data = "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"
            self.wfile.write(data.encode("utf-8"))
            self.wfile.flush()

        try:
            # 发送前同步刷新一次嘉立创选中对象，保证用户刚在 EDA 里点选后立即提问也能命中；
            # CLI 正忙时跳过并沿用最近一次轮询缓存，不阻塞聊天。
            try:
                self.ctx.refresh_live_selection(blocking=True, busy_timeout=0.12, max_wait=1.2)
            except Exception:
                pass
            ctx_state = self.ctx.state_dict()
            sse({"type": "meta", "offline": not ai_is_configured(self.ctx.settings), "state": ctx_state})
            run_agent_chat(
                self.ctx.settings, messages, self.ctx.snapshot, self.ctx.execute_tool, sse,
                live_selection=copy.deepcopy(ctx_state.get("live_selection")),
                project_docs=self.ctx.project_docs_for_ai(),
            )
        except AiError as ex:
            try:
                sse({"type": "error", "message": ex.message, "code": ex.code, "detail": ex.detail, "hint": ex.hint})
            except Exception:
                pass
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as ex:
            traceback.print_exc()
            try:
                sse({"type": "error", "message": f"对话处理失败：{ex}", "code": "INTERNAL"})
            except Exception:
                pass
        finally:
            try:
                self.wfile.flush()
            except Exception:
                pass

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Allow", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------
class CopilotServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _make_handler(ctx: AppContext):
    class BoundHandler(Handler):
        pass
    BoundHandler.ctx = ctx
    return BoundHandler


def _pick_port(host: str, start: int, tries: int = 20) -> int:
    import socket
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    raise RuntimeError(f"无法在 {start}-{start + tries - 1} 找到可用端口")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PCB Copilot 本地工作台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PCB_COPILOT_PORT", "8765")))
    parser.add_argument("--no-auto-port", action="store_true")
    args = parser.parse_args(argv)
    host = args.host
    if args.no_auto_port:
        port = args.port
    else:
        port = _pick_port(host, args.port)
    ctx = AppContext()
    ctx.port = port
    httpd = CopilotServer((host, port), _make_handler(ctx))
    try:
        RUNTIME_FILE.write_text(json.dumps({
            "port": port, "host": host, "pid": os.getpid(), "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    print(f"[PCB Copilot] {APP_FULL_NAME} v{APP_VERSION}", flush=True)
    print(f"[PCB Copilot] 打开 http://{host}:{port}", flush=True)
    print(f"[PCB Copilot] 数据目录：{DATA_DIR}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            ctx.mcp.stop()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())