import json
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlmodel import Session, select

from .config import settings
from .db import get_db, init_db
from .interviewer import elapsed_seconds
from .models import InterviewSession, Message, Report, utcnow
from .problems import LANGUAGES, Language, PublicProblem, all_problems, get_problem, to_public
from .readiness import call_problem
from .report import ReportError, generate_report

from . import tts, usage
from .logging_setup import setup_logging

setup_logging()
log = logging.getLogger("app.api")
client_log = logging.getLogger("client")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    all_problems()  # fail fast on an invalid problem file
    tts.start()  # loads Ren's voice in the background
    yield


app = FastAPI(title="Mock-AI", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ProblemSummary(BaseModel):
    """No topic: it would hint at the approach, as a real interview wouldn't."""

    id: str
    title: str
    difficulty: str


class CreateSessionIn(BaseModel):
    problem_id: str
    language: Language = "cpp"


class OfferIn(BaseModel):
    """The browser's WebRTC offer (sent by the Pipecat client)."""

    sdp: str
    type: str
    pc_id: str | None = None
    restart_pc: bool | None = None
    request_data: dict | None = None


class IceCandidateIn(BaseModel):
    candidate: str
    sdp_mid: str
    sdp_mline_index: int


class IcePatchIn(BaseModel):
    pc_id: str
    candidates: list[IceCandidateIn]


class ClientLogEntry(BaseModel):
    t: str  # browser clock, HH:MM:SS.mmm
    level: str = "info"
    msg: str
    data: dict | None = None


class ClientLogIn(BaseModel):
    session_id: str | None = None
    entries: list[ClientLogEntry]


class TranscriptEntry(BaseModel):
    kind: str
    text: str
    elapsed_seconds: int
    phase: str


class SessionOut(BaseModel):
    id: str
    problem: PublicProblem
    language: Language
    language_name: str
    phase: str
    status: str
    hint_level_max: int
    elapsed_seconds: int
    interview_minutes: int
    transcript: list[TranscriptEntry]
    code: str
    has_report: bool


def _load(db: Session, session_id: str) -> tuple[InterviewSession, object]:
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
    )


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "problems": len(all_problems()),
        "provider": settings.llm_provider,
        "speech_to_text": settings.stt_provider,
        "voice": tts.status(),
        # Why a live call can't start right now (None when it can).
        "call": call_problem(),
    }


@app.get("/api/voice-sample")
def voice_sample():
    """Ren's voice for the pre-call check."""
    if not tts.is_ready():
        raise HTTPException(503, "Ren's voice is still loading. Try again in a minute.")
    return Response(tts.sample_wav(), media_type="audio/wav", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/problems", response_model=list[ProblemSummary])
def list_problems():
    return [ProblemSummary(**p.model_dump(include=set(ProblemSummary.model_fields))) for p in all_problems().values()]


@app.post("/api/sessions", response_model=SessionOut)
def create_session(body: CreateSessionIn, db: Session = Depends(get_db)):
    problem = get_problem(body.problem_id)
    if not problem:
        raise HTTPException(404, "Problem not found")
    session = InterviewSession(problem_id=problem.id, provider=settings.llm_provider, language=body.language)
    db.add(session)
    db.commit()
    db.refresh(session)
    return _session_out(db, session, problem)


@app.get("/api/sessions/{session_id}", response_model=SessionOut)
def get_session(session_id: str, db: Session = Depends(get_db)):
    session, problem = _load(db, session_id)
    return _session_out(db, session, problem)


@app.get("/api/sessions/{session_id}/cost")
def get_cost(session_id: str, db: Session = Depends(get_db)):
    """What this mock cost so far, by model and speech-to-text (for us, not shown to candidates)."""
    _load(db, session_id)
    return usage.summary(db, session_id)


@app.post("/api/sessions/{session_id}/offer")
async def offer(session_id: str, body: OfferIn, db: Session = Depends(get_db)):
    """Join (or rejoin) the live voice call for this interview over WebRTC."""
    session, problem = _load(db, session_id)
    if session.status not in ("active", "debrief"):  # the debrief can be rejoined too
        raise HTTPException(409, "This interview has ended")
    from . import voice  # imports Pipecat; kept out of startup for fast tests

    request = voice.SmallWebRTCRequest(**body.model_dump())
    try:
        return await voice.handle_offer(session_id, problem, request)
    except voice.CallUnavailable as e:
        raise HTTPException(503, str(e))


@app.patch("/api/sessions/{session_id}/offer")
async def offer_ice(session_id: str, body: IcePatchIn):
    """More network candidates for an open call (WebRTC trickle ICE)."""
    from . import voice

    await voice.handle_ice(
        voice.SmallWebRTCPatchRequest(
            pc_id=body.pc_id, candidates=[voice.IceCandidate(**c.model_dump()) for c in body.candidates]
        )
    )
    return {"status": "ok"}


@app.post("/api/sessions/{session_id}/report")
async def report(session_id: str, db: Session = Depends(get_db)):
    session, problem = _load(db, session_id)
    if session.status != "ended":
        session.status = "ended"
        session.ended_at = session.ended_at or utcnow()
        db.add(session)
        db.commit()
    try:
        return await generate_report(db, session, problem)
    except ReportError as e:
        raise HTTPException(422, str(e))


@app.post("/api/client-log", status_code=204)
def client_log_route(body: ClientLogIn):
    """Browser-side events (mic, speech, turn-taking), written to the same log file."""
    sid = (body.session_id or "-")[:8]
    for e in body.entries[:200]:
        level = {"error": logging.ERROR, "warn": logging.WARNING, "debug": logging.DEBUG}.get(e.level, logging.INFO)
        extra = f" {json.dumps(e.data, ensure_ascii=False)[:500]}" if e.data else ""
        client_log.log(level, "[%s] %s %s%s", sid, e.t, e.msg, extra)
