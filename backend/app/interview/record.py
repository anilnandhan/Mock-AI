"""One interview's saved record: every message, and the interview session row.

What the call reads back from the database (its history when rejoining, the hints given,
the last few exchanges for the tracker) and writes to it. No voice code here, so the
simulator and tests use the same record as the live call.
"""

import json

from sqlmodel import Session, select

from .. import clock
from .. import db as database
from ..models import InterviewSession, Message
from ..report.record import code_history
from . import debrief
from .turn_context import HINT_PHASES, HintState, debrief_start_text, elapsed_seconds


class SessionRecord:
    def __init__(self, session_id: str):
        self.session_id = session_id

    def open(self) -> Session:
        return Session(database.engine)

    def session(self, db: Session) -> InterviewSession:
        return db.get(InterviewSession, self.session_id)

    def _rows(self, db: Session) -> list[Message]:
        return list(db.exec(select(Message).where(Message.session_id == self.session_id).order_by(Message.id)).all())

    def save(self, kind: str, role: str, text: str, code: str | None = None, meta: dict | None = None) -> int:
        """Save one message (something said, or an event) with the phase and time it happened."""
        with self.open() as db:
            session = self.session(db)
            message = Message(
                session_id=self.session_id,
                role=role,
                content_json=json.dumps(text),
                meta_json=json.dumps(meta) if meta else None,
                kind=kind,
                display_text=text,
                code_snapshot=code,
                phase=session.phase,
                elapsed_seconds=elapsed_seconds(session),
            )
            db.add(message)
            db.commit()
            return message.id

    def code_history(self) -> str:
        """How the code changed after the candidate said it was finished (for Ren's debrief notes)."""
        with self.open() as db:
            rows = self._rows(db)
        return code_history([m for m in rows if m.phase != "debrief"])

    def history(self) -> tuple[list[dict], bool]:
        """The conversation so far as plain messages (used when rejoining), and whether Ren's
        debrief notes are already in it."""
        with self.open() as db:
            rows = self._rows(db)
        messages, notes_sent = [], False
        for m in rows:
            if m.kind == "candidate" and m.display_text:
                messages.append({"role": "user", "content": m.display_text})
            elif m.kind == "ai" and m.display_text:
                messages.append({"role": "assistant", "content": m.display_text})
            elif m.display_text == "[debrief]":
                messages.append({"role": "user", "content": debrief_start_text()})
            elif m.display_text == "[debrief_notes]" and m.meta_json:
                messages.append({"role": "user", "content": debrief.notes_text(json.loads(m.meta_json), self.code_history())})
                notes_sent = True
        return messages, notes_sent

    def hints(self, db: Session) -> HintState:
        """The hints Ren has given (from the tracker's records) and the candidate's turns since."""
        given: list[tuple[int, int]] = []
        tries = 0
        for m in self._rows(db):
            level = json.loads(m.meta_json).get("hint_level_given", 0) if m.kind == "ai" and m.meta_json else 0
            if level and m.phase in HINT_PHASES:
                given.append((level, m.elapsed_seconds))
                tries = 0
            elif m.kind == "candidate":
                tries += 1
        return HintState(given, tries)

    def recent(self, db: Session, before: int, limit: int = 8) -> list[str]:
        """The last few things said before a message, oldest first, for the tracker."""
        rows = db.exec(
            select(Message)
            .where(Message.session_id == self.session_id, Message.id < before, Message.kind.in_(("candidate", "ai")))
            .order_by(Message.id.desc())
            .limit(limit)
        ).all()
        rows = list(reversed(rows))
        while rows and rows[-1].kind == "candidate":
            rows.pop()  # said since Ren's last reply: the tracker gets those separately
        who = {"candidate": "Candidate", "ai": "Ren"}
        return [f"{who[m.kind]}: {m.display_text}" for m in rows if m.display_text]

    def candidate_spoke(self) -> bool:
        with self.open() as db:
            return db.exec(
                select(Message.id).where(Message.session_id == self.session_id, Message.kind == "candidate").limit(1)
            ).first() is not None

    def phase(self) -> str:
        with self.open() as db:
            return self.session(db).phase

    def set_phase(self, phase: str) -> None:
        with self.open() as db:
            session = self.session(db)
            if session.phase != phase:
                session.phase = phase
                session.phase_started_at = clock.utcnow()
                db.add(session)
                db.commit()

    def mark_ended(self) -> None:
        with self.open() as db:
            session = self.session(db)
            if session.status != "ended":
                session.status = "ended"
                session.ended_at = session.ended_at or clock.utcnow()
                db.add(session)
                db.commit()
