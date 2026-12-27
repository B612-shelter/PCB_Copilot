# -*- coding: utf-8 -*-
"""下载并安装 PCB Copilot 语音输入的本地离线模型（SenseVoice Small int8）。

模型文件约 228 MB，不随 GitHub 仓库提交；首次克隆后运行本脚本一次即可：

    python scripts/setup_voice_model.py

脚本会优先从 ModelScope（国内速度快）下载，失败时回退到 GitHub Release。
模型仅用于本机语音转文字，音频不会上传到任何服务器。
"""
from __future__ import annotations

import os
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_ID = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
TARGET_DIR = Path(os.environ.get("PCB_COPILOT_SPEECH_MODEL_DIR") or (ROOT / "models" / MODEL_ID))
REQUIRED = ("model.int8.onnx", "tokens.txt")
OPTIONAL = ("silero_vad.onnx",)

MODELSCOPE_URL = (
    "https://modelscope.cn/models/sofarsogood001/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8/"
    "resolve/master/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.zip"
)
GITHUB_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
)
MIN_ARCHIVE_BYTES = 100 * 1024 * 1024


def already_ready() -> bool:
    return all((TARGET_DIR / name).is_file() for name in REQUIRED)


def download(url: str, dest: Path) -> None:
    print(f"正在下载语音模型：{url}")
    req = urllib.request.Request(url, headers={"User-Agent": "PCB-Copilot-Voice-Setup/1.0"})
    t0 = time.time()
    total = 0
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as f:
        total_header = resp.headers.get("Content-Length")
        total = int(total_header) if total_header and total_header.isdigit() else 0
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done = f.tell()
            if total:
                pct = done * 100.0 / total
                sys.stdout.write(f"\r  {done / 1048576:.1f} / {total / 1048576:.1f} MB（{pct:.1f}%）")
            else:
                sys.stdout.write(f"\r  {done / 1048576:.1f} MB")
            sys.stdout.flush()
    sys.stdout.write(f"\n下载完成：{dest.stat().st_size / 1048576:.1f} MB，用时 {time.time() - t0:.1f} 秒\n")
    if dest.stat().st_size < MIN_ARCHIVE_BYTES:
        raise RuntimeError(f"下载文件过小（{dest.stat().st_size} 字节），可能不是完整模型包")


def extract_required(archive: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    wanted = set(REQUIRED) | set(OPTIONAL)
    found: set[str] = set()
    if zipfile.is_zipfile(str(archive)):
        with zipfile.ZipFile(str(archive)) as zf:
            for info in zf.infolist():
                if info.is_dir() or "__MACOSX" in info.filename:
                    continue
                base = Path(info.filename).name
                if base in wanted:
                    with zf.open(info) as src, open(target / base, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    found.add(base)
    else:
        with tarfile.open(str(archive), "r:*") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base = Path(member.name).name
                if base in wanted:
                    src = tf.extractfile(member)
                    if src is None:
                        continue
                    with open(target / base, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    found.add(base)
    missing = [name for name in REQUIRED if name not in found or not (target / name).is_file()]
    if missing:
        raise RuntimeError(f"模型包中缺少文件：{', '.join(missing)}")


def main() -> int:
    if already_ready():
        print(f"语音模型已安装：{TARGET_DIR}")
        return 0
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    env_url = (os.environ.get("PCB_COPILOT_SPEECH_MODEL_URL") or "").strip()
    urls = [u for u in (env_url, MODELSCOPE_URL, GITHUB_URL) if u]
    last_err: Exception | None = None
    with tempfile.TemporaryDirectory(prefix="pcb_voice_model_") as tmp:
        archive = Path(tmp) / "sensevoice-model.bin"
        for url in urls:
            try:
                if archive.exists():
                    archive.unlink()
                download(url, archive)
                extract_required(archive, TARGET_DIR)
                print(f"语音模型安装完成：{TARGET_DIR}")
                print("请重启 PCB Copilot（或刷新工作台页面）后点击 AI 副驾输入框左侧的麦克风按钮使用。")
                return 0
            except Exception as ex:
                last_err = ex
                print(f"\n从该地址安装失败：{ex}", file=sys.stderr)
    print(f"语音模型安装失败：{last_err}", file=sys.stderr)
    print("可以手动下载模型压缩包并解压到：", TARGET_DIR, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())