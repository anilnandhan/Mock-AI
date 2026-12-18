"""Sign-in, the invite list, own interviews only, and the limits on starting a mock."""

import asyncio
import time
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from app import db as db_module
from app import limits
from app.config import settings
from app.models import AccessRequest, Invite, Message, UsageRecord
from tests.auth_helpers import ADMIN, OTHER_KEY, headers, token
from tests.test_api import client, new_session  # noqa: F401  (fixture)

STOCK = {"problem_id": "best-time-to-buy-sell-stock"}
ANN, BOB, EVE = "ann@example.com", "bob@example.com", "eve@example.com"


def _invite(*emails):
    with Session(db_module.engine) as db:
        for e in emails:
            db.add(Invite(email=e, added_by="test"))
        db.commit()


def _join(session_id: str):
    """Mark an interview's call as started (the first thing said in it is saved)."""
    with Session(db_module.engine) as db:
        db.add(Message(session_id=session_id, role="assistant", content_json="[]", kind="ai", phase="intro"))
        db.commit()


def _end(session_id: str):
    from app.models import InterviewSession

    with Session(db_module.engine) as db:
        s = db.get(InterviewSession, session_id)
        s.status = "ended"
        db.add(s)
        db.commit()


def _start(client, email) -> str:  # noqa: F811
    r = client.post("/api/sessions", json=STOCK, headers=headers(email))
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---- who is calling ------------------------------------------------------------------------


PRIVATE = [
    ("get", "/api/me"),
    ("post", "/api/sessions"),
    ("get", "/api/sessions/x"),
    ("get", "/api/sessions/x/cost"),
    ("post", "/api/sessions/x/beta-feedback"),
    ("post", "/api/sessions/x/offer"),
    ("patch", "/api/sessions/x/offer"),
    ("post", "/api/client-log"),
    ("get", "/api/admin/invites"),
]


@pytest.mark.parametrize(
    "auth",
    [
        None,
        "Bearer not-a-token",
        f"Bearer {token(exp=int(time.time()) - 3600)}",  # expired
        f"Bearer {token(aud='someone-elses-project')}",
        f"Bearer {token(iss='https://securetoken.google.com/someone-elses-project')}",
        f"Bearer {token(key=OTHER_KEY)}",  # not signed by Google
        f"Bearer {token(email_verified=False)}",
    ],
)
def test_private_routes_need_a_valid_sign_in(client, auth):  # noqa: F811
    client.headers.pop("Authorization")
    for method, path in PRIVATE:
        r = client.request(method, path, json={}, headers={"Authorization": auth} if auth else {})
        assert r.status_code == 401, (method, path, r.status_code)


def test_public_routes_stay_open(client):  # noqa: F811
    client.headers.pop("Authorization")
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/problems").status_code == 200


def test_without_a_firebase_project_nothing_private_is_open(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "firebase_project_id", None)
    assert client.get("/api/me").status_code == 503
    assert client.post("/api/sessions", json=STOCK).status_code == 503


def test_me_says_who_is_admin_invited_or_waiting(client):  # noqa: F811
    _invite(ANN)
    assert client.get("/api/me").json()["access"] == "admin"
    me = client.get("/api/me", headers=headers(ANN)).json()
    assert me["access"] == "invited" and me["daily_limit"] == settings.daily_mock_limit and me["mocks_today"] == 0
    assert client.get("/api/me", headers=headers(EVE)).json()["access"] == "waiting"
    assert client.get("/api/me", headers=headers(ADMIN.upper())).json()["access"] == "admin"  # case-insensitive


# ---- the invite list -----------------------------------------------------------------------


def test_someone_not_invited_is_refused_everywhere_and_becomes_a_request(client):  # noqa: F811
    sid = new_session(client)
    assert client.post("/api/sessions", json=STOCK, headers=headers(EVE)).status_code == 403
    assert client.get(f"/api/sessions/{sid}", headers=headers(EVE)).status_code == 403
    with Session(db_module.engine) as db:
        assert db.get(AccessRequest, EVE).name == "Eve"
    requests = client.get("/api/admin/invites").json()["requests"]
    assert [r["email"] for r in requests] == [EVE]


def test_approving_a_request_lets_them_in_and_removing_an_invite_shuts_them_out(client):  # noqa: F811
    client.get("/api/me", headers=headers(EVE))  # signs in: an access request
    assert client.post("/api/admin/invites", json={"email": " Eve@Example.com "}).status_code == 204
    listing = client.get("/api/admin/invites").json()
    assert listing["requests"] == [] and [i["email"] for i in listing["invited"]] == [EVE]
    assert listing["invited"][0]["signed_in"] and listing["invited"][0]["added_by"] == ADMIN
    sid = _start(client, EVE)

    assert client.delete(f"/api/admin/invites/{EVE}").status_code == 204
    assert client.get(f"/api/sessions/{sid}", headers=headers(EVE)).status_code == 403
    assert client.post("/api/sessions", json=STOCK, headers=headers(EVE)).status_code == 403


def test_only_admins_manage_invites_and_see_cost(client):  # noqa: F811
    _invite(ANN)
    sid = _start(client, ANN)
    h = headers(ANN)
    assert client.get("/api/admin/invites", headers=h).status_code == 403
    assert client.post("/api/admin/invites", json={"email": BOB}, headers=h).status_code == 403
    assert client.delete(f"/api/admin/invites/{ANN}", headers=h).status_code == 403
    assert client.get(f"/api/sessions/{sid}/cost", headers=h).status_code == 403
    assert client.get(f"/api/sessions/{sid}/cost").status_code == 200
    assert client.post("/api/admin/invites", json={"email": "not an email"}).status_code == 422


def test_open_sign_up_lets_anyone_signed_in_start(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "signup_mode", "open")
    _start(client, EVE)


# ---- own interviews only -------------------------------------------------------------------


def test_another_users_interview_is_not_found_on_every_route(client):  # noqa: F811
    _invite(ANN, BOB)
    sid = _start(client, ANN)
    bob = headers(BOB)
    form = {"understood": 4, "felt_real": 4, "problems": ["none"], "come_back": "yes", "comments": ""}
    for method, path, body in [
        ("get", f"/api/sessions/{sid}", None),
        ("post", f"/api/sessions/{sid}/beta-feedback", form),
        ("post", f"/api/sessions/{sid}/report", None),
        ("post", f"/api/sessions/{sid}/offer", {"sdp": "v=0", "type": "offer"}),
        ("patch", f"/api/sessions/{sid}/offer", {"pc_id": "x", "candidates": []}),
    ]:
        r = client.request(method, path, json=body, headers=bob)
        assert r.status_code == 404, (method, path, r.status_code)
    assert client.get(f"/api/sessions/{sid}", headers=headers(ANN)).status_code == 200
    assert client.get(f"/api/sessions/{sid}").status_code == 200  # admins can open any


def test_interviews_from_before_sign_in_are_admin_only(client):  # noqa: F811
    from app.models import InterviewSession

    _invite(ANN)
    with Session(db_module.engine) as db:
        old = InterviewSession(problem_id=STOCK["problem_id"])
        db.add(old)
        db.commit()
        sid = old.id
    assert client.get(f"/api/sessions/{sid}", headers=headers(ANN)).status_code == 404
    assert client.get(f"/api/sessions/{sid}").status_code == 200


# ---- limits --------------------------------------------------------------------------------


def test_the_daily_limit_counts_started_mocks_and_spares_admins(client):  # noqa: F811
    _invite(ANN)
    for _ in range(settings.daily_mock_limit):
        sid = _start(client, ANN)
        _join(sid)
        _end(sid)
    r = client.post("/api/sessions", json=STOCK, headers=headers(ANN))
    assert r.status_code == 429 and "tomorrow" in r.json()["detail"]
    assert client.get("/api/me", headers=headers(ANN)).json()["mocks_today"] == settings.daily_mock_limit
    for _ in range(settings.daily_mock_limit + 1):  # the admin has no limit
        sid = new_session(client)
        _join(sid)
        _end(sid)


def test_choosing_a_problem_and_leaving_costs_no_mock(client):  # noqa: F811
    _invite(ANN)
    for _ in range(settings.daily_mock_limit + 2):  # never joined: neither counted nor "in progress"
        _start(client, ANN)
    assert client.get("/api/me", headers=headers(ANN)).json()["mocks_today"] == 0


def test_an_interview_in_progress_sends_them_back_to_it(client):  # noqa: F811
    _invite(ANN)
    sid = _start(client, ANN)
    _join(sid)
    r = client.post("/api/sessions", json=STOCK, headers=headers(ANN))
    assert r.status_code == 409 and r.json()["detail"]["session_id"] == sid
    assert client.get("/api/me", headers=headers(ANN)).json()["unfinished_session_id"] == sid


def test_joining_a_call_checks_the_limits_again(client, monkeypatch):  # noqa: F811
    _invite(ANN)
    sids = [_start(client, ANN) for _ in range(settings.daily_mock_limit + 1)]  # all made before any call
    for sid in sids[:-1]:
        _join(sid)
        _end(sid)
    r = client.post(f"/api/sessions/{sids[-1]}/offer", json={"sdp": "v=0", "type": "offer"}, headers=headers(ANN))
    assert r.status_code == 429


def test_the_spend_cap_pauses_new_mocks_and_counts_running_calls(client, monkeypatch):  # noqa: F811
    _invite(ANN)
    sid = new_session(client)
    cap = settings.monthly_spend_cap_usd
    with Session(db_module.engine) as db:
        db.add(UsageRecord(session_id=sid, source="interviewer", model="m", cost_usd=cap - 1.0))
        db.commit()
    _start(client, ANN)  # $1 under the cap: fine
    monkeypatch.setattr(limits, "running_calls", lambda: 1)  # one call running: its reserve tips it over
    r = client.post("/api/sessions", json=STOCK, headers=headers(ANN))
    assert r.status_code == 503 and "next month" in r.json()["detail"]
    assert client.get("/api/me", headers=headers(ANN)).json()["paused"]


def test_the_day_starts_at_midnight_india_time(monkeypatch):
    from app import clock

    monkeypatch.setattr(clock, "utcnow", lambda: datetime(2026, 12, 18, 19, 0, tzinfo=timezone.utc))  # 00:30 IST, 19th
    assert limits.day_start() == datetime(2026, 12, 18, 18, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "utcnow", lambda: datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc))  # 23:30 IST, 18th
    assert limits.day_start() == datetime(2026, 12, 17, 18, 30, tzinfo=timezone.utc)
    assert limits.month_start() == datetime(2026, 11, 30, 18, 30, tzinfo=timezone.utc)


# ---- the database and the call -------------------------------------------------------------


def test_older_databases_get_the_owner_columns(monkeypatch):
    from sqlalchemy import inspect, text
    from sqlmodel import create_engine

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE interviewsession (id VARCHAR PRIMARY KEY, problem_id VARCHAR)"))
    monkeypatch.setattr(db_module, "engine", engine)
    db_module._add_missing_columns()
    columns = {c["name"] for c in inspect(engine).get_columns("interviewsession")}
    assert {"user_id", "created_at", "language"} <= columns


def test_a_call_ends_even_if_ren_never_says_goodbye(client, monkeypatch):  # noqa: F811
    from app.call import interview_call as voice
    from app.problems import get_problem

    call = voice.InterviewCall(new_session(client), get_problem(STOCK["problem_id"]), connection=None)
    finished = []

    async def finish():
        finished.append(True)

    monkeypatch.setattr(call, "_finish", finish)
    call.time_up_sent = True
    monkeypatch.setattr(voice, "elapsed_seconds", lambda s: (settings.interview_minutes + 5) * 60)
    asyncio.run(call._watch_step())
    assert not finished  # a few minutes over: Ren is still closing
    monkeypatch.setattr(voice, "elapsed_seconds", lambda s: (settings.interview_minutes + voice.HARD_STOP_MINUTES) * 60)
    asyncio.run(call._watch_step())
    assert finished
