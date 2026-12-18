"""What each mock costs: tokens per model call, speech-to-text time, and the price of both.

Every model call records its usage against the session it belongs to, one row per
(session, source, model). The session comes from `current_session`, which the call
and the report set, so the code making a model call doesn't need to pass it along.

Prices change: update PRICES and STT_PRICE_PER_HOUR (config) when they do.
"""

import asyncio
import logging
from contextvars import ContextVar
from typing import Any

from sqlmodel import Session, select

from . import clock
from .config import settings
from . import db as database
from .models import UsageRecord, utcnow

log = logging.getLogger(__name__)

# The session whose usage a model call counts towards (set by the call and the report).
current_session: ContextVar[str | None] = ContextVar("current_session", default=None)

# USD per million tokens: input, 5-minute cache write, cache read, output.
# From platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-05).
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 5.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 2.50, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
}
# Models whose prompts over a size cost more: model -> (prompt tokens, price multiplier).
LONG_PROMPT = {"claude-haiku-5-5": (100_000, 5.0)}

# Labels for the sources, in the order a summary lists them.
SOURCES = {
    "stt": "Speech-to-text",
    "interviewer": "Ren's replies",
    "tracker": "Interview state tracker",
    "debrief_notes": "Debrief notes",
    "debrief": "Ren's debrief replies",
    "debrief_close": "Debrief close checks",
    "report": "Written report",
}

_unpriced: set[str] = set()

# How often a running call saves its speech-to-text time (SttMeter).
STT_SAVE_SECONDS = 60.0


def _price(model: str) -> tuple[float, float, float, float] | None:
    for name, price in PRICES.items():
        if model == name or model.startswith(name + "-"):
            return price
    if model not in _unpriced:
        _unpriced.add(model)
        log.warning("no price for model %s; its cost counts as 0", model)
    return None


def token_cost(model: str, input_tokens: int, cache_write: int, cache_read: int, output_tokens: int) -> float:
    """Cost in USD of one model call."""
    price = _price(model)
    if not price:
        return 0.0
    p_in, p_write, p_read, p_out = price
    cost = (input_tokens * p_in + cache_write * p_write + cache_read * p_read + output_tokens * p_out) / 1e6
    long = next((v for k, v in LONG_PROMPT.items() if model.startswith(k)), None)
    if long and input_tokens + cache_write + cache_read > long[0]:
        cost *= long[1]
    return cost


def record_tokens(
    source: str,
    model: str,
    input_tokens: int = 0,
    cache_write: int = 0,
    cache_read: int = 0,
    output_tokens: int = 0,
    session_id: str | None = None,
) -> None:
    """Add one model call's usage to its session. Never raises: cost tracking must not break a call."""
    session_id = session_id or current_session.get()
    if not session_id:
        return
    try:
        cost = token_cost(model, input_tokens, cache_write, cache_read, output_tokens)
        _add(session_id, source, model, cost, input_tokens, cache_write, cache_read, output_tokens, 0.0)
    except Exception:  # noqa: BLE001
        log.exception("could not record usage")


def record_message(source: str, message: Any, session_id: str | None = None) -> None:
    """Record the usage of an Anthropic SDK message. Never raises."""
    try:
        u = message.usage
        model, counts = message.model, {
            "input_tokens": u.input_tokens or 0,
            "cache_write": getattr(u, "cache_creation_input_tokens", None) or 0,
            "cache_read": getattr(u, "cache_read_input_tokens", None) or 0,
            "output_tokens": u.output_tokens or 0,
        }
    except Exception:  # noqa: BLE001
        log.warning("model call returned no usage; not counted")
        return
    record_tokens(source, model, session_id=session_id, **counts)


def record_stt(session_id: str, seconds: float, new_connection: bool = True) -> None:
    """Speech-to-text is billed by how long the connection stays open."""
    try:
        cost = seconds / 3600 * settings.stt_price_per_hour
        _add(session_id, "stt", settings.stt_provider, cost, 0, 0, 0, 0, seconds, calls=int(new_connection))
    except Exception:  # noqa: BLE001
        log.exception("could not record speech-to-text usage")


class SttMeter:
    """One call's speech-to-text time, saved every minute while the call runs.

    Saving only when the call closed lost the whole call's time if the server stopped
    mid-call, and the monthly spend cap reads these numbers. Now a stop loses at most a minute.
    """

    def __init__(self, session_id: str):
        self.session_id = session_id
        self._since = clock.monotonic()
        self._saved_once = False

    def save(self) -> None:
        """Record the time since the last save. Counts as one connection, however often it saves."""
        now = clock.monotonic()
        seconds, self._since = now - self._since, now
        if seconds > 0:
            record_stt(self.session_id, seconds, new_connection=not self._saved_once)
            self._saved_once = True

    async def save_every_minute(self) -> None:
        while True:
            await asyncio.sleep(STT_SAVE_SECONDS)
            self.save()


def _add(session_id, source, model, cost, input_tokens, cache_write, cache_read, output_tokens, seconds, calls=1) -> None:
    with Session(database.engine) as db:
        row = db.exec(
            select(UsageRecord).where(
                UsageRecord.session_id == session_id, UsageRecord.source == source, UsageRecord.model == model
            )
        ).first() or UsageRecord(session_id=session_id, source=source, model=model)
        row.calls += calls
        row.input_tokens += input_tokens
        row.cache_write_tokens += cache_write
        row.cache_read_tokens += cache_read
        row.output_tokens += output_tokens
        row.seconds += seconds
        row.cost_usd += cost
        row.updated_at = utcnow()
        db.add(row)
        db.commit()


def summary(db: Session, session_id: str) -> dict:
    """The session's cost so far, by source and model."""
    rows = db.exec(select(UsageRecord).where(UsageRecord.session_id == session_id)).all()
    order = list(SOURCES)
    rows = sorted(rows, key=lambda r: (order.index(r.source) if r.source in order else len(order), r.model))
    items = [
        {
            "source": r.source,
            "label": SOURCES.get(r.source, r.source),
            "model": r.model,
            "calls": r.calls,
            "input_tokens": r.input_tokens,
            "cache_write_tokens": r.cache_write_tokens,
            "cache_read_tokens": r.cache_read_tokens,
            "output_tokens": r.output_tokens,
            "seconds": round(r.seconds, 1),
            "cost_usd": round(r.cost_usd, 4),
        }
        for r in rows
    ]
    return {"session_id": session_id, "total_usd": round(sum(r.cost_usd for r in rows), 4), "items": items}


def log_summary(session_id: str, when: str) -> None:
    """One log line with the session's cost so far."""
    try:
        with Session(database.engine) as db:
            s = summary(db, session_id)
    except Exception:  # noqa: BLE001
        log.exception("could not sum usage")
        return
    parts = ", ".join(f"{i['source']} ${i['cost_usd']:.3f}" for i in s["items"])
    log.info("[%s] cost %s: $%.3f (%s)", session_id[:8], when, s["total_usd"], parts or "nothing recorded")
