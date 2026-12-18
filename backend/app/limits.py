"""Limits on starting a mock: one at a time, a daily limit per person, and a monthly spend cap.

Only interviews whose call has started count (choosing a problem and leaving before the call
costs nothing), so the limits are checked when an interview is created and again when its
call is first joined.
"""

import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlmodel import Session, select

from . import clock
from .config import settings
from .models import InterviewSession, Message, UsageRecord

UNFINISHED = ("active", "debrief")


def _joined():
    """Interviews whose call has started (anything said in them is saved as a message)."""
    return InterviewSession.id.in_(select(Message.session_id).distinct())


def joined(db: Session, session_id: str) -> bool:
    return db.exec(select(Message.id).where(Message.session_id == session_id).limit(1)).first() is not None


def _local_now() -> datetime:
    return clock.utcnow().astimezone(ZoneInfo(settings.limit_timezone))


def day_start() -> datetime:
    """Midnight today in the limits' time zone, in UTC."""
    local = _local_now().replace(hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(timezone.utc)


def month_start() -> datetime:
    local = _local_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(timezone.utc)


def mocks_today(db: Session, user_id: str) -> int:
    return db.exec(
        select(func.count()).select_from(InterviewSession)
        .where(InterviewSession.user_id == user_id, InterviewSession.created_at >= day_start(), _joined())
    ).one()


def unfinished(db: Session, user_id: str) -> InterviewSession | None:
    """The interview they should go back to instead of starting another, if any.

    One left unfinished long ago (a closed tab) doesn't count: they can start a new one.
    """
    since = clock.utcnow() - timedelta(minutes=settings.resume_window_minutes)
    return db.exec(
        select(InterviewSession)
        .where(
            InterviewSession.user_id == user_id,
            InterviewSession.status.in_(UNFINISHED),
            InterviewSession.started_at >= since,
            _joined(),
        )
        .order_by(InterviewSession.started_at.desc())
    ).first()


def running_calls() -> int:
    """Calls open right now (the call module is only loaded once a call has started)."""
    connection = sys.modules.get("app.call.connection")
    return len(connection._calls) if connection else 0


def month_spend(db: Session) -> float:
    """AI cost recorded this calendar month, plus a reserve for each call still running."""
    recorded = db.exec(
        select(func.coalesce(func.sum(UsageRecord.cost_usd), 0.0)).where(UsageRecord.updated_at >= month_start())
    ).one()
    return float(recorded) + running_calls() * settings.running_call_reserve_usd


def spend_cap_reached(db: Session) -> bool:
    return month_spend(db) >= settings.monthly_spend_cap_usd


def check_can_start(db: Session, user_id: str, is_admin: bool, session_id: str | None = None) -> None:
    """Raise the HTTP error that stops a new mock (session_id: the interview about to be joined)."""
    from fastapi import HTTPException

    current = unfinished(db, user_id)
    if current and current.id != session_id:  # one interview at a time: send them back to it
        raise HTTPException(409, {"message": "You have an interview in progress.", "session_id": current.id})
    if not is_admin and mocks_today(db, user_id) >= settings.daily_mock_limit:
        n = settings.daily_mock_limit
        raise HTTPException(429, f"You've done today's {n} mock{'s' if n != 1 else ''}. You can do more tomorrow.")
    if spend_cap_reached(db):
        raise HTTPException(503, "Mocks are paused for the rest of this month. Please try again next month.")
