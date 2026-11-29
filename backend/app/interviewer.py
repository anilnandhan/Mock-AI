"""What Ren is told on each turn: the time, the phase, the candidate's code and words.

The live call (voice.py) adds this block to each new candidate message just
before it reaches the model. Earlier messages are never edited, so the
conversation stays append-only and prompt caching keeps working.
"""

from typing import Literal

from .config import settings
from .models import InterviewSession, utcnow
from .prompts import PHASE_TARGET_MINUTES

# message: the candidate spoke. typed: they typed in the chat. The rest are events.
TurnEvent = Literal["start", "reconnected", "message", "typed", "silence", "time_up", "end_early"]

TURN_CONTEXT_TAG = "<turn_context>"


def fmt_mmss(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def elapsed_seconds(session: InterviewSession) -> int:
    return max(0, int((utcnow() - session.started_at).total_seconds()))


def build_turn_text(
    session: InterviewSession,
    event: TurnEvent,
    text: str,
    code: str | None,
    force_code: bool = False,
) -> str:
    """The text Ren gets for this turn. Pure function, easy to test.

    The code is included only when it changed since it was last sent, unless
    force_code (after a reconnect, when the conversation was rebuilt without it).
    """
    elapsed = elapsed_seconds(session)
    total = settings.interview_minutes * 60
    phase_secs = max(0, int((utcnow() - session.phase_started_at).total_seconds()))
    target = PHASE_TARGET_MINUTES.get(session.phase, 5) * 60

    lines = [
        TURN_CONTEXT_TAG,
        f"event: {event}",
        f"elapsed: {fmt_mmss(elapsed)} of {fmt_mmss(total)}",
        f"current phase: {session.phase} (running {fmt_mmss(phase_secs)}, target {fmt_mmss(target)})",
    ]
    if session.phase not in ("intro", "wrap_up") and phase_secs > target + 60:
        lines.append(f"note: The {session.phase} phase is over time. Steer the candidate forward.")
    if event != "time_up" and total - elapsed <= 5 * 60 and session.phase not in ("follow_up", "wrap_up"):
        lines.append("note: Less than 5 minutes left. Start moving toward wrap-up.")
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
        lines.append(f"(The candidate has been silent and not typing for {text or 'a while'}.)")
    elif event == "time_up":
        lines.append("(Time is up.)")
    elif event == "end_early":
        lines.append("(The candidate asked to end the interview now.)")
    return "\n".join(lines)
