"""Keeps the interview's records while Ren talks: phase, hints given, notes, and when it ends.

Ren (the voice model) only talks. After each of her replies, a small fast model reads
that exchange in the background and returns the interview state as JSON. This keeps
Ren's replies free of tool calls (which sometimes made her "answer" with only a tool
call, so the candidate heard nothing) and adds no waiting time to the conversation.
"""

import json
import logging
import time

from .. import principles, usage
from ..config import settings
from ..problems import Problem
from ..prompting import DATA, GUIDANCE, OUTPUT, Section, build_prompt
from ..providers.anthropic_provider import get_client
from .prompts import PHASE_TARGET_MINUTES, PHASES, STATE_SCHEMA

log = logging.getLogger("app.tracker")


def tracker_system_prompt(problem: Problem) -> str:
    """Fixed for the whole interview, so it is cached after the first call."""
    phases = "\n".join(f"- {p}: about {m} min" for p, m in PHASE_TARGET_MINUTES.items())
    hints = {
        "level_1_nudge": problem.hints[0],
        "level_2_direction": problem.hints[1],
        "level_3_near_solution": problem.hints[2],
    }
    return build_prompt(
        """You keep the records for a live mock coding interview. The interviewer, Ren, is talking with a candidate about one problem. After each of Ren's replies you get the latest exchange and report the interview state. You never talk to anyone.""",
        Section(GUIDANCE, "Phases, in order", f"""{phases}
- intro: Ren greets the candidate and introduces the problem.
- clarify: the candidate asks questions about the problem.
- approach: the candidate explains how they would solve it and its complexity.
- code: the candidate writes the code.
- dry_run: the candidate walks through their code on an example.
- follow_up: Ren asks a follow-up question about a variation.
- wrap_up: Ren thanks the candidate, answers their questions, and closes."""),
        Section(OUTPUT, "What to report", f"""- phase: the phase the interview is in after Ren's reply. Phases only move forward, normally one at a time. Move on when Ren moves on:
  - approach: Ren asks for their approach, or the candidate starts describing one.
  - code: only when Ren explicitly tells them to start writing code (for example "go ahead and code it"). Pushing them to improve the approach ("can you do better", "can you get below O of n squared"), guiding questions and worked examples all stay in approach.
  - dry_run: Ren asks them to walk through their finished code on an input.
  - follow_up: Ren asks a follow-up question about a variation.
  - wrap_up: only when Ren actually closes: she thanks them for their time, asks whether they have questions for her, or says goodbye, or time is up. A question about complexity, an edge case or another check is still follow_up, even if it sounds like a last check.
- hint_level_given: the hint level Ren gave in this reply, 0 if none. {principles.HINT} Repeating or rephrasing a hint already given is 0 too. Pick the level by how much Ren revealed: 1 points at what to think about, 2 gives the direction, 3 is nearly the idea; if it reveals more than a level, use the higher one. In follow-ups, use the same three strengths. The main problem's ladder, as an example of each level:
{json.dumps(hints, indent=2)}
- interview_over: true only if Ren's reply closes the interview (she says goodbye or thanks them for their time and ends).
- note: one short private observation useful for the final evaluation (what the candidate did well or badly in this exchange), or an empty string."""),
        Section(DATA, "Problem", f"{problem.title}: {problem.statement}"),
    )


async def track(
    problem: Problem,
    phase: str,
    elapsed: str,
    candidate: list[str],
    ren: str,
    recent: list[str] | None = None,
    hints: list[tuple[int, str]] | None = None,
) -> dict | None:
    """The interview state after Ren's latest reply, or None if the call failed.

    recent: the few exchanges before this one ("Candidate: ..." / "Ren: ..."), so a
    repeated hint or an idea the candidate already said is recognised.
    hints: hints already recorded, as (level, mm:ss).
    """
    said = "\n".join(f"- {c}" for c in candidate) or "(nothing; Ren spoke on her own, for example a check-in)"
    given = ", ".join(f"level {level} at {at}" for level, at in hints or []) or "none"
    earlier = "\n".join(recent or []) or "(nothing yet)"
    user = f"""Current phase: {phase}
Elapsed: {elapsed}
Hints already given: {given}

Earlier in the conversation (for context only):
{earlier}

The candidate said (since Ren's previous reply):
{said}

Ren replied:
{ren}"""
    started = time.monotonic()
    try:
        async with get_client().beta.messages.stream(
            model=settings.tracker_model,
            max_tokens=1000,
            system=[{"type": "text", "text": tracker_system_prompt(problem), "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": STATE_SCHEMA}},
        ) as stream:
            final = await stream.get_final_message()
        usage.record_message("tracker", final)
        state = json.loads(next((b.text for b in final.content if b.type == "text"), ""))
    except Exception:  # noqa: BLE001 - a missed state update must never break the call
        log.exception("state tracking failed")
        return None
    log.debug("tracked in %.1fs: %s", time.monotonic() - started, state)
    if state.get("phase") not in PHASES:
        return None
    return state
