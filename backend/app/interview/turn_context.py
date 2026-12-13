"""What Ren is told on each turn: the time, the phase, the candidate's code and words.

The live call (call/interview_call.py) adds this block to each new candidate message just
before it reaches the model. Earlier messages are never edited, so the
conversation stays append-only and prompt caching keeps working.
"""

from typing import Literal, NamedTuple

from .. import clock
from ..config import settings
from ..models import InterviewSession
from ..problems import Problem
from .prompts import PHASE_TARGET_MINUTES, WRAP_UP_RESERVE_MINUTES, debrief_guide

# message: the candidate spoke. typed: they typed in the chat. The rest are events.
TurnEvent = Literal[
    "start", "reconnected", "message", "typed", "silence", "idle", "time_up", "end_early",
    # After the interview, in the mentor debrief:
    "debrief_start", "debrief_end", "debrief_time_up", "debrief_idle",
]

# Events that end the interview (or the debrief): Ren's next reply is her goodbye.
CLOSING_EVENTS = ("time_up", "end_early", "idle", "debrief_end", "debrief_time_up", "debrief_idle")

TURN_CONTEXT_TAG = "<turn_context>"

# The least time between two hints, so the candidate has time to work with each one.
HINT_GAP_SECONDS = 120
# Phases where the main problem's hint ladder applies.
HINT_PHASES = ("clarify", "approach", "code", "dry_run")


class HintState(NamedTuple):
    """Hints Ren has given so far: (level, elapsed seconds) in order, and how many
    times the candidate has spoken or typed since the last one."""

    given: list[tuple[int, int]]
    tries_since_last: int


def hint_lines(hints: HintState, elapsed: int) -> list[str]:
    """What Ren is told about hints this turn: what she gave, and whether another is allowed."""
    if not hints.given:
        return [
            "hints given: none. If they are stuck, ask a guiding question first; "
            "a hint, if still needed after that, starts at level 1."
        ]
    done = ", ".join(f"level {level} at {fmt_mmss(at)}" for level, at in hints.given)
    top = max(level for level, _ in hints.given)
    ago = elapsed - hints.given[-1][1]
    lines = [f"hints given: {done} (last one {fmt_mmss(max(0, ago))} ago, candidate turns since: {hints.tries_since_last})"]
    if top >= 3:
        lines.append(
            "note: All hint levels are used. Give no more of the solution. Ask questions about their own "
            "ideas, and if they still cannot get it, let them code the best approach they have."
        )
    elif ago < HINT_GAP_SECONDS or hints.tries_since_last < 2:
        lines.append(
            "note: Too soon for another hint. Help them use the last one: ask a smaller guiding question "
            "about it, or ask them to try it on a tiny example. Reveal nothing new."
        )
    else:
        lines.append(
            f"note: If they have really tried since the last hint and are still stuck, you may give level "
            f"{top + 1}. Otherwise keep asking guiding questions."
        )
    return lines


def fmt_mmss(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def elapsed_seconds(session: InterviewSession) -> int:
    return max(0, int((clock.utcnow() - session.started_at).total_seconds()))


def build_turn_text(
    session: InterviewSession,
    event: TurnEvent,
    text: str,
    code: str | None,
    force_code: bool = False,
    hints: HintState | None = None,
    guide: str | None = None,
) -> str:
    """The text Ren gets for this turn. Pure function, easy to test.

    The code is included only when it changed since it was last sent, unless
    force_code (after a reconnect, when the conversation was rebuilt without it).
    guide is the phase guidance (prompts.phase_guide), sent when a phase starts.
    """
    if session.phase == "debrief":
        return _debrief_turn_text(event, text)
    elapsed = elapsed_seconds(session)
    total = settings.interview_minutes * 60
    phase_secs = max(0, int((clock.utcnow() - session.phase_started_at).total_seconds()))
    target = PHASE_TARGET_MINUTES.get(session.phase, 5) * 60

    lines = [
        TURN_CONTEXT_TAG,
        f"event: {event}",
        f"elapsed: {fmt_mmss(elapsed)} of {fmt_mmss(total)}",
        f"current phase: {session.phase} (running {fmt_mmss(phase_secs)}, target {fmt_mmss(target)})",
    ]
    if session.phase == "follow_up":
        # The follow-up has no target of its own: it uses the time left before wrap-up.
        left = total - elapsed - WRAP_UP_RESERVE_MINUTES * 60
        lines[-1] = f"current phase: follow_up (running {fmt_mmss(phase_secs)})"
        if left > 0:
            lines.append(
                f"time left for follow-ups: {fmt_mmss(left)}. Keep digging; there is no hurry. "
                "If the follow-ups in your notes are done, continue with your own (see the follow_up rules); do not wrap up yet."
            )
        else:
            lines.append(
                f"note: About {WRAP_UP_RESERVE_MINUTES} minutes of the interview are left. "
                "Finish the current point briefly and move to wrap-up."
            )
    elif session.phase not in ("intro", "wrap_up") and phase_secs > target + 60:
        lines.append(f"note: The {session.phase} phase is past its target. Steer the candidate forward (pacing only).")
    if event != "time_up" and total - elapsed <= 5 * 60 and session.phase not in ("follow_up", "wrap_up"):
        lines.append("note: Less than 5 minutes left. Start moving toward wrap-up.")
    if hints is not None and session.phase in HINT_PHASES:
        lines += hint_lines(hints, elapsed)
    if guide:
        lines.append(f"<phase_guide>\n{guide}\n</phase_guide>")
    lines.append("</turn_context>")

    if code is not None:
        if code == session.last_code_sent and not force_code:
            lines.append("<candidate_code>(unchanged since last turn)</candidate_code>")
        else:
            lines.append(f"<candidate_code>\n{code}\n</candidate_code>")

    if event == "message":
        lines.append(f"<candidate_said>\n{text.strip() or '(nothing audible)'}\n</candidate_said>")
    elif event == "typed":
        lines.append(f"<candidate_typed>\n{text.strip()}\n</candidate_typed>")
    elif event == "start":
        lines.append("(The candidate has joined. You greeted them with your opening line, the next message.)")
    elif event == "reconnected":
        lines.append(
            "(The candidate's connection dropped and they have rejoined. Welcome them back in one short "
            "sentence and continue from where you were.)"
        )
    elif event == "silence":
        lines.append(
            f"(The candidate has been silent and not typing for {text or 'a while'}. Check in with one short, neutral "
            "status question that fits the phase, such as \"How's it going?\" while they code, or \"Talk me through what "
            "you've tried so far\" while they work on the approach. Put no hint in it and do not offer one: silence "
            "alone is never a reason for a hint; decide only from their answer.)"
        )
    elif event == "idle":
        lines.append(
            f"(The candidate has not spoken, typed or changed their code for {text or 'a long time'}, and has not "
            "answered your check-ins. They have probably stepped away. Close the interview kindly in one or two "
            "sentences: say you are ending it here and they can start a new one any time.)"
        )
    elif event == "time_up":
        lines.append("(Time is up. Wrap up in one or two sentences and end the interview.)")
    elif event == "end_early":
        lines.append("(The candidate asked to end the interview now. Close politely and end the interview.)")
    return "\n".join(lines)


def _debrief_turn_text(event: TurnEvent, text: str) -> str:
    """The debrief has no clock, hints or code: just what was said, and closing notes."""
    lines = [TURN_CONTEXT_TAG, f"event: {event}", "current phase: debrief (the interview is over; you are their mentor now)", "</turn_context>"]
    if event == "message":
        lines.append(f"<candidate_said>\n{text.strip() or '(nothing audible)'}\n</candidate_said>")
    elif event == "typed":
        lines.append(f"<candidate_typed>\n{text.strip()}\n</candidate_typed>")
    elif event == "debrief_start":
        lines.append(
            "(The interview is over and the candidate chose to talk it through. From now on you are their mentor, "
            "not their interviewer. Your fixed opening line follows; your private assessment of the interview follows that.)"
        )
        lines.append(f"<debrief_guide>\n{debrief_guide()}\n</debrief_guide>")
    elif event == "reconnected":
        lines.append("(The candidate's connection dropped during the debrief and they have rejoined. Welcome them back in one short sentence and continue.)")
    elif event == "debrief_end":
        lines.append("(The candidate pressed Finish debrief. Say a warm goodbye in one or two sentences and wish them luck.)")
    elif event == "debrief_time_up":
        lines.append("(The debrief has run its time. Close it warmly in one or two sentences: one encouragement, then goodbye.)")
    elif event == "debrief_idle":
        lines.append("(The candidate has been quiet for a few minutes. Close the debrief kindly in one sentence.)")
    return "\n".join(lines)


def debrief_start_text() -> str:
    """What Ren is told as the debrief starts (her fixed opening line follows it)."""
    return build_turn_text(InterviewSession(problem_id="", phase="debrief"), "debrief_start", "", None)


def greeting(problem: Problem) -> list[str]:
    """Ren's opening line, spoken the moment the candidate joins. The short first part
    gets her voice going in well under a second; the rest is made while it plays."""
    return [
        "Hi, I'm Ren.",
        f"I'll be your interviewer today. The problem, {problem.title}, is on your screen. "
        "Take a moment to read it, and feel free to ask me anything you'd like to clarify.",
    ]
