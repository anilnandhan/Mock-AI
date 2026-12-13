"""Connecting the browser to a call over WebRTC (the /offer endpoints).

The browser POSTs its offer and gets the server's answer back; network candidates that
turn up later arrive by PATCH. Once connected, the call runs in the background.
"""

import asyncio
import logging

from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)

from ..problems import Problem
from ..readiness import call_problem
from . import pipeline
from .interview_call import InterviewCall

__all__ = ["CallUnavailable", "IceCandidate", "SmallWebRTCPatchRequest", "SmallWebRTCRequest", "handle_ice", "handle_offer"]

log = logging.getLogger("app.voice")

webrtc = SmallWebRTCRequestHandler()


class CallUnavailable(Exception):
    """The call cannot start; the message is safe to show the candidate."""


# One live call per interview: a new connection (page reload) replaces the old one.
_calls: dict[str, "InterviewCall"] = {}


async def handle_offer(session_id: str, problem: Problem, request) -> dict | None:
    """Answer the browser's WebRTC offer and start the call in the background."""
    problem_text = call_problem()
    if problem_text:
        raise CallUnavailable(problem_text)

    async def on_connection(connection: SmallWebRTCConnection):
        old = _calls.get(session_id)
        if old:
            log.info("[%s] new connection replaces the open call", session_id[:8])
            await old.stop()
        call = InterviewCall(session_id, problem, connection)
        _calls[session_id] = call
        call.runner_task = asyncio.create_task(_run(call), name=f"call-{session_id[:8]}")

    return await webrtc.handle_web_request(request=request, webrtc_connection_callback=on_connection)


async def _run(call: InterviewCall) -> None:
    try:
        await pipeline.run(call)
    finally:
        if _calls.get(call.session_id) is call:
            del _calls[call.session_id]


async def handle_ice(request) -> None:
    await webrtc.handle_patch_request(request)
