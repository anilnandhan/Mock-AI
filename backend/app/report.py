"""End-of-interview grading with the report model."""

import asyncio
import json
import logging
from collections import defaultdict

from sqlmodel import Session, select

from .interviewer import fmt_mmss
from .models import InterviewSession, Message, Report
from .problems import LANGUAGES, Problem
from .providers import ProviderError, get_provider
from .prompts import REPORT_SCHEMA, REPORT_SYSTEM_PROMPT

log = logging.getLogger(__name__)


class ReportError(Exception):
    pass


# Debrief bookkeeping rows: not part of what was said.
DEBRIEF_EVENTS = ("[debrief]", "[debrief_notes]")


def interview_record(session: InterviewSession, problem: Problem, rows: list[Message]) -> str:
    """Everything known about one interview, for the report and the debrief notes."""
    interview = [m for m in rows if m.phase != "debrief"]
    debrief = [m for m in rows if m.phase == "debrief" and m.kind in ("candidate", "ai") and m.display_text]
    transcript_lines: list[str] = []
    final_code = problem.starter(session.language)
    snapshots: list[tuple[int, str]] = []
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
        if m.code_snapshot is not None and (not snapshots or snapshots[-1][1] != m.code_snapshot):
            snapshots.append((m.elapsed_seconds, m.code_snapshot))
            final_code = m.code_snapshot

    # Show how the code evolved, keeping the request a sensible size.
    shown = snapshots[-6:-1]
    history = "\n\n".join(f"--- code at {fmt_mmss(s)} ---\n{c}" for s, c in shown) or "(no earlier snapshots)"

    private = {
        "title": problem.title,
        "statement": problem.statement,
        "constraints": problem.constraints,
        "reference_solution (C++)": problem.reference_solution,
        "optimal_complexity": problem.optimal_complexity,
        "acceptable_approaches": problem.acceptable_approaches,
        "tricky_cases": [c.model_dump() for c in problem.tricky_cases],
        "common_mistakes": problem.common_mistakes,
    }
    record = f"""<problem>
{json.dumps(private, indent=2)}
</problem>

<interview_facts>
language: {LANGUAGES.get(session.language, session.language)}
duration: {fmt_mmss(interview[-1].elapsed_seconds if interview else 0)}
phase reached: {next((m.phase for m in reversed(interview)), session.phase)}
highest hint level given: {session.hint_level_max}
</interview_facts>

<transcript>
{chr(10).join(transcript_lines)}
</transcript>

<interviewer_private_notes>
{chr(10).join(notes) or "(none)"}
</interviewer_private_notes>

<earlier_code_snapshots>
{history}
</earlier_code_snapshots>

<final_code>
{final_code}
</final_code>"""
    if debrief:
        who = {"ai": "Ren", "candidate": "Candidate"}
        talk = "\n".join(f"[{fmt_mmss(m.elapsed_seconds)}] {who[m.kind]}: {m.display_text}" for m in debrief)
        record += f"""

<debrief_conversation>
(After the interview, Ren talked with the candidate as a mentor. Not part of the evaluation, but their questions show what they want to improve.)
{talk}
</debrief_conversation>"""
    return record


def build_report_input(session: InterviewSession, problem: Problem, rows: list[Message]) -> str:
    return interview_record(session, problem, rows) + "\n\nTrace the final code on the tricky cases, then write the feedback report."


# One report per session: a second request while one is being written waits for it
# instead of paying for another (the page can ask twice, e.g. React's dev double-render).
_writing: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def generate_report(db: Session, session: InterviewSession, problem: Problem) -> dict:
    async with _writing[session.id]:
        return await _generate_report(db, session, problem)


async def _generate_report(db: Session, session: InterviewSession, problem: Problem) -> dict:
    db.expire_all()  # see a report another request saved while this one waited
    existing = db.get(Report, session.id)
    if existing:
        data = json.loads(existing.data_json)
        if "did_well" in data:
            return data
        db.delete(existing)  # made in an older format: write it again in the current one
        db.commit()

    rows = list(db.exec(select(Message).where(Message.session_id == session.id).order_by(Message.id)).all())
    if not any(m.kind == "candidate" for m in rows):
        raise ReportError("The candidate did not say anything, so there is nothing to evaluate.")

    provider = get_provider(session.provider)
    try:
        data = await provider.generate_json(
            REPORT_SYSTEM_PROMPT, build_report_input(session, problem, rows), REPORT_SCHEMA, "interview_report"
        )
    except ProviderError as e:
        raise ReportError(str(e)) from e
    except json.JSONDecodeError as e:
        raise ReportError("The report came back malformed. Please try again.") from e
    except Exception as e:  # noqa: BLE001
        log.exception("Report generation failed (%s)", provider.name)
        raise ReportError(provider.describe_error(e)) from e

    db.add(Report(session_id=session.id, data_json=json.dumps(data)))
    db.commit()
    return data
