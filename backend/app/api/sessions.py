"""Interview sessions: create, read, cost, the report, and the beta feedback form."""

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from .. import usage
from ..config import settings
from ..db import get_db
from ..interview.turn_context import elapsed_seconds
from ..models import BetaFeedback, InterviewSession, Message, Report, utcnow
from ..problems import LANGUAGES, get_problem, to_public
from ..report.generate import ReportError, generate_report
from .schemas import BetaFeedbackIn, CreateSessionIn, SessionOut, TranscriptEntry

router = APIRouter()


def load_session(db: Session, session_id: str) -> tuple[InterviewSession, object]:
    session = db.get(InterviewSession, session_id)
    if not session:
        raise HTTPException(404, "Interview not found")
    problem = get_problem(session.problem_id)
    if not problem:
        raise HTTPException(500, "Problem file for this interview is missing")
    return session, problem


def _session_out(db: Session, session: InterviewSession, problem) -> SessionOut:
    rows = db.exec(select(Message).where(Message.session_id == session.id).order_by(Message.id)).all()
    transcript = [
        TranscriptEntry(kind=m.kind, text=m.display_text, elapsed_seconds=m.elapsed_seconds, phase=m.phase)
        for m in rows
        if m.kind in ("candidate", "ai") and m.display_text
    ]
    return SessionOut(
        id=session.id,
        problem=to_public(problem),
        language=session.language,
        language_name=LANGUAGES.get(session.language, session.language),
        phase=session.phase,
        status=session.status,
        hint_level_max=session.hint_level_max,
        elapsed_seconds=elapsed_seconds(session),
        interview_minutes=settings.interview_minutes,
        transcript=transcript,
        code=session.last_code_sent if session.last_code_sent is not None else problem.starter(session.language),
        has_report=db.get(Report, session.id) is not None,
        feedback_enabled=settings.feedback_enabled,
        beta_feedback_given=db.get(BetaFeedback, session.id) is not None,
    )


@router.post("/api/sessions", response_model=SessionOut)
def create_session(body: CreateSessionIn, db: Session = Depends(get_db)):
    problem = get_problem(body.problem_id)
    if not problem:
        raise HTTPException(404, "Problem not found")
    session = InterviewSession(problem_id=problem.id, provider=settings.llm_provider, language=body.language)
    db.add(session)
    db.commit()
    db.refresh(session)
    return _session_out(db, session, problem)


@router.get("/api/sessions/{session_id}", response_model=SessionOut)
def get_session(session_id: str, db: Session = Depends(get_db)):
    session, problem = load_session(db, session_id)
    return _session_out(db, session, problem)


@router.get("/api/sessions/{session_id}/cost")
def get_cost(session_id: str, db: Session = Depends(get_db)):
    """What this mock cost so far, by model and speech-to-text (for us, not shown to candidates)."""
    load_session(db, session_id)
    return usage.summary(db, session_id)


@router.post("/api/sessions/{session_id}/report")
async def report(session_id: str, db: Session = Depends(get_db)):
    if not settings.feedback_enabled:  # beta: never write (or pay for) a report
        raise HTTPException(403, "Feedback is turned off")
    session, problem = load_session(db, session_id)
    if session.status != "ended":
        session.status = "ended"
        session.ended_at = session.ended_at or utcnow()
        db.add(session)
        db.commit()
    try:
        return await generate_report(db, session, problem)
    except ReportError as e:
        raise HTTPException(422, str(e))


@router.post("/api/sessions/{session_id}/beta-feedback", status_code=204)
def beta_feedback(session_id: str, body: BetaFeedbackIn, db: Session = Depends(get_db)):
    """The tester's ratings of Ren after the call. Sending it again replaces the earlier answer."""
    load_session(db, session_id)
    problems = ["none"] if "none" in body.problems else list(dict.fromkeys(body.problems))
    row = db.get(BetaFeedback, session_id) or BetaFeedback(session_id=session_id, understood=0, felt_real=0, come_back="")
    row.understood, row.felt_real, row.come_back = body.understood, body.felt_real, body.come_back
    row.problems = ",".join(problems)
    row.comments = body.comments.strip()
    row.created_at = utcnow()
    db.add(row)
    db.commit()
