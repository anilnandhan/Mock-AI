"""Who is calling: Firebase sign-in tokens, the invite list, and admins.

The browser signs in with Google through Firebase and sends the Firebase ID token as
`Authorization: Bearer <token>` on every request. The token is checked here against Google's
public keys (PyJWT), so no Firebase admin SDK or service account is needed.

Firebase lets anyone with a Google account sign in, so the invite list is enforced here, on
every private route: someone not on it is saved as an access request and refused.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

import jwt
from fastapi import Depends, Header, HTTPException
from sqlmodel import Session

from .config import settings
from .db import get_db
from .models import AccessRequest, Invite, User, utcnow

log = logging.getLogger("app.auth")

# Google's public keys for Firebase ID tokens (rotated by Google; PyJWKClient caches them).
JWKS_URL = "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"
# Small allowance for clock differences between Google and this server.
LEEWAY_SECONDS = 30
# How often a signed-in user's "last seen" time is written (not on every request).
SEEN_EVERY = timedelta(minutes=5)

_jwks: jwt.PyJWKClient | None = None


def _signing_key(token: str):
    global _jwks
    if _jwks is None:
        _jwks = jwt.PyJWKClient(JWKS_URL, cache_keys=True, lifespan=3600)
    return _jwks.get_signing_key_from_jwt(token).key


def verify_token(token: str) -> dict:
    """The token's claims if it is a valid Firebase ID token for our project; raises otherwise."""
    project = settings.firebase_project_id
    claims = jwt.decode(
        token,
        _signing_key(token),
        algorithms=["RS256"],
        audience=project,
        issuer=f"https://securetoken.google.com/{project}",
        leeway=LEEWAY_SECONDS,
        options={"require": ["exp", "iat", "aud", "iss", "sub"]},
    )
    if not claims.get("sub"):
        raise jwt.InvalidTokenError("no user id")
    if not claims.get("email") or not claims.get("email_verified"):
        raise jwt.InvalidTokenError("no verified email")
    return claims


Access = Literal["admin", "invited", "waiting"]


@dataclass
class Caller:
    uid: str
    email: str
    name: str
    access: Access

    @property
    def is_admin(self) -> bool:
        return self.access == "admin"


def _access(db: Session, email: str) -> Access:
    if email in settings.admins:
        return "admin"
    if settings.signup_mode == "open" or db.get(Invite, email):
        return "invited"
    return "waiting"


def _remember(db: Session, uid: str, email: str, name: str, access: Access) -> None:
    """Keep the User row up to date, and record an access request for someone not invited."""
    now = utcnow()
    user = db.get(User, uid)
    changed = False
    if user is None:
        user = User(id=uid, email=email, name=name)
        changed = True
    elif user.email != email or (name and user.name != name) or now - _aware(user.last_seen_at) > SEEN_EVERY:
        user.email, user.name, user.last_seen_at = email, name or user.name, now
        changed = True
    if changed:
        db.add(user)
    if access == "waiting":
        request = db.get(AccessRequest, email)
        if request is None:
            db.add(AccessRequest(email=email, name=name))
            log.info("access request from %s", email)
            changed = True
        elif now - _aware(request.last_at) > SEEN_EVERY:
            request.last_at, request.name = now, name or request.name
            db.add(request)
            changed = True
    if changed:
        db.commit()


def _aware(dt: datetime) -> datetime:
    """SQLite gives naive datetimes back; they were stored in UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def signed_in(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> Caller:
    """Anyone signed in with a valid token, invited or not (401 otherwise)."""
    if not settings.firebase_project_id:
        raise HTTPException(503, "Sign-in isn't set up on this server")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Please sign in")
    try:
        claims = verify_token(authorization[7:].strip())
    except jwt.PyJWKClientError as e:  # Google's keys couldn't be fetched
        log.warning("could not fetch Google's signing keys: %s", e)
        raise HTTPException(503, "Sign-in is unavailable right now. Try again in a minute.")
    except jwt.InvalidTokenError as e:
        log.info("rejected sign-in token: %s", e)
        raise HTTPException(401, "Your sign-in has expired. Please sign in again.")
    email = claims["email"].strip().lower()
    name = (claims.get("name") or "").strip()
    access = _access(db, email)
    _remember(db, claims["sub"], email, name, access)
    return Caller(uid=claims["sub"], email=email, name=name, access=access)


def member(caller: Caller = Depends(signed_in)) -> Caller:
    """Invited users and admins (403 for someone still waiting)."""
    if caller.access == "waiting":
        raise HTTPException(403, "You're not on the beta list yet")
    return caller


def admin(caller: Caller = Depends(signed_in)) -> Caller:
    if not caller.is_admin:
        raise HTTPException(403, "Admins only")
    return caller
