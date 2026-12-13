"""Ren's voice files: Kokoro (open source, free, runs on this machine).

The model files (about 350 MB) are downloaded into backend/models/ the first time
the server starts. Each live call (call/services.py) loads them into its own Kokoro voice.
Until the download finishes, calls are refused with a "voice is loading" message.
"""

import io
import logging
import shutil
import wave
from functools import lru_cache
import threading
import time
import urllib.request
from pathlib import Path

from .config import settings

log = logging.getLogger("app.tts")

MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = {"standard": "kokoro-v1.0.onnx", "int8": "kokoro-v1.0.int8.onnx"}
VOICES_FILE = "voices-v1.0.bin"

# off | loading | ready | error
_state = "off"


def status() -> dict:
    return {"state": _state, "voice": settings.tts_voice}


def is_ready() -> bool:
    return _state == "ready"


def model_file() -> str:
    return MODEL_FILES[settings.tts_model]


def model_path() -> Path:
    return settings.tts_model_dir / model_file()


def voices_path() -> Path:
    return settings.tts_model_dir / VOICES_FILE


def start() -> None:
    """Make sure the voice files are here, downloading them in the background. Returns at once."""
    global _state
    if not settings.tts_enabled:
        log.warning("voice: TTS_ENABLED=false, so live calls are unavailable")
        return
    if _state in ("loading", "ready"):
        return
    if model_path().exists() and voices_path().exists():
        _state = "ready"
        log.info("voice: ready (%s, %s model)", settings.tts_voice, settings.tts_model)
        return
    _state = "loading"
    threading.Thread(target=_fetch, name="tts-download", daemon=True).start()


def _download(name: str) -> None:
    dest = settings.tts_model_dir / name
    tmp = dest.with_name(name + ".part")
    log.info("voice: downloading %s (first run only, this can take a minute)", name)
    started = time.monotonic()
    with urllib.request.urlopen(MODEL_URL + name, timeout=60) as resp, open(tmp, "wb") as out:
        shutil.copyfileobj(resp, out, 1 << 20)
    tmp.replace(dest)
    log.info("voice: downloaded %s in %.0fs", name, time.monotonic() - started)


def _fetch() -> None:
    global _state
    try:
        settings.tts_model_dir.mkdir(parents=True, exist_ok=True)
        for name in (model_file(), VOICES_FILE):
            if not (settings.tts_model_dir / name).exists():
                _download(name)
        _state = "ready"
        log.info("voice: ready (%s, %s model)", settings.tts_voice, settings.tts_model)
    except Exception:
        _state = "error"
        log.exception("voice: could not download the voice files; live calls are unavailable")


# What Ren says in the pre-call check, so the candidate can hear her before joining.
SAMPLE_TEXT = "Hi, I'm Ren. If you can hear me clearly, you're all set."


@lru_cache(maxsize=1)
def sample_wav() -> bytes:
    """Ren saying SAMPLE_TEXT, as a WAV file (made once, then kept in memory)."""
    import numpy as np
    from kokoro_onnx import Kokoro

    kokoro = Kokoro(str(model_path()), str(voices_path()))
    lang = "en-gb" if settings.tts_voice.startswith("b") else "en-us"
    samples, rate = kokoro.create(SAMPLE_TEXT, voice=settings.tts_voice, speed=settings.tts_speed, lang=lang)
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()
