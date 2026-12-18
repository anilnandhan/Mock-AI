from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    # Which AI provider new interviews use: "anthropic" or "groq".
    llm_provider: Literal["anthropic", "groq"] = "anthropic"

    # Read by each SDK if set; otherwise the SDK looks in the environment.
    anthropic_api_key: str | None = None
    groq_api_key: str | None = None

    # Leave empty to use the provider's default models (see app/providers/__init__.py).
    interviewer_model: str | None = None
    # How hard Ren thinks before replying in the judging phases (voice.JUDGING_PHASES).
    interviewer_judging_effort: str = "medium"
    report_model: str | None = None
    # Small fast model that records the interview state after each of Ren's replies.
    tracker_model: str = "claude-haiku-5-5"
    # Checks each factual claim in the report against the record before it is saved (empty: no check).
    report_check_model: str = "claude-sonnet-5-5"

    database_url: str = f"sqlite:///{BASE_DIR / 'mock_ai.db'}"
    problems_dir: Path = BASE_DIR / "problems"

    interview_minutes: int = 45
    # INFO logs every turn; DEBUG also logs full prompts and raw replies.
    log_level: str = "INFO"

    # Speech-to-text for the live call. AssemblyAI won our comparison (prototype/voice).
    stt_provider: Literal["assemblyai", "deepgram"] = "assemblyai"
    assemblyai_api_key: str | None = None
    deepgram_api_key: str | None = None
    # USD per hour of speech-to-text connection, for the cost log (AssemblyAI's real-time model).
    stt_price_per_hour: float = 0.45
    # After a pause, Ren first judges whether the candidate actually finished
    # (mid-sentence or "let me think" means she keeps listening).
    filter_incomplete_turns: bool = True
    # Seconds of silence (no speech, no typing or code edits) before Ren's first check-in,
    # by phase: longer while they read the problem or write code, shorter in the
    # back-and-forth of the dry run and follow-up. Each further check-in in the same
    # silence waits twice as long (up to 5 minutes).
    silence_check_seconds: dict[str, float] = {
        "intro": 120.0,
        "clarify": 120.0,
        "approach": 90.0,
        "code": 120.0,
        "dry_run": 60.0,
        "follow_up": 60.0,
        "wrap_up": 60.0,
    }
    silence_check_default_seconds: float = 60.0
    # Ren stops checking in after this many unanswered check-ins...
    max_silence_checks: int = 3
    # ...and closes the call after this long with no speech, typing or code edits
    # (the candidate has probably walked away; an open call keeps costing money).
    idle_end_seconds: float = 600.0

    # Feedback after the interview: the written report and Ren's spoken debrief. Off for the
    # beta (the interview alone is tested): no report is written or paid for, the debrief is not
    # offered, and the report page says feedback is coming. FEEDBACK_ENABLED=true turns both on.
    feedback_enabled: bool = False
    # The mentor debrief: after the goodbye, Ren talks with the candidate about how it went.
    # The debrief closes after this long, or after this long with nothing from the candidate.
    debrief_minutes: int = 10
    debrief_idle_seconds: float = 180.0
    # After the goodbye: how long to wait for the debrief-or-report choice before showing the report.
    feedback_choice_seconds: float = 60.0

    # Ren's voice (Kokoro, runs locally, downloaded on first start).
    tts_enabled: bool = True
    # "int8" is about twice as fast on a CPU (Ren starts talking sooner); "standard" is the full model.
    tts_model: Literal["int8", "standard"] = "int8"
    tts_voice: str = "af_heart"  # others: af_sarah, af_bella, bf_emma, hf_alpha (Indian English) ...
    tts_speed: float = 1.0
    tts_lang: str | None = None  # default: from the voice name (en-us, or en-gb for b* voices)
    tts_model_dir: Path = BASE_DIR / "models"
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # ---- sign-in and limits (docs/BETA_LAUNCH_PLAN.md, stage A) ----
    # The Firebase project whose sign-in tokens are accepted. Empty: sign-in isn't set up, and
    # every private route answers 503 rather than letting anyone in.
    firebase_project_id: str | None = None
    # Comma-separated emails that are admins: always allowed in, no daily limit, the admin page.
    admin_emails: str = ""
    # "invite": only invited emails can use the app (others become access requests). "open": anyone signed in.
    signup_mode: Literal["invite", "open"] = "invite"
    # Mocks one person can start per day, counted from midnight in this time zone. Admins: no limit.
    daily_mock_limit: int = 3
    limit_timezone: str = "Asia/Kolkata"
    # AI cost (all testers together) per calendar month after which new mocks are refused.
    monthly_spend_cap_usd: float = 100.0
    # Counted against the cap for each call still running, whose cost isn't all recorded yet.
    running_call_reserve_usd: float = 1.5
    # An unfinished interview started within this many minutes is the one the candidate is sent back to.
    resume_window_minutes: int = 120

    @property
    def admins(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}


settings = Settings()
