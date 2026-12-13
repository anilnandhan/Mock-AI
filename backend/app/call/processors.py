"""Our own steps in Ren's pipeline (see pipeline.py for where each one sits)."""

import logging
from typing import TYPE_CHECKING

from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    LLMMarkerResponseFrame,
    MetricsFrame,
    TTSSpeakFrame,
)
from pipecat.metrics.metrics import LLMUsageMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from .. import usage

if TYPE_CHECKING:
    from .interview_call import InterviewCall

log = logging.getLogger("app.voice")


class ReplyLogger(FrameProcessor):
    """Logs each of Ren's raw replies with its turn marker, and every interruption.

    Sits right after the LLM. The marker says how Ren judged the candidate's turn:
    [ok] finished, [mid] stopped mid-sentence, [wait] still thinking.
    """

    def __init__(self, call: "InterviewCall"):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMMarkerResponseFrame):
            log.info("[%s] reply marker=%s raw=%r", self._call.sid, frame.marker, frame.raw[:200])
            text = frame.raw.strip()
            if frame.marker is None and text and not self._call.candidate_talking:
                # Ren forgot the marker. Pipecat holds text back until it sees one, so
                # this reply would never be heard: speak it as a finished reply instead.
                log.warning("[%s] reply had no turn marker; speaking it anyway", self._call.sid)
                await self.push_frame(frame, direction)
                await self.push_frame(TTSSpeakFrame(text=text), FrameDirection.DOWNSTREAM)
                return
        elif isinstance(frame, InterruptionFrame) and self._call.bot_speaking:
            log.info("[%s] interrupted (the candidate talked over Ren)", self._call.sid)
        await self.push_frame(frame, direction)


class UsageObserver(BaseObserver):
    """Records the tokens of each of Ren's replies (the interview, then the debrief) for the cost log."""

    def __init__(self, call: "InterviewCall", model: str):
        super().__init__()
        self._call = call
        self._model = model
        self._seen: set[int] = set()  # an observer sees a frame once per hop

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if not isinstance(frame, MetricsFrame) or frame.id in self._seen:
            return
        self._seen.add(frame.id)
        for d in frame.data:
            if isinstance(d, LLMUsageMetricsData):
                u = d.value
                usage.record_tokens(
                    "debrief" if self._call.in_debrief else "interviewer",
                    d.model or self._model,
                    input_tokens=u.prompt_tokens or 0,
                    cache_write=u.cache_creation_input_tokens or 0,
                    cache_read=u.cache_read_input_tokens or 0,
                    output_tokens=u.completion_tokens or 0,
                    session_id=self._call.session_id,
                )


class TurnContextAdder(FrameProcessor):
    """Adds the turn context (time, phase, changed code) to each new candidate message.

    Sits between the user aggregator and the LLM. Only the newest message is ever
    touched, and only once, so earlier history is never edited.
    """

    def __init__(self, call: "InterviewCall"):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            self._call.annotate_latest(frame.context)
        await self.push_frame(frame, direction)
