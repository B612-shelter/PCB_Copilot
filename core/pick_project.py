# -*- coding: utf-8 -*-
"""弹出系统文件选择框，选择一个嘉立创 EDA 工程文件。

由本地服务以子进程方式调用：对话框在主线程创建，避免后台 HTTP 线程里
tkinter 的线程问题；结果以单行 JSON 打印到 stdout（ASCII 转义，避免编码问题）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_EXTS = (".eprj3", ".eprj2", ".epro2", ".eprj")


def _initial_dir(raw: str) -> str:
    text = (raw or "").strip()
    if text:
        p = Path(text)
        if p.is_file():
            p = p.parent
        if p.is_dir():
            return str(p)
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        return str(desktop)
    return str(Path.home())


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    initial_raw = ""
    if "--initial" in args:
        idx = args.index("--initial")
        if idx + 1 < len(args):
            initial_raw = args[idx + 1]
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        root.update_idletasks()
        selected = filedialog.askopenfilename(
            parent=root,
            title="选择嘉立创 EDA 工程文件",
            initialdir=_initial_dir(initial_raw),
            filetypes=[
                ("嘉立创 EDA 工程", "*.eprj3 *.eprj2 *.epro2 *.eprj"),
                ("所有文件", "*.*"),
            ],
        )
        try:
            root.destroy()
        except Exception:
            pass
        print(json.dumps({"ok": True, "path": selected or ""}, ensure_ascii=True), flush=True)
        return 0
    except Exception as ex:
        print(json.dumps({"ok": False, "error": str(ex), "path": ""}, ensure_ascii=True), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())