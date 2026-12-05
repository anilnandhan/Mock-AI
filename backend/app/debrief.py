"""The mentor debrief: Ren talks the candidate through their feedback right after the interview.

When the interview is over the candidate chooses: talk it through with Ren, or read
the written report. If they choose to talk, Ren opens with a fixed line at once
("congratulations on finishing the mock..."). A quick model call has already been
reading the whole interview to pick what they did well, what to improve, and a few
suggestions. Ren then gives that feedback in three short parts, one after another,
and the candidate can jump in at any point; after answering, she carries on with the
next part. Once the feedback is done it is an open conversation until she closes it.

After each of Ren's replies in the open part, a tiny check tells whether she closed
the conversation, and the call then hangs up.
"""

import json
import logging
import time

from .config import settings
from .models import InterviewSession, Message
from .problems import Problem
from .providers.anthropic_provider import get_client
from .report import interview_record

log = logging.getLogger("app.debrief")

# Ren's first debrief line, spoken the moment the debrief starts (no model wait).
OPENING = (
    "First of all, congratulations on finishing the mock. That's real practice, and it counts. "
    "I'll walk you through your feedback now: what you did well, what to work on, and a few suggestions. "
    "Jump in any time if you want to ask something."
)

ASSESS_SYSTEM_PROMPT = """You are an experienced engineering interviewer preparing to give a candidate spoken feedback right after their mock coding interview. From the interview record, pick what will help them most in their next real interview.

What interviewers judge most is the approach and how the candidate communicates it: clarifying, explaining the idea and complexity before coding, thinking aloud, and testing their own code.

Be specific and fair, and ground every point in a moment from the transcript with its time (mm:ss). Speech was transcribed automatically, so ignore small transcription errors. The code was never run; only call it wrong if you traced a concrete failing input.

Write each field as short plain sentences Ren can say aloud: no markdown, no code, complexity in words ("O of n")."""

_POINT = {
    "type": "object",
    "properties": {
        "time": {"type": "string", "description": "mm:ss of the moment"},
        "what": {"type": "string", "description": "One or two spoken sentences."},
    },
    "required": ["time", "what"],
    "additionalProperties": False,
}

ASSESS_SCHEMA = {
    "type": "object",
    "properties": {
        "overall": {"type": "string", "description": "One honest sentence on how the interview went."},
        "did_well": {"type": "array", "description": "Two or three real strengths, most important first.", "items": _POINT},
        "improve": {
            "type": "array",
            "description": "One or two things that would most improve their next interview, each with a concrete tip.",
            "items": _POINT,
        },
        "suggestions": {
            "type": "array",
            "description": "Two or three concrete actions before the next mock: habits, and one or two well-known practice problems with the same pattern.",
            "items": {"type": "string"},
        },
        "intended_approach": {
            "type": "string",
            "description": "The optimal approach in two or three spoken sentences, with its complexity, for if they ask.",
        },
    },
    "required": ["overall", "did_well", "improve", "suggestions", "intended_approach"],
    "additionalProperties": False,
}

# The feedback Ren gives, in order, before the conversation opens up.
FEEDBACK_PARTS = ("did_well", "improve", "suggestions")

_PART_TEXT = {
    "did_well": "what they did well. Give the strengths from your notes, pointing to the actual moments",
    "improve": "what to improve. Give the points from your notes with a concrete tip for each, pointing to the actual moments",
    "suggestions": "suggestions for before the next mock, from your notes. End by asking what questions they have",
}


CLOSED_SCHEMA = {
    "type": "object",
    "properties": {"closed": {"type": "boolean"}},
    "required": ["closed"],
    "additionalProperties": False,
}

CLOSED_PROMPT = """Ren is mentoring a candidate after a mock interview. You get Ren's latest reply. Answer closed=true only if this reply ends the conversation: she says goodbye, wishes them luck and signs off, or tells them to go to their report. A reply that asks a question, offers more help, or keeps discussing is closed=false."""


def notes_text(notes: dict) -> str:
    """The private notes as Ren reads them in her conversation."""
    lines = [
        "(Private debrief notes, prepared from the full interview record. Use them in the feedback; "
        "do not read them out word for word.)",
        f"How it went: {notes['overall']}",
        "Did well:",
        *[f"- at {p['time']}: {p['what']}" for p in notes["did_well"]],
        "To improve:",
        *[f"- at {p['time']}: {p['what']}" for p in notes["improve"]],
        "Suggestions:",
        *[f"- {x}" for x in notes["suggestions"]],
        f"Intended approach, if they ask: {notes['intended_approach']}",
    ]
    return "\n".join(lines)


def feedback_text(part: str, resumed: bool = False) -> str:
    """Ren's private cue for one part of the feedback."""
    n = FEEDBACK_PARTS.index(part) + 1
    text = f"(Feedback, part {n} of {len(FEEDBACK_PARTS)}: {_PART_TEXT[part]}.)"
    if resumed:
        text += (
            " (They cut you off during this part. Answer what they said in a sentence or two, then finish this "
            "part in the same reply without repeating what they already heard.)"
        )
    else:
        text += " (If they just asked something, answer it in a sentence or two first.)"
    return text


async def _json_call(model: str, system: str, user: str, schema: dict, effort: str, max_tokens: int) -> dict:
    async with get_client().beta.messages.stream(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    ) as stream:
        final = await stream.get_final_message()
    u = final.usage
    log.info("%s: tokens(in=%s cache_read=%s out=%s)", model, u.input_tokens, getattr(u, "cache_read_input_tokens", None), u.output_tokens)
    return json.loads(next((b.text for b in final.content if b.type == "text"), ""))


async def assess(session: InterviewSession, problem: Problem, rows: list[Message]) -> dict | None:
    """One strength, one thing to work on (with a tip), and the intended approach; None on failure."""
    started = time.monotonic()
    user = interview_record(session, problem, rows) + "\n\nPrepare your notes for the debrief."
    try:
        notes = await _json_call(settings.debrief_model, ASSESS_SYSTEM_PROMPT, user, ASSESS_SCHEMA, "low", 4000)
    except Exception:  # noqa: BLE001 - Ren can still hold the debrief without notes
        log.exception("debrief notes failed")
        return None
    log.info("debrief notes ready in %.1fs", time.monotonic() - started)
    return notes


async def closed(ren_text: str) -> bool:
    """Did this reply of Ren's end the debrief?"""
    try:
        reply = await _json_call(settings.tracker_model, CLOSED_PROMPT, f"Ren's reply:\n{ren_text}", CLOSED_SCHEMA, "low", 200)
    except Exception:  # noqa: BLE001 - the candidate can still press Finish
        log.exception("debrief close check failed")
        return False
    return bool(reply.get("closed"))

