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


def test_word_times_spread_over_the_audio():
    """Captions follow Ren's voice: each word gets a start time within the sentence's audio."""
    from app.call.voice_timing import estimate_word_times

    text = "Okay, so that's O of n squared time and constant space."
    times = estimate_word_times(text, 3.4)
    assert [w for w, _ in times] == text.split()
    starts = [t for _, t in times]
    assert starts[0] == 0 and starts == sorted(starts) and starts[-1] < 3.4
    # "Okay," is followed by a pause, so "so" starts later than its letters alone explain.
    assert starts[1] > starts[2] - starts[1]
    # A later sentence of the same reply starts where the previous one ended.
    assert estimate_word_times("Go ahead.", 1.0, offset=3.4)[0] == ("Go", 3.4)
    assert estimate_word_times("", 2.0) == [] and estimate_word_times("Hi.", 0) == []


def test_ren_voice_reports_word_timings(monkeypatch):
    """The voice service sends words with timings instead of one block per sentence."""
    import asyncio

    import numpy as np
    from pipecat.frames.frames import TTSAudioRawFrame

    from app.call import voice_timing

    added = []

    async def fake_kokoro_run(self, text, context_id):
        yield TTSAudioRawFrame(audio=np.zeros(24000, dtype=np.int16).tobytes(), sample_rate=24000, num_channels=1)

    async def fake_add(self, word_times, context_id=None, **_):
        added.append((context_id, list(word_times)))

    monkeypatch.setattr(voice_timing.KokoroTTSService, "run_tts", fake_kokoro_run)
    monkeypatch.setattr(voice_timing.KokoroTTSService, "add_word_timestamps", fake_add)
    service = voice_timing.TimedKokoroTTSService.__new__(voice_timing.TimedKokoroTTSService)
    service._offsets = {}

    async def speak(text):
        return [f async for f in service.run_tts(text, "reply-1")]

    asyncio.run(speak("Hi there."))
    asyncio.run(speak("Go ahead."))
    assert added[0] == ("reply-1", [("Hi", 0.0), ("there.", added[0][1][1][1])])
    assert added[1][1][0] == ("Go", 1.0)  # starts after the first one-second sentence
