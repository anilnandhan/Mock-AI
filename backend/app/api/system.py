"""Health, problems, the voice sample and browser logs."""

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Response

from .. import tts
from ..auth import Caller, signed_in
from ..config import settings
from ..problems import all_problems
from ..readiness import call_problem
from .schemas import ClientLogIn, ProblemSummary

router = APIRouter()
client_log = logging.getLogger("client")


@router.get("/api/health")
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


@router.get("/api/voice-sample")
def voice_sample():
    """Ren's voice for the pre-call check."""
    if not tts.is_ready():
        raise HTTPException(503, "Ren's voice is still loading. Try again in a minute.")
    return Response(tts.sample_wav(), media_type="audio/wav", headers={"Cache-Control": "max-age=3600"})


@router.get("/api/problems", response_model=list[ProblemSummary])
def list_problems():
    return [ProblemSummary(**p.model_dump(include=set(ProblemSummary.model_fields))) for p in all_problems().values()]


@router.post("/api/client-log", status_code=204)
def client_log_route(body: ClientLogIn, _: Caller = Depends(signed_in)):
    """Browser-side events (mic, speech, turn-taking), written to the same log file (signed in only)."""
    sid = (body.session_id or "-")[:8]
    for e in body.entries[:200]:
        level = {"error": logging.ERROR, "warn": logging.WARNING, "debug": logging.DEBUG}.get(e.level, logging.INFO)
        extra = f" {json.dumps(e.data, ensure_ascii=False)[:500]}" if e.data else ""
        client_log.log(level, "[%s] %s %s%s", sid, e.t, e.msg, extra)
