from datetime import datetime, timezone
from uuid import uuid4

from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InterviewSession(SQLModel, table=True):
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True)
    problem_id: str
    # AI provider for this interview. It never changes mid-interview, because
    # the stored conversation is in this provider's message format.
    provider: str = "anthropic"
    language: str = "cpp"  # the candidate's coding language (problems.LANGUAGES)
    phase: str = "intro"
    phase_started_at: datetime = Field(default_factory=utcnow)
    hint_level_max: int = 0
    status: str = "active"  # active | ended
    started_at: datetime = Field(default_factory=utcnow)
    ended_at: datetime | None = None
    # JSON list of tool_use ids from the last AI turn that still need a
    # tool_result in the next user message.
    pending_tool_use_ids: str = "[]"
    # The last code snapshot sent to the AI, to avoid resending unchanged code.
    last_code_sent: str | None = None
    # Who it belongs to (User.id). None for interviews from before sign-in: only admins can open those.
    user_id: str | None = Field(default=None, index=True)
    # When it was created (started_at moves to when the call starts). None for older interviews.
    created_at: datetime | None = Field(default_factory=utcnow)


class User(SQLModel, table=True):
    """Someone who has signed in with Google (through Firebase)."""

    id: str = Field(primary_key=True)  # the Firebase uid
    email: str = Field(index=True)  # lower case, verified by Google
    name: str = ""
    first_seen_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)


class Invite(SQLModel, table=True):
    """An email allowed into the beta."""

    email: str = Field(primary_key=True)  # lower case
    added_by: str = ""  # the admin's email, or "cli"
    created_at: datetime = Field(default_factory=utcnow)


class AccessRequest(SQLModel, table=True):
    """Someone who signed in but isn't invited yet; the admin page lists them to approve."""

    email: str = Field(primary_key=True)  # lower case
    name: str = ""
    first_at: datetime = Field(default_factory=utcnow)
    last_at: datetime = Field(default_factory=utcnow)


class Message(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    session_id: str = Field(index=True, foreign_key="interviewsession.id")
    # "user" or "assistant".
    role: str
    # Exactly what was sent to / received from the provider, as JSON, in that
    # provider's format. The conversation is rebuilt from these verbatim every
    # turn (append-only).
    content_json: str
    # For AI turns: the interview state the AI reported (phase, hint, note).
    meta_json: str | None = None
    # candidate | event | ai
    kind: str
    # Human-readable text for the transcript ("" when the AI stayed silent).
    display_text: str = ""
    code_snapshot: str | None = None
    phase: str
    elapsed_seconds: int = 0
    created_at: datetime = Field(default_factory=utcnow)


class Report(SQLModel, table=True):
    session_id: str = Field(primary_key=True, foreign_key="interviewsession.id")
    data_json: str
    created_at: datetime = Field(default_factory=utcnow)


class BetaFeedback(SQLModel, table=True):
    """What a beta tester thought of the interview, from the form after the call."""

    session_id: str = Field(primary_key=True, foreign_key="interviewsession.id")
    understood: int  # 1 to 5: did Ren understand them?
    felt_real: int  # 1 to 5: did it feel like a real interview?
    problems: str = ""  # what went wrong, comma-separated (schemas.BETA_PROBLEMS); "none" if nothing
    come_back: str  # would they practise with Ren again: yes, maybe or no
    comments: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class UsageRecord(SQLModel, table=True):
    """What one source (a model, or speech-to-text) used and cost in one session."""

    id: int | None = Field(default=None, primary_key=True)
    session_id: str = Field(index=True, foreign_key="interviewsession.id")
    source: str  # usage.SOURCES: stt, interviewer, tracker, debrief_notes, debrief, debrief_close, report
    model: str
    calls: int = 0
    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0  # speech-to-text connection time
    cost_usd: float = 0.0
    updated_at: datetime = Field(default_factory=utcnow)
