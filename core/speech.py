# -*- coding: utf-8 -*-
"""PCB Copilot — 离线语音输入（本地 SenseVoice 识别）。

使用 sherpa-onnx + SenseVoice Small (int8) 在本机把麦克风录音转成文字：
- 不调用任何云端语音接口，不上传音频，不需要额外 API Key；
- 首次识别时懒加载模型（约 1 秒），之后单次 5 秒语音识别约 0.1–0.5 秒；
- 仅接受 WAV（PCM 8/16/24/32 bit，单/多声道，任意采样率，自动转 16 kHz 单声道）。
"""
from __future__ import annotations

import importlib.util
import io
import os
import re
import threading
import time
import wave
from pathlib import Path
from typing import Any

from .config import BASE_DIR

VOICE_ENGINE_LABEL = "SenseVoice Small int8（本地离线）"
VOICE_MODEL_ID = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
VOICE_MODEL_DIRNAME = VOICE_MODEL_ID
VOICE_MODELSCOPE_REPO = "sofarsogood001/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8"
VOICE_MODELSCOPE_FILE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.zip"
VOICE_MODELSCOPE_URL = (
    f"https://modelscope.cn/models/{VOICE_MODELSCOPE_REPO}/resolve/master/{VOICE_MODELSCOPE_FILE}"
)
VOICE_GITHUB_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
)
VOICE_MODEL_FILES = ("model.int8.onnx", "tokens.txt")
VOICE_SAMPLE_RATE = 16000
VOICE_MAX_SECONDS = 60
VOICE_MIN_SECONDS = 0.2


class SpeechError(Exception):
    def __init__(self, message: str, code: str = "VOICE_ERROR", status: int = 500,
                 detail: str = "", hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = int(status)
        self.detail = detail
        self.hint = hint


def voice_model_dir() -> Path:
    override = (os.environ.get("PCB_COPILOT_SPEECH_MODEL_DIR") or "").strip()
    if override:
        return Path(override)
    return BASE_DIR / "models" / VOICE_MODEL_DIRNAME


def _package_available() -> bool:
    try:
        return (importlib.util.find_spec("sherpa_onnx") is not None
                and importlib.util.find_spec("numpy") is not None)
    except Exception:
        return False


def _model_ready() -> bool:
    d = voice_model_dir()
    return all((d / name).is_file() for name in VOICE_MODEL_FILES)


def voice_status() -> dict[str, Any]:
    pkg = _package_available()
    model = _model_ready()
    ready = pkg and model
    if ready:
        message = "本地语音识别已就绪：SenseVoice Small（中文 / 英文混合，离线转写，不上传音频）"
    elif not pkg:
        message = "缺少本地语音识别引擎 sherpa-onnx，请运行 pip install -r requirements.txt"
    else:
        message = "尚未安装本地语音模型，请运行 python scripts/setup_voice_model.py 下载（约 153 MB）"
    return {
        "ready": ready,
        "engine": VOICE_ENGINE_LABEL,
        "model": VOICE_MODEL_ID,
        "package_available": pkg,
        "model_ready": model,
        "model_dir": str(voice_model_dir()),
        "languages": ["zh", "en", "ja", "ko", "yue"],
        "sample_rate": VOICE_SAMPLE_RATE,
        "max_seconds": VOICE_MAX_SECONDS,
        "privacy": "local-only",
        "message": message,
        "setup_command": "python scripts/setup_voice_model.py",
    }


_recognizer: Any = None
_model_lock = threading.RLock()
_decode_lock = threading.Lock()


def _load_recognizer() -> Any:
    global _recognizer
    if _recognizer is not None:
        return _recognizer
    with _model_lock:
        if _recognizer is not None:
            return _recognizer
        st = voice_status()
        if not st["package_available"]:
            raise SpeechError(
                "本地语音识别引擎未安装",
                code="VOICE_ENGINE_MISSING",
                status=503,
                hint="请在运行工作台的 Python 环境执行 pip install -r requirements.txt（需要 sherpa-onnx 与 numpy）。",
            )
        if not st["model_ready"]:
            raise SpeechError(
                "本地语音识别模型未安装",
                code="VOICE_MODEL_MISSING",
                status=503,
                hint="请运行 python scripts/setup_voice_model.py 下载约 153 MB 的 SenseVoice 模型后重试。",
            )
        d = voice_model_dir()
        try:
            import sherpa_onnx  # type: ignore
            threads = max(1, min(4, os.cpu_count() or 2))
            _recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(d / "model.int8.onnx"),
                tokens=str(d / "tokens.txt"),
                num_threads=threads,
                sample_rate=VOICE_SAMPLE_RATE,
                language="auto",
                use_itn=True,
                provider="cpu",
            )
        except SpeechError:
            raise
        except Exception as ex:
            raise SpeechError(
                "本地语音识别引擎初始化失败",
                code="VOICE_INIT_FAILED",
                status=500,
                detail=str(ex),
                hint="请确认 models 目录下的模型文件完整（model.int8.onnx 约 228 MB、tokens.txt）。",
            ) from ex
    return _recognizer


def _clean_text(text: Any) -> str:
    s = str(text or "")
    s = re.sub(r"<\|[^|>]+\|>", "", s)
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", s)
    return s.strip()


def _clean_tag(tag: Any) -> str:
    s = str(tag or "")
    m = re.search(r"<\|([^|>]+)\|>", s)
    if m:
        return m.group(1).strip().lower()
    return s.strip().lower()


def decode_wav(data: bytes) -> tuple[Any, float]:
    """把 WAV 字节解码为 16 kHz 单声道 float32 numpy 数组，返回 (samples, duration_sec)。"""
    if not data or len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise SpeechError(
            "上传的音频不是有效的 WAV 文件",
            code="INVALID_AUDIO",
            status=400,
            hint="请在前端重新录音；接口只接受浏览器生成的 16 kHz 单声道 WAV（PCM）。",
        )
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            nframes = wf.getnframes()
            comp = wf.getcomptype()
            if comp != "NONE":
                raise SpeechError("不支持压缩格式的 WAV 音频", code="INVALID_AUDIO", status=400)
            raw = wf.readframes(nframes)
    except SpeechError:
        raise
    except Exception as ex:
        raise SpeechError("无法解析 WAV 音频", code="INVALID_AUDIO", status=400, detail=str(ex)) from ex

    if channels < 1 or sample_rate < 4000 or nframes <= 0 or not raw:
        raise SpeechError("录音内容为空或格式不正确", code="INVALID_AUDIO", status=400)

    duration = nframes / float(sample_rate)
    if duration < VOICE_MIN_SECONDS:
        raise SpeechError(
            f"录音太短（{duration:.2f} 秒），请点击麦克风后完整说出问题",
            code="AUDIO_TOO_SHORT",
            status=400,
        )
    if duration > VOICE_MAX_SECONDS + 1.0:
        raise SpeechError(
            f"录音超过 {VOICE_MAX_SECONDS} 秒，请分句后再试",
            code="AUDIO_TOO_LONG",
            status=400,
        )

    try:
        import numpy as np  # type: ignore
    except Exception as ex:
        raise SpeechError("缺少 numpy，无法解码音频", code="VOICE_ENGINE_MISSING", status=503) from ex

    if sampwidth == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        signed = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        signed = np.where(signed >= 0x800000, signed - 0x1000000, signed)
        x = signed.astype(np.float32) / 8388608.0
    elif sampwidth == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise SpeechError(f"不支持的 WAV 位深：{sampwidth * 8} bit", code="INVALID_AUDIO", status=400)

    if channels > 1:
        usable = (len(x) // channels) * channels
        x = x[:usable].reshape(-1, channels).mean(axis=1)
    x = np.ascontiguousarray(x, dtype=np.float32)

    if sample_rate != VOICE_SAMPLE_RATE and len(x) > 1:
        n_out = max(1, int(round(len(x) * VOICE_SAMPLE_RATE / float(sample_rate))))
        src_idx = np.arange(len(x), dtype=np.float64)
        dst_idx = np.arange(n_out, dtype=np.float64) * (sample_rate / float(VOICE_SAMPLE_RATE))
        x = np.interp(dst_idx, src_idx, x).astype(np.float32)
        x = np.ascontiguousarray(x, dtype=np.float32)

    return x, float(len(x)) / float(VOICE_SAMPLE_RATE)


def transcribe_wav(data: bytes) -> dict[str, Any]:
    t0 = time.perf_counter()
    samples, duration = decode_wav(data)
    t_decode = time.perf_counter()
    recognizer = _load_recognizer()
    with _decode_lock:
        stream = recognizer.create_stream()
        stream.accept_waveform(VOICE_SAMPLE_RATE, samples)
        recognizer.decode_stream(stream)
        result = stream.result
    text = _clean_text(getattr(result, "text", ""))
    lang = _clean_tag(getattr(result, "lang", ""))
    emotion = _clean_tag(getattr(result, "emotion", ""))
    event = _clean_tag(getattr(result, "event", ""))
    elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
    return {
        "text": text,
        "empty": not bool(text),
        "lang": lang or "auto",
        "emotion": emotion,
        "event": event,
        "duration_sec": round(duration, 2),
        "elapsed_ms": elapsed_ms,
        "decode_ms": int(round((time.perf_counter() - t_decode) * 1000)),
        "engine": VOICE_ENGINE_LABEL,
    }