"""Ren stays quiet while the candidate codes, and never nudges someone who is typing."""

import asyncio
import time

from pipecat.frames.frames import LLMMessagesAppendFrame

from app.problems import all_problems
from app.prompts import interviewer_system_prompt
from app.voice import THINK, TURN_COMPLETION, CodingAwareTurnGate, CodingAwareTurnStrategies


def _problem():
    return next(iter(all_problems().values()))


def test_coding_prompt_keeps_ren_silent_with_markers():
    quiet = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    code_line = next(line for line in quiet.splitlines() if line.startswith("- code:") and "Answer direct" in line)
    assert f"reply with only {THINK}" in code_line
    assert "Mm-hm" not in code_line
    # Without the turn markers she falls back to a short acknowledgement.
    plain = interviewer_system_prompt(_problem(), 45, "cpp")
    assert "Mm-hm" in next(line for line in plain.splitlines() if line.startswith("- code:") and "Answer direct" in line)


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


def test_check_ins_ask_for_status_not_hints():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    silence = next(line for line in prompt.splitlines() if line.startswith("- silence:"))
    assert "Where are you at?" in silence
    assert "Never offer a hint or ask whether they want one" in silence
    assert "Never ask whether they want a hint" in prompt
