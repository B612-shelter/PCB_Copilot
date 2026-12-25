# -*- coding: utf-8 -*-
"""内置 EasyEDA API Skill（嘉立创官方 API 参考文档）的本地加载与只读检索。

本技能的唯一用途是约束 AI 的画板与审查行为：
- 启用后，AI 副驾可按需检索 / 精读 287 篇官方 API 文档，并遵守画板与审查约束；
- 不负责连接嘉立创EDA、不启动 Bridge、不安装扩展；嘉立创连接由 CLI / MCP 承担。
"""
from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

from .config import EASYEDA_SKILL_DIR

MAX_READ_CHARS = 14000


class EasyEdaSkillError(Exception):
    def __init__(self, message: str, code: str = "EASYEDA_SKILL_ERROR"):
        super().__init__(message)
        self.message = message
        self.code = code


class EasyEdaSkillService:
    def __init__(self, skill_dir: Path | None = None) -> None:
        self.skill_dir = Path(skill_dir or EASYEDA_SKILL_DIR)
        self._lock = threading.RLock()
        self._enabled = True
        self._index: list[dict[str, Any]] | None = None

    # ------------------------------------------------------------------
    # 基础信息 / 启用开关
    # ------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        with self._lock:
            return bool(self._enabled)

    @property
    def active(self) -> bool:
        """实际生效：已启用且技能文档存在。"""
        with self._lock:
            return bool(self._enabled and self._installed())

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)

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
        stats["total"] = sum(
            1 for p in self.skill_dir.rglob("*.md")
            if p.is_file() and "node_modules" not in p.parts
        )
        return stats

    def status(self) -> dict[str, Any]:
        with self._lock:
            installed = self._installed()
            meta = self._parse_meta() if installed else {
                "name": "easyeda-api", "version": "—", "author": "JLCEDA", "license": "MIT",
            }
            docs = self._docs_stats() if installed else {
                "classes": 0, "enums": 0, "interfaces": 0, "types": 0, "guides": 0, "total": 0,
            }
            return {
                "installed": installed,
                "enabled": bool(self._enabled),
                "active": bool(installed and self._enabled),
                "name": meta.get("name") or "easyeda-api",
                "version": meta.get("version") or "—",
                "author": meta.get("author") or "JLCEDA",
                "license": meta.get("license") or "MIT",
                "path": str(self.skill_dir),
                "skill_md": str(self.skill_dir / "SKILL.md"),
                "docs": docs,
                # 只用于约束画板与审查，不参与嘉立创连接
                "purpose": "约束 AI 画板与审查（只读文档）；不参与嘉立创EDA 连接",
            }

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
            raise EasyEdaSkillError("请提供检索关键词（例如 PCB_PrimitiveComponent modify、DRC、封装、坐标单位）。", "EMPTY_QUERY")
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
    # AI 工具入口（只读，仅用于约束画板与审查）
    # ------------------------------------------------------------------
    def ai_tool(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = args or {}
        action = str(args.get("action") or "").strip().lower()
        if not self._enabled:
            return {
                "ok": False,
                "error": "EasyEDA 画板约束技能当前未启用；请在板图工作区左侧栏打开「是否启用这个技能」后再调用。",
                "code": "SKILL_DISABLED",
            }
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
                st = self.status()
                return {
                    "ok": True,
                    "summary": f"EasyEDA 画板约束技能已启用（v{st['version']}，{st['docs']['total']} 篇文档，仅用于约束 AI 画板与审查）",
                    "tool": "easyeda_skill",
                    "skill": st,
                }
            return {"ok": False, "error": "easyeda_skill 的 action 只支持 search / read / status。", "code": "BAD_ACTION"}
        except EasyEdaSkillError as ex:
            return {"ok": False, "error": ex.message, "code": ex.code}
        except Exception as ex:
            return {"ok": False, "error": f"EasyEDA API Skill 调用失败：{ex}", "code": "EASYEDA_SKILL_ERROR"}