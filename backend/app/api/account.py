"""The signed-in user (/api/me) and the admin's invite list."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlmodel import Session, select

from .. import limits
from ..auth import Caller, admin, signed_in
from ..config import settings
from ..db import get_db
from ..models import AccessRequest, Invite, User, utcnow

router = APIRouter()


class MeOut(BaseModel):
    email: str
    name: str
    access: str  # admin | invited | waiting
    daily_limit: int | None  # None: no limit (admins)
    mocks_today: int
    unfinished_session_id: str | None  # an interview to go back to
    paused: bool  # the monthly spend cap is reached: no new mocks


@router.get("/api/me", response_model=MeOut)
def me(db: Session = Depends(get_db), caller: Caller = Depends(signed_in)):
    """Who is signed in and what they can do. Someone not invited is saved as an access request."""
    waiting = caller.access == "waiting"
    current = None if waiting else limits.unfinished(db, caller.uid)
    return MeOut(
        email=caller.email,
        name=caller.name,
        access=caller.access,
        daily_limit=None if caller.is_admin else settings.daily_mock_limit,
        mocks_today=0 if waiting else limits.mocks_today(db, caller.uid),
        unfinished_session_id=current.id if current else None,
        paused=False if waiting else limits.spend_cap_reached(db),
    )


# ---- admin: invites and access requests ---------------------------------------------------


class InviteIn(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or " " in v or len(v) > 254:
            raise ValueError("not an email address")
        return v


class InviteOut(BaseModel):
    email: str
    name: str  # from their Google account, once they have signed in
    added_by: str
    at: str
    signed_in: bool
    mocks: int


class RequestOut(BaseModel):
    email: str
    name: str
    first_at: str
    last_at: str


class InvitesOut(BaseModel):
    invited: list[InviteOut]
    requests: list[RequestOut]
    admins: list[str]
    signup_mode: str


def _iso(dt) -> str:
    return dt.replace(microsecond=0).isoformat()


@router.get("/api/admin/invites", response_model=InvitesOut)
def list_invites(db: Session = Depends(get_db), _: Caller = Depends(admin)):
    from sqlalchemy import func

    from ..models import InterviewSession

    users = {u.email: u for u in db.exec(select(User)).all()}
    counts = dict(
        db.exec(select(InterviewSession.user_id, func.count()).group_by(InterviewSession.user_id)).all()
    )
    invited = []
    for inv in db.exec(select(Invite).order_by(Invite.created_at.desc())).all():
        user = users.get(inv.email)
        invited.append(InviteOut(
            email=inv.email, name=user.name if user else "", added_by=inv.added_by, at=_iso(inv.created_at),
            signed_in=user is not None, mocks=counts.get(user.id, 0) if user else 0,
        ))
    requests = [
        RequestOut(email=r.email, name=r.name, first_at=_iso(r.first_at), last_at=_iso(r.last_at))
        for r in db.exec(select(AccessRequest).order_by(AccessRequest.last_at.desc())).all()
    ]
    return InvitesOut(invited=invited, requests=requests, admins=sorted(settings.admins), signup_mode=settings.signup_mode)


def add_invite(db: Session, email: str, added_by: str) -> bool:
    """Invite an email (approving its access request, if any). False if it was already invited."""
    request = db.get(AccessRequest, email)
    if request:
        db.delete(request)
    new = db.get(Invite, email) is None
    if new:
        db.add(Invite(email=email, added_by=added_by, created_at=utcnow()))
    db.commit()
    return new


@router.post("/api/admin/invites", status_code=204)
def invite(body: InviteIn, db: Session = Depends(get_db), caller: Caller = Depends(admin)):
    """Invite an email, or approve an access request (the same thing)."""
    add_invite(db, body.email, caller.email)


@router.delete("/api/admin/invites/{email}", status_code=204)
def uninvite(email: str, db: Session = Depends(get_db), _: Caller = Depends(admin)):
    """Remove an invite: they are refused from their next request (a call already running isn't cut)."""
    row = db.get(Invite, email.strip().lower())
    if not row:
        raise HTTPException(404, "Not invited")
    db.delete(row)
    db.commit()


@router.delete("/api/admin/requests/{email}", status_code=204)
def dismiss_request(email: str, db: Session = Depends(get_db), _: Caller = Depends(admin)):
    """Dismiss an access request without inviting (it comes back if they sign in again)."""
    row = db.get(AccessRequest, email.strip().lower())
    if row:
        db.delete(row)
        db.commit()
