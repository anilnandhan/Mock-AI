"""Request and response shapes of the HTTP API."""

from typing import Literal

from pydantic import BaseModel, Field

from ..problems import Language, PublicProblem


class ProblemSummary(BaseModel):
    """No topic: it would hint at the approach, as a real interview wouldn't."""

    id: str
    title: str
    difficulty: str


class CreateSessionIn(BaseModel):
    problem_id: str
    language: Language = "cpp"


# What a tester can tick under "Did anything go wrong?" (the form's labels are in BetaFeedbackForm.tsx).
BetaProblem = Literal["interrupted", "slow", "misheard", "gave_away", "confusing", "audio", "none"]


class BetaFeedbackIn(BaseModel):
    """The form after the call: two ratings from 1 to 5, what went wrong, would they come back, comments."""

    understood: int = Field(ge=1, le=5)
    felt_real: int = Field(ge=1, le=5)
    problems: list[BetaProblem] = Field(min_length=1)
    come_back: Literal["yes", "maybe", "no"]
    comments: str = Field(default="", max_length=4000)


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
    feedback_enabled: bool
    beta_feedback_given: bool
