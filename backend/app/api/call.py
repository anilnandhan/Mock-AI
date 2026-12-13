"""The live voice call: joining it over WebRTC.

Pipecat is imported only when a call starts, so the API (and the tests) start fast.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from ..db import get_db
from .schemas import IcePatchIn, OfferIn
from .sessions import load_session

router = APIRouter()


@router.post("/api/sessions/{session_id}/offer")
async def offer(session_id: str, body: OfferIn, db: Session = Depends(get_db)):
    """Join (or rejoin) the live voice call for this interview over WebRTC."""
    session, problem = load_session(db, session_id)
    if session.status not in ("active", "debrief"):  # the debrief can be rejoined too
        raise HTTPException(409, "This interview has ended")
    from ..call import connection

    request = connection.SmallWebRTCRequest(**body.model_dump())
    try:
        return await connection.handle_offer(session_id, problem, request)
    except connection.CallUnavailable as e:
        raise HTTPException(503, str(e))


@router.patch("/api/sessions/{session_id}/offer")
async def offer_ice(session_id: str, body: IcePatchIn):
    """More network candidates for an open call (WebRTC trickle ICE)."""
    from ..call import connection

    await connection.handle_ice(
        connection.SmallWebRTCPatchRequest(
            pc_id=body.pc_id, candidates=[connection.IceCandidate(**c.model_dump()) for c in body.candidates]
        )
    )
    return {"status": "ok"}
