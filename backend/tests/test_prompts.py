"""The prompt standard (docs/PRODUCTION_PLAN.md, section 8).

These tests check structure, not wording: each shared principle is defined once and reaches
every prompt that needs it, phase guidance arrives when a phase starts, the debrief's
instructions arrive when it starts, the report writes evidence before its verdict, and every
prompt stays within its word budget. Behaviour itself is measured by the simulator.
"""

import re

import pytest

from app import principles
from app.call.turns import THINK
from app.feedback import ENDED_EARLY, FEEDBACK_SHAPE, FEEDBACK_STYLE, JUDGING_CODE, JUDGING_FOLLOW_UPS, MENTOR_STANCE
from app.interview.debrief import CLOSED_PROMPT, CORRECTIONS_PROMPT
from app.interview.prompts import PHASE_GUIDE, PHASES, debrief_guide, interviewer_system_prompt, phase_guide
from app.interview.tracker import tracker_system_prompt
from app.interview.turn_context import build_turn_text, debrief_start_text
from app.models import InterviewSession
from app.problems import all_problems, get_problem
from app.prompting import DATA, OUTPUT, PRINCIPLES, Section, build_prompt
from app.report.prompts import FACT_CHECK_PROMPT, REPORT_AREAS, REPORT_SCHEMA, REPORT_SYSTEM_PROMPT, SCORE_ANCHORS
from app.report.score import WEIGHTS, overall_score
from tests.test_api import client, new_session  # noqa: F401  (fixture)

# Word budgets. A fix that would go over one has to make room by tightening something else.
BUDGET_REN_INSTRUCTIONS = 1400  # Ren's system prompt, without the problem and her notes
BUDGET_PHASE_GUIDE = 300  # one phase plus the next
BUDGET_DEBRIEF_GUIDE = 1800  # sent once, when the debrief starts; carries the shared feedback and code rules
BUDGET_REPORT = 2000  # the report's system prompt


def _problem():
    return get_problem("best-time-to-buy-sell-stock")


def _ren(quiet=THINK):
    return interviewer_system_prompt(_problem(), 45, "cpp", quiet)


def _instructions(prompt: str) -> str:
    """Ren's instructions: her system prompt without the problem and her notes."""
    return prompt[: prompt.index("# Problem shown to the candidate")]


def _words(text: str) -> int:
    return len(text.split())


# ---- shared principles, defined once ------------------------------------------------------


def test_each_principle_reaches_every_prompt_that_needs_it():
    ren, tracker = _ren(), tracker_system_prompt(_problem())
    assert principles.HINT in ren and principles.HINT in tracker  # one definition of a hint
    assert principles.CORRECT in ren and principles.CORRECT in JUDGING_CODE  # any correct approach counts
    for text in (principles.ON_THE_RECORD, principles.ONE_THING, principles.INTERVIEWER_CAN_BE_WRONG,
                 principles.SPEECH, principles.NO_TIMES):
        assert text in FEEDBACK_STYLE


def test_report_and_debrief_share_one_way_of_giving_feedback():
    """The candidate must never hear one thing from Ren and read another in the report."""
    for block in (MENTOR_STANCE, FEEDBACK_SHAPE, FEEDBACK_STYLE, JUDGING_CODE, ENDED_EARLY):
        assert block in REPORT_SYSTEM_PROMPT and block in debrief_guide()
    assert JUDGING_FOLLOW_UPS in REPORT_SYSTEM_PROMPT  # the debrief checks follow-ups against its notes


def test_every_prompt_follows_the_standard_structure():
    """Role first, then principles, guidance, output and data; the builder refuses any other order."""
    with pytest.raises(ValueError):
        build_prompt("role", Section(OUTPUT, "a", "x"), Section(PRINCIPLES, "b", "y"))
    with pytest.raises(ValueError):
        build_prompt(" ", Section(DATA, "a", "x"))
    prompts = {
        "report": (REPORT_SYSTEM_PROMPT, ["How to give feedback", "Judging the code", "Ratings", "What to write", "The record"]),
        "debrief": (debrief_guide(), ["Principles", "The conversation", "When they disagree", "How you speak", "Your notes"]),
        "fact check": (FACT_CHECK_PROMPT, ["What to check", "What to return", "Input"]),
        "close check": (CLOSED_PROMPT, ["What to answer", "Input"]),
        "corrections": (CORRECTIONS_PROMPT, ["What to list", "Input"]),
        "tracker": (tracker_system_prompt(_problem()), ["Phases, in order", "What to report", "Problem"]),
    }
    for name, (text, headings) in prompts.items():
        assert not text.startswith("#"), f"{name} starts with its role"
        positions = [text.index(f"# {h}") for h in headings]
        assert positions == sorted(positions), name


def test_feedback_is_not_a_hiring_decision():
    text = (REPORT_SYSTEM_PROMPT + debrief_guide()).lower()
    assert "verdict" not in REPORT_SCHEMA["properties"] and "never say hire, no hire, pass or fail" in text
    assert "lean_hire" not in text and "lean hire" not in text


def test_hints_count_in_every_phase_including_follow_ups():
    assert "follow-ups included" in principles.HINT
    assert "In follow-ups, use the same three strengths" in _ren()
    assert "In follow-ups, use the same three strengths" in tracker_system_prompt(_problem())


def test_no_problem_specific_examples_in_the_instructions():
    """Examples in the instructions are generic: none comes from one problem and reaches the others."""
    text = _instructions(_ren()).lower() + phase_guide("follow_up").lower() + debrief_guide().lower()
    for p in all_problems().values():  # titles, not their words: "missing" or "product" are ordinary words
        assert p.title.lower() not in text, f"{p.title!r} is named in the generic instructions"
    for word in ("trades", "stock", "profit"):
        assert word not in text


# ---- Ren: a short system prompt, phase guidance when a phase starts ------------------------


def test_ren_system_prompt_order():
    prompt = _ren()
    order = ["# How your words are delivered", "# Four principles behind every reply", "# Hints",
             "# While they write in the editor", "# Your notes", "# Each turn",
             "# Problem shown to the candidate", "# Private notes"]
    positions = [prompt.index(h) for h in order]
    assert positions == sorted(positions)
    for rule in ("1. Know before you speak.", "2. Say only what is true and on the record.",
                 "3. One reaction, one question.", "4. The candidate does the work."):
        assert rule in prompt


def test_phase_and_debrief_guidance_stay_out_of_the_system_prompt():
    prompt = _ren()
    for text in PHASE_GUIDE.values():
        assert text not in prompt
    assert "take off the interviewer hat" not in prompt and FEEDBACK_STYLE not in prompt


def test_quiet_while_they_write_in_any_phase():
    assert f"reply with only {THINK} and no words" in _ren()
    assert "Mm-hm" in _ren(quiet=None)  # without turn markers, a short acknowledgement


def test_phase_guide_brings_this_phase_and_the_next():
    for phase, nxt in zip(PHASES, PHASES[1:]):
        guide = phase_guide(phase)
        assert f"\n{phase}: " in guide and f"next, {nxt}: " in guide and "one thing per turn" in guide
    assert "next," not in phase_guide("wrap_up")
    assert phase_guide("debrief") == ""


def test_wrap_up_never_promises_feedback_that_is_switched_off(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "feedback_enabled", False)
    off = phase_guide("wrap_up")
    assert "form" in off and "go through it properly" not in off
    assert "form" in phase_guide("follow_up")  # the next phase's guidance says the same
    monkeypatch.setattr(settings, "feedback_enabled", True)
    assert "go through it properly together" in phase_guide("wrap_up")


def test_follow_ups_that_change_the_setting_start_with_an_example():
    guide = phase_guide("follow_up")
    assert "tiny example" in guide and "step by step rather than rewording" in guide
    assert "state a tiny example yourself" in guide and "ask only how they would handle it" in guide


def test_follow_ups_stay_few_deep_and_leave_the_work_to_them():
    # Sim runs: six to ten shallow variations, "last question" followed by more, and key ideas
    # handed over ("two states is the idea"), with variations of her own that were wrong.
    guide = PHASE_GUIDE["follow_up"]
    assert "Two or three explored fully" in guide and "never call one the last" in guide
    assert "Principle 4 holds here too" in guide and "worked out its answer" in guide


def test_ren_stays_neutral_and_says_it_is_practice(monkeypatch):
    from app.config import settings

    assert "give no verdict on the interview so far" in _ren()  # "how am I doing?" mid-interview
    monkeypatch.setattr(settings, "feedback_enabled", False)
    wrap = phase_guide("wrap_up")
    assert "without judging how they did" in wrap and "no hiring decision" in wrap
    assert "always mention the short form" in wrap  # in the goodbye, not only when asked


def test_follow_ups_never_drift_into_the_goodbye():
    # A sim run: Ren kept asking "any questions for me?" from minute 21 and said goodbye at 28 of 45.
    guide = PHASE_GUIDE["follow_up"]
    assert "until the turn context says to wrap up" in guide.lower()
    assert "do not invite their questions" in guide and "say goodbye" in guide


def test_guidance_is_sent_once_per_phase_and_again_after_a_rejoin(client):  # noqa: F811
    from app.call import interview_call as voice

    sid = new_session(client)
    call = voice.InterviewCall(sid, _problem(), connection=None)
    first = call._turn_text("start", "")
    assert "<phase_guide>" in first and PHASE_GUIDE["intro"] in first
    assert "<phase_guide>" not in call._turn_text("message", "can the array be empty")

    call.record.set_phase("approach")
    moved = call._turn_text("message", "I would use a nested loop")
    assert PHASE_GUIDE["approach"] in moved and PHASE_GUIDE["code"] in moved  # this phase and the next
    assert "<phase_guide>" not in call._turn_text("message", "that's O of n squared")

    rejoined = voice.InterviewCall(sid, _problem(), connection=None)  # the call is rebuilt on a rejoin
    assert PHASE_GUIDE["approach"] in rejoined._turn_text("reconnected", "")


def test_debrief_guidance_arrives_when_the_debrief_starts():
    text = debrief_start_text()
    assert "<debrief_guide>" in text and debrief_guide() in text
    assert "principles 1 to 3 still apply" in debrief_guide()


def test_events_carry_their_own_instructions():
    session = InterviewSession(problem_id="x", phase="code")
    silence = build_turn_text(session, "silence", "90 seconds", None)
    assert "status question" in silence and "never a reason for a hint" in silence
    assert "end the interview" in build_turn_text(session, "time_up", "", None)
    assert "end the interview" in build_turn_text(session, "end_early", "", None)


# ---- report: evidence before judgement, an anchored scale, a score worked out in code ------


def test_report_writes_evidence_before_judgement():
    order = REPORT_SCHEMA["required"]
    assert list(REPORT_SCHEMA["properties"]) == order  # the model writes fields in this order
    assert order.index("went_well") < order.index("to_improve") < order.index("ratings") < order.index("score_driver")
    assert order.index("ratings") < order.index("summary")
    for field in ("went_well", "to_improve"):
        point = REPORT_SCHEMA["properties"][field]["items"]
        assert list(point["properties"])[0] == "evidence" and point["required"] == list(point["properties"])
    assert "stronger" in REPORT_SCHEMA["properties"]["to_improve"]["items"]["properties"]
    assert "stronger" not in REPORT_SCHEMA["properties"]["went_well"]["items"]["properties"]


def test_score_out_of_ten_from_the_ratings():
    def all_areas(n):
        return [{"area": a, "score": n, "reason": ""} for a in REPORT_AREAS]

    assert sorted(WEIGHTS) == sorted(REPORT_AREAS) and sum(WEIGHTS.values()) == 100
    assert overall_score({"code_finished": True, "ratings": all_areas(5)}) == 10
    assert overall_score({"code_finished": True, "ratings": all_areas(3)}) == 6
    # areas the interview never reached are left out, not counted as low
    ratings = all_areas(4)
    ratings[[r["area"] for r in ratings].index("follow_up")]["score"] = 0
    assert overall_score({"code_finished": True, "ratings": ratings}) == 8
    assert overall_score({"code_finished": False, "ratings": all_areas(5)}) is None  # too short to score
    assert overall_score({"code_finished": True, "ratings": all_areas(0)}) is None
    mixed = [{"area": "problem_solving", "score": 4, "reason": ""}, {"area": "coding", "score": 3, "reason": ""}]
    assert overall_score({"code_finished": True, "ratings": mixed}) == 7  # (30*0.8 + 25*0.6) / 55 = 7.09, to the half


def test_every_area_has_an_anchored_scale():
    for area in REPORT_AREAS:
        line = next(line for line in SCORE_ANCHORS.splitlines() if line.startswith(f"- {area}:"))
        for score in "54321":
            assert re.search(rf"\b{score} ", line), f"{area} has no anchor for {score}"
    assert SCORE_ANCHORS in REPORT_SYSTEM_PROMPT


def test_unfinished_code_gets_no_score():
    assert "code_finished" in REPORT_SYSTEM_PROMPT and "before they said their code was finished" in ENDED_EARLY


# ---- word budgets ---------------------------------------------------------------------------


def test_prompts_stay_within_their_word_budgets(monkeypatch):
    from app.config import settings

    for p in all_problems().values():
        assert _words(_instructions(interviewer_system_prompt(p, 45, "cpp", THINK))) <= BUDGET_REN_INSTRUCTIONS
    for feedback in (True, False):  # the wrap-up guidance differs when feedback is off
        monkeypatch.setattr(settings, "feedback_enabled", feedback)
        for phase in PHASES:
            assert _words(phase_guide(phase)) <= BUDGET_PHASE_GUIDE, (phase, feedback)
    assert _words(debrief_guide()) <= BUDGET_DEBRIEF_GUIDE
    assert _words(REPORT_SYSTEM_PROMPT) <= BUDGET_REPORT


# ---- follow-ups: chosen from the conversation, the bank is context --------------------------


def test_every_follow_up_is_tagged_and_the_bank_shows_the_tags():
    for p in all_problems().values():
        for f in p.follow_ups:
            assert f.difficulty in ("easier", "same", "harder") and f.probes and f.answer.strip()
    notes = _ren()[_ren().index("# Private notes"):]
    f = _problem().follow_ups[0]
    assert f"[{f.difficulty}, {f.probes}] Q: {f.question}" in notes and f.answer in notes


def test_follow_ups_follow_the_conversation_not_a_list():
    guide = PHASE_GUIDE["follow_up"]
    assert "where they hesitated" in guide and "no list to cover" in guide
    assert "go harder" in guide and "easier angle" in guide  # difficulty adapts both ways
    assert "why their solution works and one change" in guide  # the light coverage goal
    assert "follow-up bank" in REPORT_SYSTEM_PROMPT and "not how many questions they covered" in REPORT_SYSTEM_PROMPT
