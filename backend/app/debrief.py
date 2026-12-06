"""The debrief: Ren, now the candidate's mentor, talks the interview through with them.

When the interview is over the candidate chooses: talk it through with Ren, or read
the written report. Either way the assessment (report.py) starts at the goodbye: one
review of the whole interview that is both the written report and Ren's private notes,
so the two always agree.

If they choose to talk, Ren opens with a fixed line at once (no model wait): she takes
off the interviewer hat and asks how they feel it went. The assessment reaches her as a
private note, and from there it is a conversation guided by her system prompt (prompts.py):
their own read first, her honest read, the moments that mattered, what they did well,
and the one thing to practise.

After each of Ren's replies, a tiny check tells whether she closed the conversation,
and the call then hangs up.
"""

import json
import logging

from . import usage
from .config import settings
from .prompts import SCORE_MAX
from .providers.anthropic_provider import get_client

log = logging.getLogger("app.debrief")

# Ren's first debrief line, spoken the moment the debrief starts (no model wait).
OPENING = (
    "Okay, that's the interview done. I'm taking the interviewer hat off now, so this part is just you and me. "
    "Before I say anything, how do you feel it went?"
)

# Told to Ren with a candidate's reply that arrives before the assessment is ready.
NOT_READY = (
    "(Your assessment of the interview is still being prepared. Respond to what they said in a sentence or two "
    "and ask what felt hardest. Do not assess the interview yet.)"
)

VERDICT_WORDS = {
    "no_hire": "no hire",
    "lean_no_hire": "lean no hire",
    "lean_hire": "lean hire",
    "hire": "hire",
    "not_enough": "not enough to judge (the interview stopped too early)",
}

AREA_WORDS = {
    "problem_solving": "problem solving",
    "coding": "coding",
    "testing": "testing",
    "follow_up": "follow-up reasoning",
    "communication": "communication",
    "clarifying": "clarifying",
}

CLOSED_SCHEMA = {
    "type": "object",
    "properties": {"closed": {"type": "boolean"}},
    "required": ["closed"],
    "additionalProperties": False,
}

CLOSED_PROMPT = """Ren is talking a candidate through their mock interview as their mentor. You get Ren's latest reply. Answer closed=true only if this reply ends the conversation: she says goodbye, wishes them luck and signs off, or tells them to go to their report. A reply that asks a question, offers more help, or keeps discussing is closed=false."""


def notes_text(assessment: dict) -> str:
    """The assessment as Ren reads it in her conversation."""
    if "moments" not in assessment:  # notes from before the shared assessment
        return "(Private debrief notes. Use them in the conversation; do not read them out.)\n" + json.dumps(assessment, indent=1)
    lines = [
        "(Your private assessment of the interview, written right after it. It is also their written report, so what "
        "you say must agree with it. Use it in the conversation; do not read it out.)",
        f"Verdict: {VERDICT_WORDS.get(assessment['verdict'], assessment['verdict'])}. {assessment['verdict_line']}",
        f"How it came across: {assessment['summary']}",
        "Moments that mattered:",
    ]
    for m in assessment["moments"]:
        line = f"- at {m['time']} ({m['kind']}): {m['what']} Your read: {m['read']}"
        if m.get("stronger"):
            line += f" A stronger answer: {m['stronger']}"
        lines.append(line)
    scores = "; ".join(
        f"{AREA_WORDS.get(s['area'], s['area'])} "
        + (f"{s['score']} ({s['reason']})" if s["score"] else f"not reached ({s['reason']})")
        for s in assessment["scores"]
    )
    lines.append(f"Scores out of {SCORE_MAX}: {scores}")
    lines.append("What to practise, most important first:")
    lines += [f"- {p['title']}: {p['why']} Drill: {p['drill']}" for p in assessment["practise"]]
    lines.append(f"Intended approach, if they ask: {assessment['intended_approach']}")
    return "\n".join(lines)


async def _json_call(source: str, model: str, system: str, user: str, schema: dict, effort: str, max_tokens: int) -> dict:
    async with get_client().beta.messages.stream(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    ) as stream:
        final = await stream.get_final_message()
    usage.record_message(source, final)
    u = final.usage
    log.info("%s: tokens(in=%s cache_read=%s out=%s)", model, u.input_tokens, getattr(u, "cache_read_input_tokens", None), u.output_tokens)
    return json.loads(next((b.text for b in final.content if b.type == "text"), ""))


async def closed(ren_text: str) -> bool:
    """Did this reply of Ren's end the debrief?"""
    try:
        reply = await _json_call("debrief_close", settings.tracker_model, CLOSED_PROMPT, f"Ren's reply:\n{ren_text}", CLOSED_SCHEMA, "low", 200)
    except Exception:  # noqa: BLE001 - the candidate can still press Finish
        log.exception("debrief close check failed")
        return False
    return bool(reply.get("closed"))
