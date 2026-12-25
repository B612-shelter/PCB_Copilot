# -*- coding: utf-8 -*-
"""嘉立创 EDA 官方 MCP 客户端（纯标准库实现）。

工作方式：
  1. 启动子进程 `lceda-pro --mcp http --port <port> --token <token>`（该模式仅监听 127.0.0.1）；
  2. 通过 JSON-RPC 2.0（HTTP POST）完成 initialize / tools/list / tools/call；
  3. 使用官方暴露的三个工具：`lceda-pro.help`、`lceda-pro.discover`、`lceda-pro.call`，
     由本模块封装为 help() / discover() / call() / doc_api() / invoke()。

只读能力（文档查询、命令发现、session 列表等）由 AI 按需调用；
真正的板图修改由 server.py 的受控变更流程先生成预览、经用户确认后才调用 invoke()。
"""
from __future__ import annotations

import atexit
import json
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Callable

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0


class McpError(RuntimeError):
    def __init__(self, message: str, code: str = "MCP_ERROR", detail: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    if not port or port <= 0:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            return s.connect_ex((host, port)) == 0
        except OSError:
            return False


class JlcMcpClient:
    """管理一个由本进程托管的 `lceda-pro --mcp http` 服务，并提供 JSON-RPC 调用封装。"""

    def __init__(self, resolve_exe: Callable[[], str | None], preferred_port: int = 3030):
        self._resolve_exe = resolve_exe
        self.preferred_port = preferred_port
        self._lock = threading.RLock()
        self.proc: subprocess.Popen | None = None
        self.port: int = 0
        self.token: str = ""
        self.started_at: str = ""
        self.server_info: dict[str, Any] = {}
        self.protocol: str = ""
        self.tools: list[dict[str, Any]] = []
        self.last_error: str = ""
        self._req_id = 0
        self._initialized = False
        atexit.register(self.stop)

    # ------------------------------------------------------------------
    # 进程与生命周期
    # ------------------------------------------------------------------
    def _alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _pick_port(self) -> int:
        for p in range(self.preferred_port, self.preferred_port + 40):
            if not _port_open(p):
                return p
        raise McpError("找不到可用于嘉立创 MCP 服务的本地端口（3030-3069 都被占用）。", "MCP_NO_PORT")

    def _reset_locked(self) -> None:
        proc = self.proc
        self.proc = None
        self.port = 0
        self.token = ""
        self._initialized = False
        self.tools = []
        self.server_info = {}
        self.protocol = ""
        self.started_at = ""
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def stop(self) -> None:
        with self._lock:
            self._reset_locked()

    def start(self, timeout: float = 10.0) -> dict[str, Any]:
        with self._lock:
            if self._alive() and self._initialized:
                return self.status()
            self._reset_locked()
            try:
                exe = self._resolve_exe()
            except Exception:
                exe = None
            if not exe:
                self.last_error = "未找到嘉立创 EDA 专业版（lceda-pro.exe），无法启动 MCP 服务。"
                raise McpError(self.last_error, "NOT_INSTALLED")
            self.last_error = ""
            port = self._pick_port()
            token = secrets.token_hex(16)
            cmd = [exe, "--mcp", "http", "--port", str(port), "--token", token]
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW if IS_WIN else 0,
                )
            except Exception as ex:
                self.last_error = f"启动嘉立创 MCP 服务失败：{ex}"
                raise McpError(self.last_error, "MCP_SPAWN_FAILED") from ex
            self.proc = proc
            self.port = port
            self.token = token
            self.started_at = datetime.now().astimezone().isoformat(timespec="seconds")
            self._initialized = False

            deadline = time.time() + timeout
            last_exc: Exception | None = None
            while time.time() < deadline:
                if proc.poll() is not None:
                    last_exc = McpError(f"进程已退出（退出码 {proc.returncode}）", "MCP_EXITED")
                    break
                if _port_open(port):
                    try:
                        init = self._rpc("initialize", {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "pcb-copilot", "version": "0.2.0"},
                        }, timeout=8.0)
                        self.server_info = init.get("serverInfo") if isinstance(init, dict) else {}
                        self.protocol = str(init.get("protocolVersion") or "") if isinstance(init, dict) else ""
                        try:
                            self._rpc("notifications/initialized", None, timeout=3.0, notification=True)
                        except Exception:
                            pass
                        tools_res = self._rpc("tools/list", {}, timeout=6.0)
                        self.tools = (tools_res.get("tools") or []) if isinstance(tools_res, dict) else []
                        self._initialized = True
                        return self.status()
                    except Exception as ex:
                        last_exc = ex
                time.sleep(0.15)

            detail = f"：{getattr(last_exc, 'message', str(last_exc))}" if last_exc else ""
            self.last_error = f"嘉立创 MCP 服务未能在 {timeout:.0f} 秒内就绪{detail}"
            self._reset_locked()
            raise McpError(self.last_error, "MCP_START_FAILED")

    def ensure_started(self) -> None:
        with self._lock:
            if self._alive() and self._initialized:
                return
        self.start()

    def status(self) -> dict[str, Any]:
        with self._lock:
            alive = self._alive() and self._initialized
            if not alive and self.proc is not None and self.proc.poll() is not None:
                if not self.last_error:
                    self.last_error = "嘉立创 MCP 服务进程已退出"
                self._reset_locked()
            try:
                exe = self._resolve_exe() or ""
            except Exception:
                exe = ""
            return {
                "installed": bool(exe),
                "running": bool(alive),
                "pid": self.proc.pid if (alive and self.proc) else None,
                "port": self.port if alive else None,
                "url": f"http://127.0.0.1:{self.port}/" if alive else "",
                "transport": "http",
                "started_at": self.started_at if alive else "",
                "server": dict(self.server_info) if alive else {},
                "protocol": self.protocol if alive else "",
                "tools": [
                    {"name": str(t.get("name") or ""), "description": str(t.get("description") or "")[:300]}
                    for t in (self.tools if alive else [])
                ],
                "tool_count": len(self.tools) if alive else 0,
                "last_error": self.last_error or "",
            }

    # ------------------------------------------------------------------
    # JSON-RPC 传输
    # ------------------------------------------------------------------
    def _post(self, port: int, token: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        url = f"http://127.0.0.1:{port}/"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
        }
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace").strip()
                ctype = str(resp.headers.get("Content-Type") or "")
        except urllib.error.HTTPError as ex:
            body = ""
            try:
                body = ex.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            raise McpError(f"嘉立创 MCP 服务返回 HTTP {ex.code}" + (f"：{body}" if body else ""), "MCP_HTTP_ERROR") from ex
        except Exception as ex:
            raise McpError(f"无法连接嘉立创 MCP 服务：{ex}", "MCP_CONNECTION") from ex
        if not raw:
            return {}
        if "text/event-stream" in ctype or raw.startswith("data:") or raw.startswith("event:"):
            last = None
            for line in raw.splitlines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if not chunk or chunk == "[DONE]":
                    continue
                try:
                    obj = json.loads(chunk)
                    if isinstance(obj, dict) and ("result" in obj or "error" in obj):
                        last = obj
                except Exception:
                    continue
            if last is not None:
                return last
            raise McpError("嘉立创 MCP 返回了空的流式响应", "MCP_BAD_OUTPUT")
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {"result": obj}
        except Exception as ex:
            raise McpError("嘉立创 MCP 返回了无法解析的数据", "MCP_BAD_OUTPUT", raw[:300]) from ex

    def _rpc(self, method: str, params: Any = None, *, timeout: float = 20.0, notification: bool = False) -> dict[str, Any]:
        with self._lock:
            port, token = self.port, self.token
            if not port or not token or not self._alive():
                raise McpError("嘉立创 MCP 服务未启动", "MCP_NOT_RUNNING")
            if notification:
                rid = None
            else:
                self._req_id += 1
                rid = self._req_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if rid is not None:
            payload["id"] = rid
        if params is not None:
            payload["params"] = params
        resp = self._post(port, token, payload, timeout)
        if notification:
            return resp if isinstance(resp, dict) else {}
        if resp.get("error"):
            err = resp.get("error")
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise McpError(f"嘉立创 MCP 调用失败：{msg}", "MCP_RPC_ERROR")
        result = resp.get("result")
        return result if isinstance(result, dict) else {}

    def _call_tool(self, name: str, arguments: dict[str, Any], *, timeout: float = 20.0) -> Any:
        result = self._rpc("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)
        texts: list[str] = []
        for c in result.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str):
                texts.append(c["text"])
        text = "\n".join(texts).strip()
        parsed: Any = None
        if text:
            try:
                parsed = json.loads(text)
            except Exception:
                parsed = None
        if result.get("isError"):
            msg = ""
            if isinstance(parsed, dict):
                msg = str(parsed.get("message") or parsed.get("error") or "")
            if not msg:
                msg = text[:400] or "未知错误"
            raise McpError(f"嘉立创 MCP 工具 {name} 执行失败：{msg}", "MCP_TOOL_ERROR", text[:600])
        if parsed is not None:
            return parsed
        return {"ok": True, "text": text}

    # ------------------------------------------------------------------
    # 官方 MCP 工具封装
    # ------------------------------------------------------------------
    def help(self, path: str | None = None, *, timeout: float = 15.0) -> Any:
        self.ensure_started()
        args: dict[str, Any] = {"path": path} if path else {}
        return self._call_tool("lceda-pro.help", args, timeout=timeout)

    def discover(self, query: str, limit: int = 8, *, timeout: float = 15.0) -> Any:
        self.ensure_started()
        lim = max(1, min(30, int(limit or 8)))
        return self._call_tool("lceda-pro.discover", {"query": query, "limit": lim}, timeout=timeout)

    def call(self, path: str, input: dict[str, Any] | None = None, *, timeout: float = 30.0) -> Any:
        self.ensure_started()
        payload = input if isinstance(input, dict) else {}
        return self._call_tool("lceda-pro.call", {"path": path, "input": payload}, timeout=timeout)

    def doc_api(self, *, search: str = "", class_name: str = "", method_name: str = "") -> Any:
        """查询 eda 扩展 API 文档（search 与 className/methodName 互斥）。"""
        inp: dict[str, Any] = {}
        if search:
            inp["search"] = search
        else:
            if class_name:
                inp["className"] = class_name
            if method_name:
                inp["methodName"] = method_name
        resp = self.call("doc.api", inp, timeout=25.0)
        if isinstance(resp, dict):
            if resp.get("ok") is False:
                err = resp.get("error")
                msg = err.get("message") if isinstance(err, dict) else str(err or "doc.api 调用失败")
                raise McpError(f"查询嘉立创 API 文档失败：{msg}", "MCP_CALL_FAILED")
            if "data" in resp:
                return resp.get("data")
        return resp

    def invoke(self, session_id: str, code: str, *, timeout_ms: int = 60000) -> Any:
        """在指定嘉立创会话中执行一段异步函数体代码，返回其返回值。"""
        if not session_id:
            raise McpError("缺少嘉立创会话 ID", "NO_SESSION")
        self.ensure_started()
        timeout = max(20.0, timeout_ms / 1000.0 + 15.0)
        resp = self.call("invoke", {"session": session_id, "code": code, "timeout": int(timeout_ms)}, timeout=timeout)
        if isinstance(resp, dict):
            if resp.get("ok") is False:
                err = resp.get("error")
                if isinstance(err, dict):
                    msg = str(err.get("message") or err.get("code") or "invoke 执行失败")
                else:
                    msg = str(err or resp.get("message") or "invoke 执行失败")
                raise McpError(msg, "INVOKE_FAILED", json.dumps(resp, ensure_ascii=False)[:500])
            if "data" in resp:
                return resp.get("data")
        return resp