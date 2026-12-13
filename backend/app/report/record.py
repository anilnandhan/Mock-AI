"""The record of an interview, as the report model reads it: what was said, when, and how the code changed."""

import difflib
import json
import re

from ..interview.turn_context import fmt_mmss
from ..models import InterviewSession, Message
from ..problems import LANGUAGES, Problem

# How an interview can end other than the interviewer closing it (event -> words).
ENDINGS = {
    "[end_early]": "the candidate pressed End",
    "[time_up]": "the time ran out",
    "[idle]": "the candidate went quiet and the interviewer closed it",
}

# Debrief bookkeeping rows: not part of what was said.
DEBRIEF_EVENTS = ("[debrief]", "[debrief_notes]")


def _logic(code: str) -> str:
    """The code without comments and blank lines, to tell logic changes from comment edits."""
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    lines = (re.sub(r"(//|#).*$", "", line).strip() for line in code.splitlines())
    return "\n".join(line for line in lines if line)


def code_history(rows: list[Message]) -> str:
    """How the code changed once they said it was finished, for checking what they did.

    The code as it was when they said it was done (the last snapshot before the dry run),
    then each later change to the logic as a small diff with its time; comment-only edits
    are left out.
    Empty if they never got to the dry run.
    """
    done_at = next((i for i, m in enumerate(rows) if m.phase in ("dry_run", "follow_up", "wrap_up")), None)
    if done_at is None:
        return ""
    # The code as it was when they said it was finished: the last snapshot before the dry run
    # began (a fix they make while tracing is saved with the first dry-run message, so it
    # must count as a change, not as the finished code).
    before = [m for m in rows[:done_at] if m.code_snapshot is not None] or [
        m for m in rows[: done_at + 1] if m.code_snapshot is not None
    ]
    if not before:
        return ""
    done = before[-1].code_snapshot
    parts = [f"--- the code when they said it was finished (at {fmt_mmss(before[-1].elapsed_seconds)}) ---\n{done}"]
    last = done
    for m in rows[rows.index(before[-1]) + 1 :]:
        if m.phase == "debrief" or m.code_snapshot is None or _logic(m.code_snapshot) == _logic(last):
            continue
        diff = difflib.unified_diff(last.splitlines(), m.code_snapshot.splitlines(), lineterm="", n=1)
        body = "\n".join(line for line in list(diff)[2:])  # drop the ---/+++ file header
        parts.append(f"--- change to the logic at {fmt_mmss(m.elapsed_seconds)} ---\n{body}")
        last = m.code_snapshot
    if len(parts) == 1:
        parts.append("(no changes to the logic after this)")
    return "\n\n".join(parts)


def interview_record(session: InterviewSession, problem: Problem, rows: list[Message]) -> str:
    """Everything known about one interview (not the debrief after it), for the assessment."""
    interview = [m for m in rows if m.phase != "debrief"]
    transcript_lines: list[str] = []
    final_code = problem.starter(session.language)
    notes: list[str] = []
    for m in interview:
        t = fmt_mmss(m.elapsed_seconds)
        if m.kind == "ai":
            if m.display_text:
                transcript_lines.append(f"[{t}] Interviewer: {m.display_text}")
            meta = json.loads(m.meta_json) if m.meta_json else {}
            if meta.get("hint_level_given"):
                transcript_lines.append(f"[{t}] (interviewer gave a level {meta['hint_level_given']} hint)")
            if meta.get("note"):
                notes.append(f"[{t}] {meta['note']}")
        elif m.kind == "candidate":
            transcript_lines.append(f"[{t}] Candidate: {m.display_text or '(silence)'}")
        elif m.display_text not in DEBRIEF_EVENTS:
            transcript_lines.append(f"[{t}] (event: {m.display_text.strip('[]')})")
        if m.code_snapshot is not None:
            final_code = m.code_snapshot
    history = code_history(interview) or "(they did not get to say the code was finished)"

    private = {
        "title": problem.title,
        "statement": problem.statement,
        "constraints": problem.constraints,
        "reference_solution (C++)": problem.reference_solution,
        "optimal_complexity": problem.optimal_complexity,
        "acceptable_approaches": problem.acceptable_approaches,
        "tricky_cases": [c.model_dump() for c in problem.tricky_cases],
        "common_mistakes": problem.common_mistakes,
        "listed_follow_ups": [f.model_dump() for f in problem.follow_ups],
    }
    events = {m.display_text for m in interview if m.kind == "event"}
    ended = next((how for e, how in ENDINGS.items() if e in events), "the interviewer closed it")
    record = f"""<problem>
{json.dumps(private, indent=2)}
</problem>

<interview_facts>
language: {LANGUAGES.get(session.language, session.language)}
duration: {fmt_mmss(interview[-1].elapsed_seconds if interview else 0)}
phase reached: {next((m.phase for m in reversed(interview)), session.phase)}
highest hint level given: {session.hint_level_max}
how it ended: {ended}
</interview_facts>

<transcript>
{chr(10).join(transcript_lines)}
</transcript>

<interviewer_private_notes>
{chr(10).join(notes) or "(none)"}
</interviewer_private_notes>

<code_history>
{history}
</code_history>

<final_code>
{final_code}
</final_code>"""
    return record


def build_report_input(session: InterviewSession, problem: Problem, rows: list[Message]) -> str:
    return interview_record(session, problem, rows) + "\n\nTrace the final code on the tricky cases, then write your assessment."

