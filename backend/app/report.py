"""The assessment: one review of the whole interview by the report model.

It is both the candidate's written report and Ren's private notes for the debrief
(debrief.py), so the two always agree. The call starts it at the goodbye; the report
page waits for it, or makes it when there was no call to start it.
"""

import asyncio
import difflib
import json
import logging
import re
from collections import defaultdict

from sqlmodel import Session, select

from . import debrief, usage
from .db import engine
from .interviewer import fmt_mmss
from .models import InterviewSession, Message, Report
from .problems import LANGUAGES, Problem
from .providers import ProviderError, get_provider
from .config import settings
from .prompts import FACT_CHECK_PROMPT, FACT_CHECK_SCHEMA, REPORT_SCHEMA, REPORT_SYSTEM_PROMPT

log = logging.getLogger(__name__)


class ReportError(Exception):
    pass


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


def _replace_everywhere(obj, old: str, new: str) -> tuple[object, int]:
    """obj with every string in it that contains old rewritten; and how many strings changed."""
    if isinstance(obj, dict):
        out, n = {}, 0
        for k, v in obj.items():
            out[k], m = (v, 0) if k == "time" else _replace_everywhere(v, old, new)
            n += m
        return out, n
    if isinstance(obj, list):
        pairs = [_replace_everywhere(v, old, new) for v in obj]
        return [p[0] for p in pairs], sum(p[1] for p in pairs)
    if isinstance(obj, str) and old in obj:
        return obj.replace(old, new), 1
    return obj, 0


async def fact_check(record: str, data: dict) -> tuple[dict, list[dict]]:
    """Check the report's statements about what happened against the record, and fix the wrong ones.

    The report model sometimes misdescribes the interview (credits the interviewer with the
    candidate's idea, mixes up two follow-ups, gets a duration wrong). A second read that only
    checks facts catches most of it. Returns the report (fixed where needed) and the fixes made;
    on any failure, the report as it was.
    """
    if not settings.report_check_model or settings.llm_provider != "anthropic":
        return data, []
    from .providers.anthropic_provider import get_client

    report = {k: v for k, v in data.items() if k not in ("corrections",)}
    try:
        async with get_client().messages.stream(
            model=settings.report_check_model,
            max_tokens=8000,
            system=FACT_CHECK_PROMPT,
            messages=[{"role": "user", "content": f"{record}\n\n<report>\n{json.dumps(report, indent=1)}\n</report>"}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": FACT_CHECK_SCHEMA}},
        ) as stream:
            final = await stream.get_final_message()
        usage.record_message("report_check", final)
        fixes = json.loads(next(b.text for b in final.content if b.type == "text"))["fixes"]
    except Exception:  # noqa: BLE001 - an unchecked report is still a report
        log.exception("report fact check failed")
        return data, []
    applied = []
    for fix in fixes:
        if not fix["quote"].strip() or fix["quote"] == fix["fixed"]:
            continue
        if _TIME.search(fix["fixed"]) and not _TIME.search(fix["quote"]):
            log.warning("report fact check: fix adds a time, skipped: %r", fix["fixed"][:120])
            continue
        data, n = _replace_everywhere(data, fix["quote"], fix["fixed"])
        if n:
            applied.append(fix)
        else:
            log.warning("report fact check: quote not found in the report: %r", fix["quote"][:120])
    return data, applied


# A time like 27:50: the candidate never sees times in the report text.
_TIME = re.compile(r"\b\d{1,2}:\d{2}\b")


# One report per session: a second request while one is being written waits for it
# instead of paying for another (the page can ask twice, e.g. React's dev double-render).
_writing: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def generate_report(db: Session, session: InterviewSession, problem: Problem) -> dict:
    async with _writing[session.id]:
        token = usage.current_session.set(session.id)  # the report's tokens count towards this session
        try:
            return await _generate_report(db, session, problem)
        finally:
            usage.current_session.reset(token)


async def _generate_report(db: Session, session: InterviewSession, problem: Problem) -> dict:
    db.expire_all()  # see a report another request saved while this one waited
    existing = db.get(Report, session.id)
    if existing:
        data = json.loads(existing.data_json)
        if "moments" in data:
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

    data, fixes = await fact_check(interview_record(session, problem, rows), data)
    for fix in fixes:
        log.info("[%s] report fact check: %s", session.id[:8], fix["problem"])

    db.add(Report(session_id=session.id, data_json=json.dumps(data)))
    db.commit()
    usage.log_summary(session.id, "with the report")
    return data


async def apply_debrief_corrections(session_id: str) -> None:
    """After the debrief: add the points Ren took back in it to the written report."""
    with Session(engine) as db:
        report = db.get(Report, session_id)
        if not report:
            return
        data = json.loads(report.data_json)
        if "corrections" in data or "moments" not in data:
            return
        rows = db.exec(select(Message).where(Message.session_id == session_id, Message.phase == "debrief").order_by(Message.id)).all()
    said = [
        f"{'Candidate' if m.kind == 'candidate' else 'Ren'}: {m.display_text}"
        for m in rows
        if m.kind in ("candidate", "ai") and m.display_text
    ]
    if not any(line.startswith("Candidate:") for line in said):
        return
    fixed = await debrief.corrections(debrief.notes_text(data), "\n".join(said))
    with Session(engine) as db:
        report = db.get(Report, session_id)
        data = json.loads(report.data_json)
        data["corrections"] = fixed
        report.data_json = json.dumps(data)
        db.add(report)
        db.commit()
    log.info("[%s] debrief corrections: %d", session_id[:8], len(fixed))
