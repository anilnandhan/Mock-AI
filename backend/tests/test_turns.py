"""Ren stays quiet while the candidate codes, and never nudges someone who is typing."""

import asyncio
import time

from pipecat.frames.frames import LLMMessagesAppendFrame

from app.problems import all_problems
from app.interview.prompts import interviewer_system_prompt
from app.call.turns import THINK, TURN_COMPLETION, CodingAwareTurnGate, CodingAwareTurnStrategies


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


def test_follow_up_rules_dig_until_satisfied():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    follow = next(line for line in prompt.splitlines() if line.startswith("- follow_up:") and "private notes" in line)
    assert "until you are satisfied" in follow and "time and space complexity" in follow
    assert "never state the answer, the pattern or the key observation" in follow
    assert "about five minutes, move to wrap-up" not in follow
    assert "never say you are out of time or over time" in prompt


def test_ren_checks_before_calling_an_answer_wrong():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    assert "never ask for a recheck of something that is correct" in prompt
    assert "You're right, my mistake" in prompt


def test_feedback_never_blames_the_candidate_for_the_interviewers_mistake():
    from app.report.prompts import FEEDBACK_STYLE, REPORT_SYSTEM_PROMPT

    assert "The interviewer can be wrong too" in FEEDBACK_STYLE
    assert "The interviewer can be wrong too" in REPORT_SYSTEM_PROMPT


def test_follow_ups_leave_the_route_to_the_candidate():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    follow = next(line for line in prompt.splitlines() if line.startswith("- follow_up:") and "private notes" in line)
    assert '"What would you need to show?"' in follow
    assert "Do not offer a way to think about it" in follow


def test_feedback_counts_only_what_it_counted():
    from app.report.prompts import REPORT_SYSTEM_PROMPT

    assert "unless you counted them in the record" in REPORT_SYSTEM_PROMPT


def test_follow_up_bar_is_a_plain_argument_not_hedging():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    follow = next(line for line in prompt.splitlines() if line.startswith("- follow_up:") and "private notes" in line)
    assert "not a formal proof" in follow
    assert "Judge what they said, not how sure they sounded" in follow


def test_one_question_self_check():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    assert "count the things you are asking for, not the question marks" in prompt


def test_report_quotes_only_exact_words():
    from app.report.prompts import REPORT_SYSTEM_PROMPT

    assert "only words that appear exactly in the transcript" in REPORT_SYSTEM_PROMPT


def test_sim_repeat_check_ignores_drills():
    from sim.checks import REPEAT

    assert not REPEAT.search("Repeat until both halves come easily.")
    assert REPEAT.search("You asked me to repeat the question twice.")
    assert REPEAT.search("can you repeat that")


def test_follow_ups_continue_past_the_listed_ones():
    from app.interview.turn_context import build_turn_text

    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    follow = next(line for line in prompt.splitlines() if line.startswith("- follow_up:") and "private notes" in line)
    assert "keep going with follow-ups of your own" in follow
    assert "Only ask a follow-up whose answer you are sure of" in follow
    text = build_turn_text(_session_at("follow_up", 20, 8), "message", "hi", None)
    assert "continue with your own" in text and "do not wrap up yet" in text


def test_report_weighs_listed_follow_ups():
    from app.report.prompts import REPORT_SYSTEM_PROMPT

    assert "listed_follow_ups" in REPORT_SYSTEM_PROMPT and "are a bonus" in REPORT_SYSTEM_PROMPT


def test_tracker_cannot_end_the_follow_up_early():
    from app.call.interview_call import InterviewCall

    early = _session_at("follow_up", 18, 8)
    late = _session_at("follow_up", 43, 20)
    wrap = {"phase": "wrap_up", "interview_over": False}
    assert InterviewCall._too_early_to_wrap_up(early, wrap)
    assert not InterviewCall._too_early_to_wrap_up(late, wrap)  # near the end: wrap-up is right
    assert not InterviewCall._too_early_to_wrap_up(early, {"phase": "wrap_up", "interview_over": True})
    assert not InterviewCall._too_early_to_wrap_up(early, {"phase": "follow_up", "interview_over": False})


def test_follow_ups_carry_checked_answers():
    from app.problems import all_problems
    from app.report.record import interview_record  # noqa: F401  (listed_follow_ups use the same shape)

    for p in all_problems().values():
        assert all(f.question.strip() and f.answer.strip() for f in p.follow_ups)
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    assert "comes with a checked answer" in prompt and "never read the answer out" in prompt
    assert _problem().follow_ups[0].answer in prompt


def test_sim_quiet_check_lets_ren_answer_a_finished_trace():
    from sim.checks import DONE

    assert DONE.search("ok, i think that's the code. so for prices 7, 1, 5, 3, 6, 4, min starts at 7")
    assert DONE.search("let me trace it on the example")
    assert not DONE.search("okay so here i update the minimum")
    assert not DONE.search("hmm okay that loop")


def test_four_rules_come_first_and_cover_the_old_patches():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    rules = prompt.index("# Four rules behind every reply")
    assert rules < prompt.index("# Interview phases")
    for rule in ("1. Know before you speak.", "2. Say only what is true and on the record.",
                 "3. One reaction, one question.", "4. The candidate does the work."):
        assert rule in prompt
    # What earlier fixes added, now as part of the rules:
    assert "assume you may be the one who slipped" in prompt and "Let me check that" in prompt  # 1
    assert "yourself included" in prompt and "never invent a mistake of your own" in prompt  # 2
    assert "Never make a sweeping claim" in prompt  # 2
    assert 'Not: "Walk me through it on one, two, and tell me the complexity."' in prompt  # 3
    assert "count the things you are asking for, not the question marks" in prompt  # 3
    assert "never show them the result" in prompt  # 4
    assert "Never answer your own question" in prompt  # 3
    assert "Do not comment on details they did not raise" in prompt  # 4


def test_debrief_keeps_rules_1_to_3_but_teaches():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    assert "rule 4, staying neutral) no longer apply: now you teach" in prompt
    assert "rules 1 to 3 still apply" in prompt


def test_ren_thinks_only_where_she_judges():
    from app.interview.reasoning import ren_reasoning

    m = "claude-sonnet-5-5"
    for phase in ("approach", "code", "dry_run", "follow_up", "debrief"):
        assert ren_reasoning(m, phase) == {"thinking": {"type": "adaptive"}, "effort": "medium"}
    for phase in ("intro", "clarify", "wrap_up"):
        assert ren_reasoning(m, phase)["thinking"] == {"type": "between_tools"}
    assert ren_reasoning("claude-opus-5-5", "follow_up") == {}



def test_feedback_describes_what_happened_exactly():
    from app.report.prompts import FEEDBACK_STYLE, REPORT_SYSTEM_PROMPT

    for text in (FEEDBACK_STYLE, REPORT_SYSTEM_PROMPT):
        assert "Describe what happened exactly as the record shows" in text
        assert "never move credit between them and the interviewer" in text


def test_ren_never_mentions_her_notes():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    rule4 = prompt[prompt.index("4. The candidate does the work."):prompt.index("# Your goal")]
    assert "never mention them, quote them" in rule4


def test_quiet_while_unsure_they_are_done():
    from sim.checks import DONE

    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    assert "If you are not sure whether they are finished" in prompt and "in any later phase" in prompt
    assert not DONE.search("hmm okay that loop looks right, min price first")
    assert DONE.search("sorry, something just came up and i need to stop now")
    assert DONE.search("can you take a look at my code")


def test_a_reply_without_a_marker_is_still_spoken():
    import asyncio
    from types import SimpleNamespace

    from pipecat.frames.frames import LLMMarkerResponseFrame, TTSSpeakFrame
    from pipecat.processors.frame_processor import FrameDirection

    from app.call.processors import ReplyLogger

    def pushed(marker, talking=False):
        logger = ReplyLogger(SimpleNamespace(sid="t", candidate_talking=talking, bot_speaking=False))
        out = []

        async def push(frame, direction=FrameDirection.DOWNSTREAM):
            out.append(frame)

        logger.push_frame = push
        frame = LLMMarkerResponseFrame(raw="I won't confirm it. Try two, four, one?", marker=marker, kind=None)
        asyncio.run(logger.process_frame(frame, FrameDirection.DOWNSTREAM))
        return [f.text for f in out if isinstance(f, TTSSpeakFrame)]

    assert pushed(None) == ["I won't confirm it. Try two, four, one?"]
    assert pushed("[ok]") == []
    assert pushed(None, talking=True) == []


def test_any_correct_answer_is_accepted():
    prompt = interviewer_system_prompt(_problem(), 45, "cpp", THINK)
    assert "The checked answer is one correct answer, not the only one" in prompt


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


def test_feedback_never_counts_one_question_per_turn_against_them():
    from app.report.prompts import REPORT_SYSTEM_PROMPT

    assert "answering only what was asked is never a gap" in REPORT_SYSTEM_PROMPT


def test_unfinished_code_gets_not_enough():
    from app.report.prompts import REPORT_SYSTEM_PROMPT

    assert "before they said their code was finished" in REPORT_SYSTEM_PROMPT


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
