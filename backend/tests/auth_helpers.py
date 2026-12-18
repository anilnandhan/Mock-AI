"""Sign-in tokens for tests, signed with a test key (no network, no Firebase)."""

import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

PROJECT = "test-project"
ADMIN = "admin@example.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(email: str = ADMIN, uid: str | None = None, *, key=KEY, **claims) -> str:
    now = int(time.time())
    body = {
        "iss": f"https://securetoken.google.com/{PROJECT}",
        "aud": PROJECT,
        "sub": uid or "uid-" + email.split("@")[0],
        "iat": now,
        "exp": now + 3600,
        "auth_time": now,
        "email": email,
        "email_verified": True,
        "name": email.split("@")[0].title(),
    }
    body.update(claims)
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": "test"})


def headers(email: str = ADMIN, **kw) -> dict:
    return {"Authorization": f"Bearer {token(email, **kw)}"}


def use_test_keys(monkeypatch) -> None:
    from app import auth
    from app.config import settings

    monkeypatch.setattr(settings, "firebase_project_id", PROJECT)
    monkeypatch.setattr(settings, "admin_emails", ADMIN)
    monkeypatch.setattr(settings, "signup_mode", "invite")
    monkeypatch.setattr(auth, "_signing_key", lambda _token: KEY.public_key())
