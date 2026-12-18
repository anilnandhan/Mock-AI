"""Ren stays quiet while the candidate codes, and never nudges someone who is typing."""

import asyncio
import time

from pipecat.frames.frames import LLMMessagesAppendFrame

from app.problems import all_problems
from app.call.turns import TURN_COMPLETION, CodingAwareTurnGate, CodingAwareTurnStrategies


def _problem():
    return next(iter(all_problems().values()))


class _Recorder(CodingAwareTurnGate):
    def __init__(self, **kwargs):
        super().__init__(config=TURN_COMPLETION, **kwargs)
        self.stopped_at: float | None = None
        self.pushed: list = []

    async def report_user_turn_stopped(self, *args, **kwargs):
        self.stopped_at = time.monotonic()

    async def push_frame(self, frame, *args, **kwargs):
        self.pushed.append(frame)


def test_no_nudge_while_coding():
    gate = _Recorder(last_active=lambda: 0.0, coding=lambda: True)
    asyncio.run(gate._reprompt_handler(0.05, "nudge"))
    assert gate.stopped_at is not None  # the turn still ends, so their words are kept
    assert gate.pushed == []


def test_nudge_outside_coding():
    gate = _Recorder(last_active=lambda: 0.0, coding=lambda: False)
    asyncio.run(gate._reprompt_handler(0.05, "nudge"))
    assert len(gate.pushed) == 1 and isinstance(gate.pushed[0], LLMMessagesAppendFrame)
    assert gate.pushed[0].messages[0]["content"] == "nudge"


def test_typing_pushes_the_wait_back():
    activity = {"at": 0.0}
    gate = _Recorder(last_active=lambda: activity["at"], coding=lambda: False)

    async def run():
        start = time.monotonic()
        task = asyncio.create_task(gate._reprompt_handler(0.2, "nudge"))
        await asyncio.sleep(0.15)
        activity["at"] = time.monotonic()  # a keystroke just before the wait runs out
        await task
        return start

    start = asyncio.run(run())
    # The nudge waits a full 0.2s after the keystroke, not 0.2s after the start.
    assert gate.stopped_at - start >= 0.34


def test_strategies_use_the_coding_aware_gate():
    strategies = CodingAwareTurnStrategies(config=TURN_COMPLETION, last_active=lambda: 0.0, coding=lambda: False)
    gates = [s for s in strategies.stop if isinstance(s, CodingAwareTurnGate)]
    assert len(gates) == 1 and gates[0] in strategies._stop_extension




def _session_at(phase: str, elapsed_min: float, phase_min: float):
    from datetime import timedelta

    from app.models import InterviewSession, utcnow

    now = utcnow()
    return InterviewSession(
        problem_id="x", phase=phase,
        started_at=now - timedelta(minutes=elapsed_min), phase_started_at=now - timedelta(minutes=phase_min),
    )


def test_follow_up_uses_the_time_left():
    from app.config import settings
    from app.interview.turn_context import build_turn_text

    total = settings.interview_minutes
    # Well into the follow-up but with time left: no "over time", and how long is left.
    text = build_turn_text(_session_at("follow_up", total - 15, 8), "message", "hi", None)
    assert "time left for follow-ups: 12:" in text
    assert "past its target" not in text and "over time" not in text
    # Near the end: wrap up.
    text = build_turn_text(_session_at("follow_up", total - 2.5, 20), "message", "hi", None)
    assert "move to wrap-up" in text


def test_other_phase_targets_are_pacing_only():
    from app.interview.turn_context import build_turn_text

    text = build_turn_text(_session_at("clarify", 10, 9), "message", "hi", None)
    assert "past its target" in text and "pacing only" in text


















def test_sim_repeat_check_ignores_drills():
    from sim.checks import REPEAT

    assert not REPEAT.search("Repeat until both halves come easily.")
    assert REPEAT.search("You asked me to repeat the question twice.")
    assert REPEAT.search("can you repeat that")






def test_tracker_cannot_end_the_follow_up_early():
    from app.call.interview_call import InterviewCall

    early = _session_at("follow_up", 18, 8)
    late = _session_at("follow_up", 43, 20)
    wrap = {"phase": "wrap_up", "interview_over": False}
    assert InterviewCall._too_early_to_wrap_up(early, wrap)
    assert not InterviewCall._too_early_to_wrap_up(late, wrap)  # near the end: wrap-up is right
    assert not InterviewCall._too_early_to_wrap_up(early, {"phase": "wrap_up", "interview_over": True})
    assert not InterviewCall._too_early_to_wrap_up(early, {"phase": "follow_up", "interview_over": False})




def test_sim_quiet_check_lets_ren_answer_a_finished_trace():
    from sim.checks import DONE

    assert DONE.search("ok, i think that's the code. so for prices 7, 1, 5, 3, 6, 4, min starts at 7")
    assert DONE.search("let me trace it on the example")
    assert not DONE.search("okay so here i update the minimum")
    assert not DONE.search("hmm okay that loop")






def test_ren_thinks_only_where_she_judges():
    from app.interview.reasoning import ren_reasoning

    m = "claude-sonnet-5-5"
    for phase in ("approach", "code", "dry_run", "follow_up", "debrief"):
        assert ren_reasoning(m, phase) == {"thinking": {"type": "adaptive"}, "effort": "medium"}
    for phase in ("intro", "clarify", "wrap_up"):
        assert ren_reasoning(m, phase)["thinking"] == {"type": "between_tools"}
    assert ren_reasoning("claude-opus-5-5", "follow_up") == {}









def test_a_reply_without_a_marker_is_spoken_once():
    """Pipecat speaks a reply that forgot its marker; ReplyLogger must not speak it a second time."""
    import asyncio
    from types import SimpleNamespace

    from pipecat.frames.frames import LLMMarkerResponseFrame, TTSSpeakFrame
    from pipecat.processors.frame_processor import FrameDirection

    from app.call.processors import ReplyLogger

    def pushed(marker):
        logger = ReplyLogger(SimpleNamespace(sid="t", candidate_talking=False, bot_speaking=False))
        out = []

        async def push(frame, direction=FrameDirection.DOWNSTREAM):
            out.append(frame)

        logger.push_frame = push
        frame = LLMMarkerResponseFrame(raw="I won't confirm it. Try two, four, one?", marker=marker, kind=None)
        asyncio.run(logger.process_frame(frame, FrameDirection.DOWNSTREAM))
        return out, frame

    for marker in (None, "[ok]"):
        out, frame = pushed(marker)
        assert out == [frame] and not any(isinstance(f, TTSSpeakFrame) for f in out)


def test_debrief_corrections_retry_a_dropped_connection(monkeypatch):
    import asyncio

    from app.interview import debrief

    calls = []

    async def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) < 2:
            raise ConnectionResetError("reset by peer")
        return {"corrections": [{"point": "x", "correction": "y"}]}

    async def no_wait(_):
        pass

    monkeypatch.setattr(debrief, "_json_call", flaky)
    monkeypatch.setattr(debrief.asyncio, "sleep", no_wait)
    assert asyncio.run(debrief.corrections("a", "b")) == [{"point": "x", "correction": "y"}]
    assert len(calls) == 2






def test_fact_check_replaces_only_quotes_it_finds(monkeypatch):
    import asyncio
    import json as _json
    from types import SimpleNamespace

    from app.report import fact_check as report
    from app.config import settings

    monkeypatch.setattr(settings, "report_check_model", "fake")
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    fixes = {"fixes": [
        {"quote": "I had to prompt the backward scan", "problem": "they proposed it", "fixed": "you proposed the backward scan yourself"},
        {"quote": "not in the report", "problem": "x", "fixed": "y"},
    ]}

    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get_final_message(self):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=_json.dumps(fixes))], usage=None, model="fake")

    client = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: Stream()))
    monkeypatch.setattr("app.providers.anthropic_provider.get_client", lambda: client)
    monkeypatch.setattr(report.usage, "record_message", lambda *a: None)
    data = {"moments": [{"time": "14:04", "what": "Then I had to prompt the backward scan."}], "summary": "ok"}
    fixed, applied = asyncio.run(report.fact_check("record", data))
    assert fixed["moments"][0]["what"] == "Then you proposed the backward scan yourself."
    assert fixed["moments"][0]["time"] == "14:04" and len(applied) == 1


def test_sim_rates_count_compound_questions_but_allow_and_why():
    from sim.checks import COMPOUND, NOTES_MENTION

    assert COMPOUND.search("What does your idea give, and is there a better way?")
    assert COMPOUND.search("With n that big, would that be fine? Can you avoid it?")
    assert not COMPOUND.search("Would it still be correct, and why?")
    assert NOTES_MENTION.search("Using the sequential order from my notes, that works.")
