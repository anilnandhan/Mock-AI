"""Ren's voice with estimated word timings, so her live captions follow her speech.

Kokoro (our local voice) does not report when each word is spoken. Without word
timings Pipecat sends a sentence's text to the browser only after the sentence has
finished playing, so captions trailed Ren's voice by a whole sentence (3-8 s).

Here, once a sentence's audio is made, we know exactly how long it is, and spread
that time across its words: longer words take longer, and punctuation adds a short
pause. Pipecat then releases each word to the browser as its audio plays. The audio
itself is sent exactly as before, so this adds no delay; a word may show about
0.1-0.2 s early or late, which is fine for captions.
"""

import re

from pipecat.frames.frames import TTSAudioRawFrame
from pipecat.services.kokoro.tts import KokoroTTSService

# Kokoro's pauses (kokoro-onnx defaults): after a sentence, and after a clause.
SENTENCE_PAUSE = 0.25
CLAUSE_PAUSE = 0.1


def _pause_after(word: str) -> float:
    if word.endswith((".", "?", "!")):
        return SENTENCE_PAUSE
    if word.endswith((",", ";", ":")):
        return CLAUSE_PAUSE
    return 0.0


def estimate_word_times(text: str, duration: float, offset: float = 0.0) -> list[tuple[str, float]]:
    """When each word of `text` starts, given that saying it took `duration` seconds.

    Times are seconds from the start of Ren's reply (`offset` is where this
    sentence starts in it). Each word gets time in proportion to its letters (at
    least two, so short words still take a moment), plus Kokoro's pause after
    punctuation. The pause after the last word is part of the audio too, so it is
    taken out before sharing the rest.
    """
    words = text.split()
    if not words or duration <= 0:
        return []
    pauses = [_pause_after(w) for w in words]
    total_pause = sum(pauses)
    # Never let the pauses eat most of the time (very short audio, odd punctuation).
    if total_pause > duration * 0.5:
        pauses = [p * duration * 0.5 / total_pause for p in pauses]
        total_pause = duration * 0.5
    weights = [max(2, len(re.sub(r"[^\w]", "", w))) + 1 for w in words]  # +1: the gap between words
    per_unit = (duration - total_pause) / sum(weights)

    times, t = [], offset
    for word, weight, pause in zip(words, weights, pauses):
        times.append((word, round(t, 3)))
        t += weight * per_unit + pause
    return times


class TimedKokoroTTSService(KokoroTTSService):
    """Kokoro that reports (estimated) word timings, so captions grow word by word."""

    def __init__(self, **kwargs):
        # push_text_frames=False: words come from our timings, not one block per sentence.
        super().__init__(push_text_frames=False, **kwargs)
        # Where the next sentence starts within each reply (context), in seconds.
        self._offsets: dict[str, float] = {}

    async def run_tts(self, text: str, context_id: str):
        spoken = 0.0
        async for frame in super().run_tts(text, context_id):
            if isinstance(frame, TTSAudioRawFrame):
                spoken += len(frame.audio) / (2 * frame.num_channels * frame.sample_rate)  # 16-bit samples
            yield frame
        if spoken > 0:
            offset = self._offsets.get(context_id, 0.0)
            await self.add_word_timestamps(estimate_word_times(text, spoken, offset), context_id)
            self._offsets[context_id] = offset + spoken

    async def reset_word_timestamps(self):
        # Pipecat restarts word timing at the end of each reply and on interruption;
        # the next sentence then starts at zero again.
        await super().reset_word_timestamps()
        self._offsets.clear()
