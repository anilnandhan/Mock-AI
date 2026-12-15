"""The feedback report: one review of the whole interview by the report model.

It is both the candidate's written report and Ren's private notes for the debrief
(interview/debrief.py), so the two always agree. The call starts it when the interview
reaches its wrap-up; the report page waits for it, or makes it when there was no call to
start it. The score out of 10 is worked out from its hidden ratings (score.py).
"""

import asyncio
import json
import logging
from collections import defaultdict

from sqlmodel import Session, select

from .. import db as database
from .. import usage
from ..interview import debrief
from ..models import InterviewSession, Message, Report
from ..problems import Problem
from ..providers import ProviderError, get_provider
from .fact_check import fact_check
from .prompts import REPORT_SCHEMA, REPORT_SYSTEM_PROMPT
from .record import build_report_input, interview_record
from .score import overall_score

log = logging.getLogger("app.report")


class ReportError(Exception):
    pass


def is_current(data: dict) -> bool:
    """Is this report in the current format? Older ones are written again when asked for."""
    return "went_well" in data and "score" in data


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
        if is_current(data):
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
    data["score"] = overall_score(data)

    db.add(Report(session_id=session.id, data_json=json.dumps(data)))
    db.commit()
    usage.log_summary(session.id, "with the report")
    return data


async def apply_debrief_corrections(session_id: str) -> None:
    """After the debrief: add the points Ren took back in it to the written report."""
    with Session(database.engine) as db:
        report = db.get(Report, session_id)
        if not report:
            return
        data = json.loads(report.data_json)
        if "corrections" in data or not is_current(data):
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
    with Session(database.engine) as db:
        report = db.get(Report, session_id)
        data = json.loads(report.data_json)
        data["corrections"] = fixed
        report.data_json = json.dumps(data)
        db.add(report)
        db.commit()
    log.info("[%s] debrief corrections: %d", session_id[:8], len(fixed))
