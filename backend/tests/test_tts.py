"""Voice file status (no download in tests)."""

from app import tts
from app.config import settings


def test_voice_is_ready_when_files_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "tts_model_dir", tmp_path)
    monkeypatch.setattr(tts, "_state", "off")
    (tmp_path / tts.model_file()).write_bytes(b"x")
    (tmp_path / tts.VOICES_FILE).write_bytes(b"x")
    tts.start()
    assert tts.is_ready()
    assert tts.status() == {"state": "ready", "voice": settings.tts_voice}


def test_voice_off_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "tts_enabled", False)
    monkeypatch.setattr(tts, "_state", "off")
    tts.start()
    assert not tts.is_ready()
