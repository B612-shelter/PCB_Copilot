# -*- coding: utf-8 -*-
"""内置 EasyEDA API Skill（嘉立创官方 API 参考 + WebSocket Bridge）的本地加载、检索与托管。

只依赖 Python 标准库：
- 读取 skills/easyeda-api 的元数据与文档规模；
- 为 AI 副驾提供只读的文档检索 / 精读工具；
- 托管（启动 / 停止）skills/easyeda-api/scripts/bridge-server.mjs，
  并探测 49620-49629 端口上的 Bridge 与嘉立创 EDA 扩展连接状态。
"""
from __future__ import annotations

import concurrent.futures
import http.client
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .config import DATA_DIR, EASYEDA_SKILL_DIR

BRIDGE_PORTS = list(range(49620, 49630))
BRIDGE_SERVICE = "easyeda-bridge"
BRIDGE_LOG_FILE = DATA_DIR / "easyeda_bridge.log"
MAX_READ_CHARS = 14000


class EasyEdaSkillError(Exception):
    def __init__(self, message: str, code: str = "EASYEDA_SKILL_ERROR"):
        super().__init__(message)
        self.message = message
        self.code = code


def _http_get_json(port: int, path: str, timeout: float = 0.35) -> dict[str, Any] | None:
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request("GET", path)
        resp = conn.getresponse()
        raw = resp.read(512 * 1024)
        if resp.status != 200:
            return None
        data = json.loads(raw.decode("utf-8", "replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass


class EasyEdaSkillService:
    def __init__(self, skill_dir: Path | None = None) -> None:
        self.skill_dir = Path(skill_dir or EASYEDA_SKILL_DIR)
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._log_fp: Any = None
        self._started_at: float | None = None
        self._last_error: str = ""
        self._bridge_port: int | None = None
        self._probe_cache: dict[str, Any] | None = None
        self._probe_ts: float = 0.0
        self._node_cache: dict[str, Any] | None = None
        self._index: list[dict[str, Any]] | None = None

    # ------------------------------------------------------------------
    # 基础信息
    # ------------------------------------------------------------------
    def _installed(self) -> bool:
        return (self.skill_dir / "SKILL.md").is_file()

    def _parse_meta(self) -> dict[str, str]:
        meta = {"name": "easyeda-api", "version": "—", "author": "JLCEDA", "license": "MIT"}
        try:
            head = (self.skill_dir / "SKILL.md").read_text(encoding="utf-8", errors="replace")[:5000]
        except Exception:
            return meta
        for key, pattern in (
            ("name", r"(?m)^name:\s*([^\n#]+?)\s*$"),
            ("version", r'(?m)^\s+version:\s*"?([0-9A-Za-z._-]+)"?\s*$'),
            ("author", r"(?m)^\s+author:\s*([^\n#]+?)\s*$"),
            ("license", r"(?m)^license:\s*([^\n#]+?)\s*$"),
        ):
            m = re.search(pattern, head)
            if m:
                meta[key] = m.group(1).strip().strip('"').strip("'")
        return meta

    def _docs_stats(self) -> dict[str, int]:
        stats = {"classes": 0, "enums": 0, "interfaces": 0, "types": 0, "guides": 0, "total": 0}
        if not self.skill_dir.exists():
            return stats
        ref = self.skill_dir / "references"
        for key in ("classes", "enums", "interfaces", "types"):
            d = ref / key
            if d.is_dir():
                stats[key] = sum(1 for p in d.glob("*.md") if p.is_file())
        guides = 0
        for d in (self.skill_dir / "guide", self.skill_dir / "user-guide"):
            if d.is_dir():
                guides += sum(1 for p in d.rglob("*.md") if p.is_file())
        stats["guides"] = guides
        stats["total"] = sum(1 for p in self.skill_dir.rglob("*.md") if p.is_file() and "node_modules" not in p.parts)
        return stats

    def _node_info(self) -> dict[str, Any]:
        if self._node_cache is not None:
            return dict(self._node_cache)
        candidates: list[str] = []
        env_node = os.environ.get("PCB_COPILOT_NODE", "").strip()
        if env_node:
            candidates.append(env_node)
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        home = Path.home()
        candidates += [
            str(Path(pf) / "nodejs" / "node.exe"),
            str(Path(pf86) / "nodejs" / "node.exe"),
            str(home / "AppData" / "Roaming" / "npm" / "node.exe"),
            str(home / "AppData" / "Local" / "Programs" / "nodejs" / "node.exe"),
            r"E:\Node\node.exe",
            r"D:\Node\node.exe",
        ]
        which = shutil.which("node")
        if which:
            candidates.append(which)
        node_path = ""
        for c in candidates:
            try:
                if c and Path(c).is_file():
                    node_path = str(Path(c).resolve())
                    break
            except Exception:
                continue
        version = ""
        if node_path:
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                out = subprocess.run([node_path, "--version"], capture_output=True, text=True, timeout=4, creationflags=flags)
                if out.returncode == 0:
                    version = (out.stdout or out.stderr or "").strip()
            except Exception:
                version = ""
        info = {"available": bool(node_path), "path": node_path, "version": version or ("已检测到" if node_path else "")}
        self._node_cache = info
        return dict(info)

    def _deps_ready(self) -> bool:
        return (self.skill_dir / "node_modules" / "ws" / "package.json").is_file()

    # ------------------------------------------------------------------
    # Bridge 探测 / 托管
    # ------------------------------------------------------------------
    def _probe_port(self, port: int) -> dict[str, Any] | None:
        health = _http_get_json(port, "/health", timeout=0.3)
        if not health or health.get("service") != BRIDGE_SERVICE:
            return None
        windows = _http_get_json(port, "/eda-windows", timeout=0.35) or {}
        return {
            "port": port,
            "health": health,
            "windows": windows.get("windows") if isinstance(windows.get("windows"), list) else [],
            "active_window": windows.get("activeWindowId") or health.get("activeWindowId"),
            "window_count": int(windows.get("count") or health.get("edaWindowCount") or 0),
            "eda_connected": bool(health.get("edaConnected")),
        }

    def _probe_bridge(self, force: bool = False) -> dict[str, Any] | None:
        now = time.time()
        if not force and self._probe_cache is not None and now - self._probe_ts < 1.0:
            return dict(self._probe_cache) if self._probe_cache else None
        if not force and self._probe_cache is None and now - self._probe_ts < 1.0:
            return None
        ports = list(BRIDGE_PORTS)
        if self._bridge_port in ports:
            ports.remove(self._bridge_port)
            ports.insert(0, self._bridge_port)
        found: dict[str, Any] | None = None
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(ports)) as pool:
                futures = {pool.submit(self._probe_port, p): p for p in ports}
                for fut in concurrent.futures.as_completed(futures):
                    try:
                        res = fut.result()
                    except Exception:
                        res = None
                    if res and found is None:
                        found = res
                        for f in futures:
                            f.cancel()
                        break
        except Exception:
            found = None
        if found:
            self._bridge_port = int(found["port"])
            self._probe_cache = found
        else:
            self._probe_cache = None
            # 若之前记录过端口，进程没了就清掉，下次重新全量扫描
            self._bridge_port = self._bridge_port if self._bridge_port else None
        self._probe_ts = time.time()
        return dict(found) if found else None

    def _tail_log(self, max_chars: int = 800) -> str:
        try:
            if BRIDGE_LOG_FILE.is_file():
                data = BRIDGE_LOG_FILE.read_text(encoding="utf-8", errors="replace")
                return data[-max_chars:].strip()
        except Exception:
            pass
        return ""

    def _cleanup_dead_proc(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is not None:
            rc = proc.returncode
            self._proc = None
            try:
                if self._log_fp is not None:
                    self._log_fp.close()
            except Exception:
                pass
            self._log_fp = None
            self._started_at = None
            self._bridge_port = None
            self._probe_cache = None
            self._probe_ts = 0.0
            tail = self._tail_log(400)
            if not self._last_error:
                self._last_error = f"Bridge 进程已退出（退出码 {rc}）" + (f"：{tail}" if tail else "")

    def status(self, force_probe: bool = False) -> dict[str, Any]:
        with self._lock:
            self._cleanup_dead_proc()
            installed = self._installed()
            meta = self._parse_meta() if installed else {"name": "easyeda-api", "version": "—", "author": "JLCEDA", "license": "MIT"}
            docs = self._docs_stats() if installed else {"classes": 0, "enums": 0, "interfaces": 0, "types": 0, "guides": 0, "total": 0}
            node = self._node_info()
            deps_ready = self._deps_ready()
            info = self._probe_bridge(force=force_probe)
            managed = bool(self._proc is not None and self._proc.poll() is None)
            pid = self._proc.pid if managed else None
            bridge = {
                "running": bool(info),
                "managed": managed,
                "pid": pid,
                "port": info["port"] if info else None,
                "eda_connected": bool(info["eda_connected"]) if info else False,
                "windows": info["windows"] if info else [],
                "active_window": info["active_window"] if info else None,
                "window_count": info["window_count"] if info else 0,
                "external": bool(info and not managed),
            }
            return {
                "installed": installed,
                "name": meta.get("name") or "easyeda-api",
                "version": meta.get("version") or "—",
                "author": meta.get("author") or "JLCEDA",
                "license": meta.get("license") or "MIT",
                "path": str(self.skill_dir),
                "skill_md": str(self.skill_dir / "SKILL.md"),
                "docs": docs,
                "node": node,
                "deps_ready": deps_ready,
                "bridge": bridge,
                "log_path": str(BRIDGE_LOG_FILE),
                "last_error": self._last_error,
                "started_at": self._started_at,
            }

    def start_bridge(self) -> dict[str, Any]:
        with self._lock:
            self._cleanup_dead_proc()
            st = self.status(force_probe=True)
            if not st["installed"]:
                raise EasyEdaSkillError("未找到内置的 EasyEDA API Skill（skills/easyeda-api/SKILL.md）。", "NOT_INSTALLED")
            if st["bridge"]["running"]:
                return st
            node = st["node"]
            if not node.get("available"):
                raise EasyEdaSkillError("未检测到 Node.js（需要 Node.js 18+）。请安装 Node.js，或设置环境变量 PCB_COPILOT_NODE 指向 node.exe。", "NODE_MISSING")
            if not st["deps_ready"]:
                raise EasyEdaSkillError("缺少 Node.js 依赖（node_modules/ws）。请先在 skills/easyeda-api 目录执行 npm install。", "DEPS_MISSING")
            script = self.skill_dir / "scripts" / "bridge-server.mjs"
            if not script.is_file():
                raise EasyEdaSkillError("未找到 skills/easyeda-api/scripts/bridge-server.mjs。", "SCRIPT_MISSING")
            try:
                BRIDGE_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
                log_fp = open(BRIDGE_LOG_FILE, "a", encoding="utf-8", errors="replace")
                log_fp.write(f"\n--- PCB Copilot 启动 Bridge · {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
                log_fp.flush()
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                proc = subprocess.Popen(
                    [node["path"], str(script)],
                    cwd=str(self.skill_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=log_fp,
                    stderr=subprocess.STDOUT,
                    creationflags=flags,
                    close_fds=True,
                )
                self._proc = proc
                self._log_fp = log_fp
                self._started_at = time.time()
                self._last_error = ""
                self._bridge_port = None
                self._probe_cache = None
                self._probe_ts = 0.0
            except Exception as ex:
                self._last_error = f"无法启动 Bridge 进程：{ex}"
                raise EasyEdaSkillError(self._last_error, "SPAWN_FAILED") from ex

            deadline = time.time() + 6.0
            info = None
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                info = self._probe_bridge(force=True)
                if info:
                    break
                time.sleep(0.18)
            if info:
                self._bridge_port = int(info["port"])
                return self.status(force_probe=True)

            rc = proc.poll()
            tail = self._tail_log(500)
            if rc is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self._proc = None
            try:
                if self._log_fp is not None:
                    self._log_fp.close()
            except Exception:
                pass
            self._log_fp = None
            self._started_at = None
            self._last_error = (
                f"Bridge 启动失败（{'退出码 ' + str(rc) if rc is not None else '等待端口超时'}）"
                + (f"：{tail[-400:]}" if tail else "，请查看 data/easyeda_bridge.log")
            )
            raise EasyEdaSkillError(self._last_error, "START_FAILED")

    def stop_bridge(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=2)
                    except Exception:
                        pass
                self._proc = None
                self._started_at = None
                self._last_error = ""
            elif proc is not None:
                self._cleanup_dead_proc()
            else:
                info = self._probe_bridge(force=True)
                if info:
                    raise EasyEdaSkillError(
                        f"端口 {info['port']} 上的 Bridge 由外部进程启动，工作台无法直接停止；请到启动它的终端中停止。",
                        "EXTERNAL_BRIDGE",
                    )
            try:
                if self._log_fp is not None:
                    self._log_fp.close()
            except Exception:
                pass
            self._log_fp = None
            self._bridge_port = None
            self._probe_cache = None
            self._probe_ts = 0.0
            return self.status(force_probe=True)

    # ------------------------------------------------------------------
    # 文档索引 / 检索（给 AI 副驾的只读工具）
    # ------------------------------------------------------------------
    def _ensure_index(self) -> list[dict[str, Any]]:
        if self._index is not None:
            return self._index
        docs: list[dict[str, Any]] = []
        if self.skill_dir.exists():
            for p in sorted(self.skill_dir.rglob("*.md")):
                if "node_modules" in p.parts or not p.is_file():
                    continue
                try:
                    text = p.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                rel = p.relative_to(self.skill_dir).as_posix()
                title = ""
                for line in text.splitlines():
                    s = line.strip()
                    if s.startswith("#"):
                        title = s.lstrip("#").strip()
                        break
                title = title or p.stem
                docs.append({
                    "path": rel,
                    "title": title,
                    "stem": p.stem.lower(),
                    "name": p.name.lower(),
                    "text": text,
                    "low": text.lower(),
                    "lines": text.splitlines(),
                    "is_class": rel.startswith("references/classes/"),
                    "is_quick": p.name == "_quick-reference.md",
                })
        # 排序：SKILL.md 最前，其次是分类文档，再是指南
        def _rank(d: dict[str, Any]) -> tuple[int, str]:
            r = 3
            if d["path"] == "SKILL.md":
                r = 0
            elif d["is_class"]:
                r = 1
            elif d["path"].startswith("references/"):
                r = 2
            return (r, d["path"])
        docs.sort(key=_rank)
        self._index = docs
        return docs

    def _snippet(self, doc: dict[str, Any], tokens: list[str], max_chars: int = 760) -> tuple[int, str]:
        lines = doc["lines"]
        best_i, best_hits = 0, 0
        for i, line in enumerate(lines):
            low = line.lower()
            hits = sum(1 for t in tokens if t in low)
            if hits > best_hits:
                best_hits, best_i = hits, i
                if hits == len(tokens):
                    break
        start = max(0, best_i - 3)
        end = min(len(lines), best_i + 10)
        chunk = []
        for line in lines[start:end]:
            s = line.rstrip()
            if s or chunk:
                chunk.append(s)
        snip = "\n".join(chunk).strip()
        if len(snip) > max_chars:
            snip = snip[:max_chars].rstrip() + "\n…"
        return best_i + 1, snip

    def search(self, query: str, limit: int = 6) -> dict[str, Any]:
        query = str(query or "").strip()
        if not query:
            raise EasyEdaSkillError("请提供检索关键词（例如 PCB_PrimitiveComponent modify、DRC、扩展清单）。", "EMPTY_QUERY")
        if not self._installed():
            raise EasyEdaSkillError("EasyEDA API Skill 尚未安装到工作台。", "NOT_INSTALLED")
        try:
            limit = max(1, min(10, int(limit or 6)))
        except Exception:
            limit = 6
        tokens = [t for t in re.split(r"\s+", query.lower()) if t]
        docs = self._ensure_index()
        scored: list[tuple[float, dict[str, Any]]] = []
        for doc in docs:
            score = 0.0
            matched = 0
            for t in tokens:
                in_name = t in doc["name"]
                in_title = t in doc["title"].lower()
                if in_name:
                    score += 120
                if doc["stem"] == t or doc["stem"].replace("_", "") == t.replace("_", ""):
                    score += 160
                if in_title:
                    score += 35
                cnt = doc["low"].count(t)
                if cnt:
                    matched += 1
                    score += min(cnt, 30) * 2.5
                    if doc["is_class"]:
                        score += 6
            if matched == 0:
                continue
            if len(tokens) > 1:
                if matched == len(tokens):
                    score += 90
                else:
                    score *= 0.35
            if doc["path"] == "SKILL.md":
                score += 12
            scored.append((score, doc))
        scored.sort(key=lambda x: (-x[0], x[1]["path"]))
        results = []
        for score, doc in scored[:limit]:
            line_no, snippet = self._snippet(doc, tokens)
            results.append({
                "path": doc["path"],
                "title": doc["title"],
                "line": line_no,
                "score": round(score, 1),
                "snippet": snippet,
            })
        return {"query": query, "count": len(results), "results": results}

    def read(self, path: str, max_chars: int = MAX_READ_CHARS) -> dict[str, Any]:
        rel = str(path or "").strip().replace("\\", "/")
        if not rel:
            raise EasyEdaSkillError("请提供要读取的文档路径（来自 search 结果，例如 references/classes/PCB_PrimitiveComponent.md）。", "EMPTY_PATH")
        while rel.startswith("./"):
            rel = rel[2:]
        rel = rel.lstrip("/")
        if ".." in Path(rel).parts or rel.startswith("~"):
            raise EasyEdaSkillError("文档路径必须位于内置 EasyEDA API Skill 目录内。", "BAD_PATH")
        base = self.skill_dir.resolve()
        target = (self.skill_dir / rel).resolve()
        try:
            target.relative_to(base)
        except Exception:
            raise EasyEdaSkillError("文档路径必须位于内置 EasyEDA API Skill 目录内。", "BAD_PATH")
        if not target.is_file() or target.suffix.lower() != ".md":
            raise EasyEdaSkillError(f"没有找到技能文档：{rel}（只允许读取 Skill 内的 .md 文档）", "NOT_FOUND")
        text = target.read_text(encoding="utf-8", errors="replace")
        title = ""
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("#"):
                title = s.lstrip("#").strip()
                break
        try:
            max_chars = max(2000, min(24000, int(max_chars)))
        except Exception:
            max_chars = MAX_READ_CHARS
        truncated = len(text) > max_chars
        content = text[:max_chars]
        if truncated:
            content += f"\n\n…（已截断，完整文档 {len(text)} 字符，剩余 {len(text) - max_chars} 字符；可用 search 定位具体章节）"
        return {
            "path": target.relative_to(base).as_posix(),
            "title": title or target.stem,
            "chars": len(text),
            "truncated": truncated,
            "content": content,
        }

    # ------------------------------------------------------------------
    # AI 工具入口
    # ------------------------------------------------------------------
    def ai_tool(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = args or {}
        action = str(args.get("action") or "").strip().lower()
        try:
            if action == "search":
                query = str(args.get("query") or "").strip()
                res = self.search(query, limit=args.get("limit") or 6)
                return {
                    "ok": True,
                    "summary": f"已在 EasyEDA API Skill 中检索“{query}”：命中 {res['count']} 个文档",
                    "tool": "easyeda_skill",
                    **res,
                }
            if action == "read":
                res = self.read(str(args.get("path") or ""))
                return {
                    "ok": True,
                    "summary": f"已读取 EasyEDA 技能文档：{res['path']}（{res['chars']} 字符）",
                    "tool": "easyeda_skill",
                    **res,
                }
            if action == "status":
                st = self.status(force_probe=True)
                bridge = st["bridge"]
                state_desc = (
                    f"Bridge 运行中（端口 {bridge['port']}，" + ("嘉立创 EDA 已连接" if bridge["eda_connected"] else "等待嘉立创 EDA 扩展连接") + "）"
                    if bridge["running"]
                    else "Bridge 未启动"
                )
                return {
                    "ok": True,
                    "summary": f"EasyEDA API Skill 已内置（v{st['version']}），{state_desc}",
                    "tool": "easyeda_skill",
                    "skill": st,
                }
            return {"ok": False, "error": "easyeda_skill 的 action 只支持 search / read / status。", "code": "BAD_ACTION"}
        except EasyEdaSkillError as ex:
            return {"ok": False, "error": ex.message, "code": ex.code}
        except Exception as ex:
            return {"ok": False, "error": f"EasyEDA API Skill 调用失败：{ex}", "code": "EASYEDA_SKILL_ERROR"}