# -*- coding: utf-8 -*-
"""嘉立创 EDA 专业版本地桥接：通过官方 lceda-pro CLI 驱动编辑器。

工作方式：
  lceda-pro open / session list / invoke --session <id> --code-file <js>
在编辑器内执行扩展 API（pcb_Primitive* / pcb_SelectControl / pcb_Drc 等）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import BASE_DIR, SAMPLES_DIR, TMP_DIR
from .board import normalize_jlc_raw

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0

SNAPSHOT_JS_PATH = Path(__file__).resolve().parent / "jlc_snapshot.js"
DOCS_JS_PATH = Path(__file__).resolve().parent / "jlc_docs.js"
SCHEMATIC_JS_PATH = Path(__file__).resolve().parent / "jlc_schematic.js"
LIVE_SCHEMATIC_JS_PATH = Path(__file__).resolve().parent / "jlc_live_schematic.js"
NEW_PROJECT_JS_PATH = Path(__file__).resolve().parent / "jlc_new_project.js"


class JlcError(Exception):
    def __init__(self, message: str, code: str = "JLC_ERROR", detail: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


def _is_complete_json_output(text: str) -> bool:
    """判断 CLI 输出是否已经包含完整 JSON（用于提前结束等待，避免 Electron 壳进程不退出拖到超时）。"""
    s = (text or "").strip()
    if not s or s[0] not in "[{":
        return False
    try:
        json.loads(s)
        return True
    except Exception:
        pass
    # 容错：标准输出里混有其它日志行时，检查最后一行是否为完整 JSON
    for line in reversed(s.splitlines()):
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            try:
                json.loads(line)
                return True
            except Exception:
                return False
    return False


def _decode_json(stdout: str) -> Any:
    text = (stdout or "").strip()
    if not text:
        raise JlcError("嘉立创 EDA CLI 没有返回内容", "EMPTY_OUTPUT")
    try:
        return json.loads(text)
    except Exception:
        pass
    # 容错：从后往前寻找独立 JSON 行
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            try:
                return json.loads(line)
            except Exception:
                continue
    # 容错：截取第一个 { 到最后一个 }
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass
    raise JlcError("无法解析嘉立创 EDA CLI 返回的数据", "BAD_OUTPUT", text[:400])


def _extract_error(payload: Any) -> tuple[str, str]:
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            return str(err.get("code") or "JLC_ERROR"), str(err.get("message") or err)
        if isinstance(err, str):
            return "JLC_ERROR", err
        if payload.get("message"):
            return str(payload.get("code") or "JLC_ERROR"), str(payload.get("message"))
    return "JLC_ERROR", str(payload)


class JlcBridge:
    def __init__(self, exe_path: str = "", project_dirs: list[str] | None = None):
        self.configured_exe = exe_path or ""
        self.project_dirs = list(project_dirs or [])
        self._version_cache: str | None = None
        self._version_lock = threading.Lock()
        self._cli_lock = threading.RLock()
        self._tmp_seq = 0
        self._tmp_lock = threading.Lock()

    # ---------- 基础 ----------
    def resolve_exe(self) -> str | None:
        candidates: list[str] = []
        if self.configured_exe:
            candidates.append(self.configured_exe)
        for env_key in ("LCEDA_PRO_EXE", "JLCEDA_PRO_EXE"):
            if os.environ.get(env_key):
                candidates.append(os.environ[env_key])
        for name in ("lceda-pro", "lceda-pro.exe", "easyeda-pro", "easyeda-pro.exe"):
            w = shutil.which(name)
            if w:
                candidates.append(w)
        candidates += [
            r"E:\lceda-pro\lceda-pro.exe",
            r"D:\lceda-pro\lceda-pro.exe",
            r"C:\Program Files\lceda-pro\lceda-pro.exe",
            r"C:\Program Files (x86)\lceda-pro\lceda-pro.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\lceda-pro\lceda-pro.exe"),
        ]
        for c in candidates:
            if c and Path(c).exists():
                return str(Path(c))
        return None

    @staticmethod
    def _kill_tree(proc: subprocess.Popen) -> None:
        if IS_WIN:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=3.0,
                    creationflags=CREATE_NO_WINDOW,
                )
            except Exception:
                pass
        try:
            proc.kill()
        except Exception:
            pass

    def _run(self, args: list[str], timeout: float = 25.0) -> subprocess.CompletedProcess:
        # 状态轮询与点击「连接嘉立创」可能同时触发 CLI，串行化避免多个 lceda-pro 命令行实例互相争用
        with self._cli_lock:
            return self._run_inner(args, timeout=timeout)

    def _run_inner(self, args: list[str], timeout: float = 25.0) -> subprocess.CompletedProcess:
        exe = self.resolve_exe()
        if not exe:
            raise JlcError("没有找到嘉立创 EDA 专业版（lceda-pro.exe），请在连接中心设置安装路径。", "NOT_INSTALLED")
        cmd = [exe] + args
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=CREATE_NO_WINDOW if IS_WIN else 0,
            )
        except FileNotFoundError as ex:
            raise JlcError("嘉立创 EDA 可执行文件不存在，请检查安装路径。", "NOT_INSTALLED") from ex
        except Exception as ex:
            raise JlcError(f"无法启动嘉立创 EDA CLI：{ex}", "SPAWN_FAILED") from ex

        out_chunks: list[str] = []
        err_chunks: list[str] = []

        def _pump(stream: Any, chunks: list[str]) -> None:
            try:
                while True:
                    chunk = stream.readline()
                    if not chunk:
                        break
                    chunks.append(chunk)
            except Exception:
                pass

        t_out = threading.Thread(target=_pump, args=(proc.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_pump, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()

        # lceda-pro 是 Electron 壳：既可能「命令行进程已退出但后台子进程还占着 stdout/stderr 管道」，
        # 也可能「JSON 已经完整输出，但命令行壳进程迟迟不退出」。因此同时监听进程退出与完整 JSON：
        # 只要读到完整 JSON 就立即结束等待并清理残留子进程，不再把已经成功的调用误判成超时。
        deadline = time.time() + timeout
        json_ready = False
        try:
            while True:
                if proc.poll() is not None:
                    break
                if out_chunks and _is_complete_json_output("".join(out_chunks)):
                    json_ready = True
                    break
                if time.time() >= deadline:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                time.sleep(0.04)
        except subprocess.TimeoutExpired as ex:
            self._kill_tree(proc)
            try:
                proc.wait(timeout=1.5)
            except Exception:
                pass
            raise JlcError(f"嘉立创 EDA CLI 响应超时（{timeout:.0f}s）", "TIMEOUT") from ex
        except Exception as ex:
            self._kill_tree(proc)
            raise JlcError(f"嘉立创 EDA CLI 调用失败：{ex}", "CLI_FAILED") from ex

        if json_ready and proc.poll() is None:
            # JSON 已完整拿到，但壳进程还挂着：结束它自己的进程树即可，不碰用户正在使用的嘉立创主窗口
            self._kill_tree(proc)
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass

        returncode = proc.returncode if proc.returncode is not None else 0
        drain = 0.15 if json_ready else 0.8
        deadline = time.time() + drain
        for t in (t_out, t_err):
            remain = max(0.0, deadline - time.time())
            if remain > 0:
                t.join(remain)
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except Exception:
                pass
        return subprocess.CompletedProcess(cmd, returncode, "".join(out_chunks), "".join(err_chunks))

    def _call(self, args: list[str], timeout: float = 25.0) -> Any:
        proc = self._run(args, timeout=timeout)
        stdout = proc.stdout or ""
        try:
            payload = _decode_json(stdout)
        except JlcError:
            stderr = (proc.stderr or "").strip()
            low = (stdout + "\n" + stderr).lower()
            if "crashpad" in low and proc.returncode == 0:
                raise
            raise JlcError("嘉立创 EDA CLI 调用失败，请确认软件已正常启动。", "CLI_FAILED", (stderr or stdout)[:400])
        if isinstance(payload, dict) and payload.get("ok") is False:
            code, msg = _extract_error(payload)
            raise JlcError(msg, code)
        if isinstance(payload, dict) and "ok" in payload:
            return payload.get("value")
        return payload

    def version(self, session_title: str = "") -> str:
        with self._version_lock:
            if self._version_cache:
                return self._version_cache
            exe = self.resolve_exe()
            if not exe:
                return ""
            for args in (["--version"], ["-v"], ["--help"]):
                try:
                    proc = self._run(args, timeout=8.0)
                    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
                    m = re.search(r"v?(\d+\.\d+\.\d+(?:\.\d+)?)", text)
                    if m:
                        self._version_cache = m.group(1)
                        return self._version_cache
                except Exception:
                    continue
            if session_title:
                m = re.search(r"V(\d+\.\d+\.\d+(?:\.\d+)?)", session_title)
                if m:
                    self._version_cache = m.group(1)
                    return self._version_cache
            return ""

    # ---------- 会话 ----------
    def session_list(self) -> list[dict[str, Any]]:
        val = self._call(["session", "list"], timeout=10.0)
        if not isinstance(val, list):
            return []
        out = []
        for s in val:
            if not isinstance(s, dict):
                continue
            out.append({
                "session_id": str(s.get("sessionId") or s.get("session_id") or ""),
                "status": str(s.get("status") or ""),
                "headless": bool(s.get("headless")),
                "origin": str(s.get("origin") or ""),
                "path": s.get("path") or "",
                "title": s.get("title") or "",
            })
        return out

    def open_project(self, path: str | None = None, *, headless: bool = False) -> dict[str, Any]:
        args = ["open"]
        if headless:
            args += ["--headless", "true"]
        if path:
            if not Path(path).exists():
                raise JlcError(f"工程文件不存在：{path}", "NOT_FOUND")
            args += ["--path", str(Path(path))]
        val = self._call(args, timeout=45.0)
        if not isinstance(val, dict):
            raise JlcError("嘉立创 EDA 没有返回会话信息", "BAD_OUTPUT")
        sid = val.get("sessionId") or val.get("session_id") or ""
        if not sid:
            raise JlcError("嘉立创 EDA 没有返回会话 ID", "BAD_OUTPUT")
        return {"session_id": str(sid), "headless": headless, "path": path or "", "raw": val}

    # ---------- 代码执行 ----------
    def _write_tmp_js(self, code: str) -> Path:
        with self._tmp_lock:
            self._tmp_seq += 1
            p = TMP_DIR / f"invoke_{os.getpid()}_{self._tmp_seq}.js"
        p.write_text(code, encoding="utf-8")
        return p

    def invoke(self, session_id: str, code: str, *, timeout_ms: int = 45000, timeout: float | None = None) -> Any:
        if not session_id:
            raise JlcError("尚未连接嘉立创 EDA 会话", "NO_SESSION")
        tmp = self._write_tmp_js(code)
        try:
            proc_timeout = timeout if timeout is not None else max(20.0, timeout_ms / 1000.0 + 15.0)
            args = ["invoke", "--session", session_id, "--code-file", str(tmp), "--timeout", str(int(timeout_ms))]
            val = self._call(args, timeout=proc_timeout)
            return val
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass

    # ---------- 具体能力 ----------
    def sync_board(self, session_id: str, session: dict[str, Any] | None = None, pcb_uuid: str | None = None) -> dict[str, Any]:
        code = SNAPSHOT_JS_PATH.read_text(encoding="utf-8")
        if pcb_uuid:
            code = code.replace(
                'const PREFERRED_PCB_UUID = "";',
                "const PREFERRED_PCB_UUID = " + json.dumps(str(pcb_uuid)) + ";",
                1,
            )
        raw = self.invoke(session_id, code, timeout_ms=120000, timeout=150.0)
        if not isinstance(raw, dict):
            raise JlcError("板图快照数据格式异常", "BAD_SNAPSHOT")
        title = (session or {}).get("title") or ""
        ver = self.version(title)
        snap = normalize_jlc_raw(
            raw,
            session_id=session_id,
            session_title=title,
            editor_version=ver,
            project_path=(session or {}).get("path") or "",
        )
        return snap

    def list_docs(self, session_id: str) -> dict[str, Any]:
        """读取当前工程的全部 PCB 与原理图/图页清单（只读）。"""
        code = DOCS_JS_PATH.read_text(encoding="utf-8")
        raw = self.invoke(session_id, code, timeout_ms=30000, timeout=45.0)
        if not isinstance(raw, dict):
            raise JlcError("工程文档清单格式异常", "BAD_DOCS")
        return raw

    def capture_schematic(self, session_id: str, page_uuid: str) -> dict[str, Any]:
        """打开指定原理图图页并读取图元（只读）；兼容 BETA 接口，失败时返回空数据。"""
        if not page_uuid:
            raise JlcError("缺少原理图图页 UUID", "BAD_REQUEST")
        code = SCHEMATIC_JS_PATH.read_text(encoding="utf-8").replace(
            "__PAGE_UUID__", json.dumps(str(page_uuid))
        )
        raw = self.invoke(session_id, code, timeout_ms=60000, timeout=90.0)
        if not isinstance(raw, dict):
            raise JlcError("原理图数据格式异常", "BAD_SCHEMATIC")
        return raw

    def capture_live_schematic(self, session_id: str, page_uuid: str) -> dict[str, Any]:
        """读取当前原理图图页的 DOCHEAD 源码与工程导出 .epro2（只读，用于精确符号渲染）。"""
        if not page_uuid:
            raise JlcError("缺少原理图图页 UUID", "BAD_REQUEST")
        code = LIVE_SCHEMATIC_JS_PATH.read_text(encoding="utf-8").replace(
            "__PAGE_UUID__", json.dumps(str(page_uuid))
        )
        raw = self.invoke(session_id, code, timeout_ms=90000, timeout=120.0)
        if not isinstance(raw, dict):
            raise JlcError("实时原理图源数据格式异常", "BAD_SCHEMATIC")
        return raw

    def create_project(self, session_id: str, name: str, description: str = "") -> dict[str, Any]:
        """在指定嘉立创会话中新建并打开同名工程，等待默认 Board1 生成并导出空白工程备份。"""
        code = NEW_PROJECT_JS_PATH.read_text(encoding="utf-8")
        code = code.replace("__PROJECT_NAME__", json.dumps(str(name), ensure_ascii=False), 1)
        code = code.replace("__PROJECT_DESC__", json.dumps(str(description or ""), ensure_ascii=False), 1)
        raw = self.invoke(session_id, code, timeout_ms=120000, timeout=180.0)
        if not isinstance(raw, dict):
            raise JlcError("嘉立创新建工程返回数据格式异常", "BAD_NEW_PROJECT")
        return raw

    def select_component(self, session_id: str, designator: str) -> dict[str, Any]:
        code = f"""
const target = {json.dumps(designator, ensure_ascii=False)};
const comps = await eda.pcb_PrimitiveComponent.getAll();
const c = comps.find((x) => x.designator === target);
if (!c) throw new Error('未找到位号为 ' + target + ' 的器件');
try {{ await eda.pcb_SelectControl.clearSelected(); }} catch (e) {{}}
const ok = await eda.pcb_SelectControl.doSelectPrimitives([c.primitiveId]);
try {{ await eda.dmt_EditorControl.zoomToSelectedPrimitives(); }} catch (e) {{}}
return {{selected: ok !== false, primitiveId: c.primitiveId, designator: c.designator}};
"""
        return self.invoke(session_id, code, timeout_ms=30000)

    def highlight_net(self, session_id: str, net: str) -> dict[str, Any]:
        code = f"""
const net = {json.dumps(net, ensure_ascii=False)};
try {{ await eda.pcb_Net.unhighlightAllNets(); }} catch (e) {{}}
const ok = await eda.pcb_Net.highlightNet(net);
return {{highlighted: ok !== false, net}};
"""
        return self.invoke(session_id, code, timeout_ms=30000)

    def clear_highlight(self, session_id: str) -> dict[str, Any]:
        code = """
try { await eda.pcb_SelectControl.clearSelected(); } catch (e) {}
try { await eda.pcb_Net.unhighlightAllNets(); } catch (e) {}
return true;
"""
        return self.invoke(session_id, code, timeout_ms=20000)

    def zoom_board(self, session_id: str) -> dict[str, Any]:
        code = "try { await eda.pcb_Document.zoomToBoardOutline(); return true; } catch (e) { return false; }"
        return self.invoke(session_id, code, timeout_ms=20000)

    def run_drc(self, session_id: str) -> dict[str, Any]:
        code = "const r = await eda.pcb_Drc.checkDetailed({includeGroups:true}); return r || null;"
        return self.invoke(session_id, code, timeout_ms=120000, timeout=150.0)

    # ---------- 最近工程 ----------
    def discover_projects(self, limit: int = 30) -> list[dict[str, Any]]:
        dirs: list[str] = []
        for d in self.project_dirs + [str(SAMPLES_DIR)]:
            if d and d not in dirs:
                dirs.append(d)
        exts = {".eprj3": 3, ".eprj2": 2, ".eprj": 1, ".epro2": 1, ".elib": 1}
        skip_dirs = {"node_modules", ".git", "__pycache__", "assets", "static", "data", "captures", "exports"}
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        for root in dirs:
            if not root or not Path(root).exists():
                continue
            root_path = Path(root)
            if root_path.is_file() and root_path.suffix.lower() in exts:
                key = str(root_path.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    st = root_path.stat()
                    found.append(self._project_entry(root_path, st, exts[root_path.suffix.lower()]))
                continue
            for cur, dirs_, files in os.walk(root_path):
                rel_depth = len(Path(cur).relative_to(root_path).parts)
                dirs_[:] = [d for d in dirs_ if d.lower() not in skip_dirs and not d.startswith(".") and rel_depth < 4]
                for fn in files:
                    suffix = Path(fn).suffix.lower()
                    if suffix not in exts:
                        continue
                    fp = Path(cur) / fn
                    key = str(fp.resolve()).lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    found.append(self._project_entry(fp, st, exts[suffix]))
                    if len(found) > 200:
                        break
                if len(found) > 200:
                    break
        # 优先 .eprj3 与最近修改
        found.sort(key=lambda p: (p["priority"], p["mtime"]), reverse=True)
        bundled = str((SAMPLES_DIR / "official-example" / "eprj3-example.eprj3").resolve())
        for p in found:
            try:
                p["is_bundled"] = str(Path(p["path"]).resolve()) == bundled
                p["exists"] = True
            except Exception:
                p["is_bundled"] = False
        # 内置示例置顶
        found.sort(key=lambda p: (1 if p.get("is_bundled") else 0, p["priority"], p["mtime"]), reverse=True)
        return found[:limit]

    @staticmethod
    def _project_entry(fp: Path, st: os.stat_result, priority: int) -> dict[str, Any]:
        name = fp.stem
        if priority >= 2:
            # 文件夹同名 .eprj3 时取目录名更直观
            if fp.parent.name and fp.parent.name not in ("samples", "official-example") and fp.stem in ("project", fp.parent.name):
                name = fp.parent.name
        return {
            "path": str(fp),
            "name": name,
            "ext": fp.suffix.lower(),
            "dir": str(fp.parent),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "priority": priority,
            "is_bundled": False,
            "exists": True,
        }