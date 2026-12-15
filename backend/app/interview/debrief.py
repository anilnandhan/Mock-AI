"""The debrief: Ren, now the candidate's mentor, walks them through their feedback.

When the interview is over the candidate chooses: talk it through with Ren, or read
the written report. Either way the report (report/generate.py) is already being written: it
starts when the interview reaches its wrap-up, and it is both the written report and Ren's
private notes, so the two always agree.

If they choose to talk, Ren opens with a fixed line at once (no model wait): she takes off
the interviewer hat and says she will walk them through how it went. When the report is
ready it reaches her as a note, and she leads from there (debrief_guide in
interview/prompts.py): how it went, what went well, what to improve, the next step. The
candidate can interrupt at any point; she answers, then picks up where she left off.

After each of Ren's replies, a tiny check tells whether she closed the conversation,
and the call then hangs up.
"""

import asyncio
import json
import logging

from .. import usage
from ..config import settings
from ..prompting import DATA, OUTPUT, Section, build_prompt
from ..providers.anthropic_provider import get_client

log = logging.getLogger("app.debrief")

# Ren's first debrief line, spoken the moment the debrief starts (no model wait).
OPENING = (
    "Okay, that's the interview done. I'm taking the interviewer hat off now, so this part is just you and me. "
    "Let me walk you through how it went, and jump in any time you want to ask something."
)

# Ren's notes while the report is still being written (debrief_guide says what to do meanwhile).
NOT_READY = "<assessment>not ready yet</assessment>"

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

CLOSED_PROMPT = build_prompt(
    "Ren is walking a candidate through the feedback on their mock interview, as their mentor. You decide whether "
    "her latest reply ends the conversation, so the call can hang up.",
    Section(
        OUTPUT,
        "What to answer",
        "closed=true only if this reply ends the conversation: she says goodbye, wishes them luck and signs off, or "
        "tells them to go to their report. A reply that asks a question, offers more help, or keeps discussing is "
        "closed=false.",
    ),
    Section(DATA, "Input", "<reply>: Ren's latest reply."),
)


CORRECTIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "corrections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "point": {"type": "string", "description": "What the written report said, in a few words."},
                    "correction": {"type": "string", "description": "What is actually true, one sentence to the candidate, no times."},
                },
                "required": ["point", "correction"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["corrections"],
    "additionalProperties": False,
}

CORRECTIONS_PROMPT = build_prompt(
    "You compare a mentor's written feedback on a mock interview with the spoken debrief that followed it, so the "
    "written report can show the points the mentor, Ren, took back when they talked.",
    Section(
        OUTPUT,
        "What to list",
        "In the debrief the candidate may have disputed points. List only the points where Ren agreed that her "
        "feedback was wrong or changed her read. Leave out points she defended, points nobody disputed, and new "
        "advice. Usually the list is empty.",
    ),
    Section(DATA, "Input", "<assessment>: the written feedback. <debrief>: what was said in the debrief, in order."),
)


CORRECTIONS_TRIES = 3


async def corrections(assessment_text: str, debrief_text: str) -> list[dict]:
    """The assessment points Ren took back in the debrief (empty if none, or if every try failed).

    It runs in the background after the call, so a dropped connection is worth a retry:
    giving up would quietly leave a point in the report that Ren took back.
    """
    for attempt in range(CORRECTIONS_TRIES):
        try:
            reply = await _json_call(
                "debrief_corrections", settings.tracker_model, CORRECTIONS_PROMPT,
                f"{assessment_text}\n\n<debrief>\n{debrief_text}\n</debrief>",
                CORRECTIONS_SCHEMA, "medium", 2000,
            )
            return list(reply.get("corrections") or [])
        except Exception:  # noqa: BLE001 - the report stays as it was
            if attempt == CORRECTIONS_TRIES - 1:
                log.exception("debrief corrections check failed after %d tries", CORRECTIONS_TRIES)
                return []
            log.warning("debrief corrections check failed (try %d); retrying", attempt + 1, exc_info=True)
            await asyncio.sleep(2 ** attempt)
    return []


def _score_words(score: float | None) -> str:
    if score is None:
        return "no score: the interview stopped before their code was finished"
    return f"{score:g} out of 10"


def notes_text(report: dict, code_history: str = "") -> str:
    """The report as Ren reads it in the debrief: data only, in <assessment> tags.

    How to use it is in debrief_guide; here is only what it says, with the evidence behind each
    point and how the code changed after they called it finished, for when they dispute a point.
    """
    if "went_well" not in report:  # a report in an older format (a debrief rejoined across the change)
        return f"<assessment>\n{json.dumps(report, indent=1)}\n</assessment>"
    lines = [
        "<assessment>",
        f"Score: {_score_words(report.get('score'))}",
    ]
    if report.get("score_driver"):
        lines.append(f"What would raise the score most: {report['score_driver']}")
    lines.append(f"How it came across: {report['summary']}")
    lines.append("Went well:")
    for p in report["went_well"]:
        lines.append(f"- {p['when']}: {p['what']} Your read: {p['read']} (evidence: {p['evidence']})")
    lines.append("To improve, most important first:")
    for p in report["to_improve"]:
        lines.append(
            f"- {p['when']}: {p['what']} Your read: {p['read']} A stronger answer: {p['stronger']} "
            f"(evidence: {p['evidence']})"
        )
    ratings = "; ".join(
        f"{AREA_WORDS.get(r['area'], r['area'])} " + (f"{r['score']} ({r['reason']})" if r["score"] else f"not reached ({r['reason']})")
        for r in report["ratings"]
    )
    lines.append(f"Area ratings out of 5, behind the score: {ratings}")
    lines.append("Next steps, most important first:")
    lines += [f"- {s['title']}: {s['why']} Drill: {s['drill']}" for s in report["next_steps"]]
    lines.append(f"How to solve it: {report['intended_approach']}")
    if code_history:
        lines.append("How the code changed after they said it was finished:")
        lines.append(code_history)
    lines.append("</assessment>")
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
        reply = await _json_call("debrief_close", settings.tracker_model, CLOSED_PROMPT, f"<reply>\n{ren_text}\n</reply>", CLOSED_SCHEMA, "low", 200)
    except Exception:  # noqa: BLE001 - the candidate can still press Finish
        log.exception("debrief close check failed")
        return False
    return bool(reply.get("closed"))
