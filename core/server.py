# -*- coding: utf-8 -*-
"""PCB Copilot 本地 HTTP 服务：REST API + SSE + 静态工作台。仅依赖 Python 标准库。"""
from __future__ import annotations

import argparse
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
    EASYEDA_SKILL_PROMPT,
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
from .config import (
    APP_FULL_NAME,
    APP_NAME,
    APP_VERSION,
    BACKUP_DIR,
    BASE_DIR,
    BOARD_CACHE_FILE,
    CAPTURE_DIR,
    CHANGES_FILE,
    DATA_DIR,
    EXPORT_DIR,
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
from .jlc import JlcBridge, JlcError
from .mcp import JlcMcpClient, McpError
from .inventory import InventoryError, InventoryService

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
            "revision": 0,
            "stale": False,
        }
        self.port = 8765
        self.changes: dict[str, dict[str, Any]] = {}
        self.change_seq = 0
        self._load_changes()
        self.inventory = InventoryService()
        self._load_initial_board()
        self._auto_attach()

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
        if BOARD_CACHE_FILE.exists():
            try:
                cached = json.loads(BOARD_CACHE_FILE.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("components") is not None:
                    loaded = finalize_snapshot(cached)
                    loaded["source"] = "jlc"
                    loaded["is_demo"] = False
            except Exception:
                loaded = None
        if loaded is None:
            loaded = finalize_snapshot(build_demo_board())
            self.state["stale"] = False
        else:
            self.state["stale"] = True
        self.snapshot = loaded
        self.state.update({"selected_component": None, "highlighted_net": None, "focus": None})

    def _auto_attach(self) -> None:
        """如果上次缓存的工程正好对应一个仍在运行的嘉立创 EDA 会话，自动重新挂接。"""
        if not self.snapshot or self.snapshot.get("source") != "jlc":
            return
        proj_path = str(self.snapshot.get("project_path") or "")
        if not proj_path:
            return
        try:
            sessions = self.bridge.session_list()
        except Exception:
            return
        target = None
        for s in sessions:
            if s.get("status") == "alive" and s.get("path") and os.path.normcase(os.path.abspath(s["path"])) == os.path.normcase(os.path.abspath(proj_path)):
                target = s
                break
        if target:
            self.attached_session = target
            self.state["stale"] = False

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
            if attached:
                # 确认仍存活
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
            if "auto_capture" in jlc_in:
                jlc["auto_capture"] = bool(jlc_in["auto_capture"])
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
                    text = str(ea_in.get("constraint") or "").strip()
                    if text == EASYEDA_SKILL_PROMPT.strip():
                        text = ""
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

    # ---------- 状态 ----------
    def state_dict(self) -> dict[str, Any]:
        with self.lock:
            attached = self.attached_session
            return {
                "selected_component": self.state.get("selected_component"),
                "highlighted_net": self.state.get("highlighted_net"),
                "focus": self.state.get("focus"),
                "preview_change_id": self.state.get("preview_change_id"),
                "revision": self.state.get("revision", 0),
                "stale": bool(self.state.get("stale")),
                "source": self.snapshot.get("source"),
                "is_demo": bool(self.snapshot.get("source") == "demo"),
                "connected": bool(attached),
                "attached_session": attached,
                "ai_configured": ai_is_configured(self.settings),
                "allow_view_actions": bool((self.settings.get("ui") or {}).get("allow_view_actions", True)),
                "capture_url": self.snapshot.get("capture_url"),
                "synced_at": self.snapshot.get("synced_at"),
            }

    def board_payload(self) -> dict[str, Any]:
        with self.lock:
            return {"snapshot": self.snapshot, "state": self.state_dict()}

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
            self._bump(selected_component=None, highlighted_net=None, focus=None, preview_change_id=None, stale=False)
            # 主动切回演示板时清掉真实板图缓存，下次启动仍默认展示演示板
            try:
                BOARD_CACHE_FILE.unlink(missing_ok=True)
            except Exception:
                pass
            return self.board_payload()

    def attach_session(self, session_id: str) -> dict[str, Any]:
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
        return self.jlc_status()

    def disconnect_session(self) -> dict[str, Any]:
        with self.lock:
            self.attached_session = None
            self.state["preview_change_id"] = None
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

    def sync_board(self, auto_capture_override: bool | None = None) -> dict[str, Any]:
        with self.lock:
            attached = self.attached_session
        if not attached:
            raise JlcError("尚未连接嘉立创 EDA 会话，请先在连接中心连接一个会话。", "NO_SESSION")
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
        snap = self.bridge.sync_board(sid, current)
        auto_cap = (self.settings.get("jlc") or {}).get("auto_capture", True) if auto_capture_override is None else auto_capture_override
        cap_note = ""
        if auto_cap:
            try:
                cap = self.bridge.capture(sid, zoom_outline=True)
                snap["capture_url"] = cap["url"]
            except Exception as ex:
                cap_note = f"（嘉立创画面截取失败：{ex}）"
                snap.setdefault("notes", []).append(cap_note.strip("（）"))
        with self.lock:
            self.attached_session = current
            self.snapshot = snap
            self._bump(selected_component=None, highlighted_net=None, focus=None, preview_change_id=None, stale=False)
            self._save_cache()
            payload = self.board_payload()
        if cap_note:
            payload["warning"] = cap_note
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
                self.changes[str(it["id"])] = it
                m = re.search(r"(\d+)$", str(it["id"]))
                if m:
                    seq = max(seq, int(m.group(1)))
            self.change_seq = seq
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

    def _write_block_reason(self) -> str | None:
        """当前是否允许写入/提议写入；返回 None 表示允许，否则返回给用户看的原因。"""
        with self.lock:
            snap = self.snapshot or {}
            if snap.get("source") != "jlc":
                return "当前是内置演示板，不能修改；请先在「连接」页打开并同步一个真实的嘉立创 EDA 工程。"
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

    def _backup_project(self, c: dict[str, Any], suffix: str = "") -> dict[str, Any]:
        """修改前把工程文件（.eprj3 + pcb/sch/panel 目录）复制到 data/backups/ 下。失败则中止执行。"""
        proj = str((c.get("board") or {}).get("project_path") or "")
        if not proj:
            raise JlcError("变更记录缺少工程路径，无法备份，已取消执行。", "NO_PROJECT")
        p = Path(proj)
        if not p.exists():
            raise JlcError(f"找不到工程文件：{p}，无法备份，已取消执行。", "NO_PROJECT")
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
            fp_before = _project_pcb_fingerprint(project_path)
            res = self._exec_via_mcp(c, c["before"], c["after"], session_id)
            disk_ok = self._wait_disk_change(project_path, fp_before)
            sync_err = ""
            try:
                self.sync_board()
            except Exception as ex:
                sync_err = getattr(ex, "message", str(ex))
            with self.lock:
                now_iso = _now_iso()
                c["status"] = "executed"
                c["executed_at"] = now_iso
                c["updated_at"] = now_iso
                c["updated_ts"] = time.time()
                c["result"] = {"saved": True, "disk_verified": bool(disk_ok), "after_actual": res.get("actual") or {}, "sync_error": sync_err}
                if not sync_err:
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
            if not disk_ok:
                out["warning"] = "修改已写入编辑器并调用保存，但未检测到工程磁盘文件变化，请确认工程是否已真正保存。"
            if sync_err:
                out["warning"] = f"修改已执行，但自动刷新板图失败：{sync_err}。请稍后手动点一次「同步嘉立创板图」。"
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
            fp_before = _project_pcb_fingerprint(project_path)
            res = self._exec_via_mcp(c, c["after"], c["before"], session_id)
            disk_ok = self._wait_disk_change(project_path, fp_before)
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
                c["result_undo"] = {"saved": True, "disk_verified": bool(disk_ok), "after_actual": res.get("actual") or {}, "sync_error": sync_err}
                if not sync_err:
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
            if not disk_ok:
                out["warning"] = "撤销已写入编辑器并调用保存，但未检测到工程磁盘文件变化，请确认工程是否已真正保存。"
            if sync_err:
                out["warning"] = f"撤销已执行，但自动刷新板图失败：{sync_err}。请稍后手动点一次「同步嘉立创板图」。"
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
                self._bump(selected_component=None, highlighted_net=None, focus=None, preview_change_id=None)
            cleared, jerr = self._jlc_control("clear_highlight") if self._jlc_view_enabled() else (False, "")
            summary = "已清除选中与网络高亮" + ("（嘉立创 EDA 已同步）" if cleared else "")
            return {"ok": True, "summary": summary, "info": {"jlc_cleared": cleared}, "state": self.state_dict()}

        if name == "run_drc":
            with self.lock:
                is_demo = self.snapshot.get("source") == "demo"
                attached = self.attached_session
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
                        return {"ok": False, "error": f"出于安全考虑，AI 只能通过 jlc_mcp 直接调用只读命令（允许：{', '.join(sorted(MCP_READONLY_PATHS))}）。修改板图请使用 propose_component_change 生成待确认变更。", "state": self.state_dict()}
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
        raise JlcError(f"不支持的操作：{action}", "BAD_REQUEST")

    def capture(self) -> dict[str, Any]:
        with self.lock:
            attached = self.attached_session
            is_demo = self.snapshot.get("source") == "demo"
        if is_demo or not attached:
            raise JlcError("演示板 / 缓存板图没有嘉立创 EDA 实时画面。请先连接嘉立创 EDA 并同步真实板图。", "NOT_CONNECTED")
        cap = self.bridge.capture(attached["session_id"], zoom_outline=True)
        with self.lock:
            self.snapshot["capture_url"] = cap["url"]
            self._bump(focus=None)
            self._save_cache()
            payload = self.board_payload()
        return {"ok": True, "summary": "已截取嘉立创 EDA 当前板图画面", "capture_url": cap["url"], "board": payload, "state": payload["state"]}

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
            if path == "/api/settings":
                self._json({"ok": True, "settings": self.ctx.public_settings()})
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
            if path == "/api/jlc/status":
                self._json({"ok": True, **self.ctx.jlc_status(include_projects=True)})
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
            if path.startswith("/api/captures/"):
                name = path[len("/api/captures/"):]
                if "/" in name or "\\" in name or ".." in name:
                    self._error("非法文件名", 400)
                    return
                self._serve_file(CAPTURE_DIR / name, cache=False)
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
            if path == "/api/ai/chat":
                self._handle_chat()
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
                text = str(body.get("text") or "").strip()
                if not text:
                    self._json({
                        "ok": False,
                        "error": {"message": "画板约束内容不能为空；如需恢复内置默认，请点「恢复默认」后再保存。", "code": "EMPTY_CONSTRAINT"},
                        "constraint": easyeda_skill_constraint(self.ctx.settings),
                    })
                    return
                if len(text) > 60000:
                    self._json({
                        "ok": False,
                        "error": {"message": "画板约束内容过长（上限 60000 字符），请精简后再保存。", "code": "TOO_LONG"},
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
            if path == "/api/jlc/open":
                res = self.ctx.open_jlc(body.get("path"), bool(body.get("headless")))
                self._json({"ok": True, **res})
                return
            if path == "/api/jlc/attach":
                status = self.ctx.attach_session(str(body.get("session_id") or ""))
                self._json({"ok": True, "jlc": status})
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
            if path == "/api/jlc/capture":
                try:
                    res = self.ctx.capture()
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
            ctx_state = self.ctx.state_dict()
            sse({"type": "meta", "offline": not ai_is_configured(self.ctx.settings), "state": ctx_state})
            run_agent_chat(self.ctx.settings, messages, self.ctx.snapshot, self.ctx.execute_tool, sse)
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