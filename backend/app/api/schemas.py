"""Request and response shapes of the HTTP API."""

from pydantic import BaseModel

from ..problems import Language, PublicProblem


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
