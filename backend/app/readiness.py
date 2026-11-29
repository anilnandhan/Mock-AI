"""Can a live call start right now? Kept free of Pipecat so /api/health stays fast."""

from . import tts
from .config import settings


def call_problem() -> str | None:
    """Why a call can't start, in words for the candidate; None when it can."""
    if not tts.is_ready():
        if tts.status()["state"] == "loading":
            return "Ren's voice is still downloading (first start only). Try again in a minute."
        return "Ren's voice could not be loaded. Check the backend log for 'voice:'."
    if not settings.anthropic_api_key:
        return "Ren needs Claude: add ANTHROPIC_API_KEY to backend/.env and restart the backend."
    key, name = (
        (settings.assemblyai_api_key, "ASSEMBLYAI_API_KEY")
        if settings.stt_provider == "assemblyai"
        else (settings.deepgram_api_key, "DEEPGRAM_API_KEY")
    )
    if not key:
        return f"Speech-to-text is not set up: add {name} to backend/.env and restart the backend."
    return None
