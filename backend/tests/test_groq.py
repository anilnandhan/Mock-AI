"""Groq report tests with a fake Groq client (no network, no API key needed)."""

import json
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from app import db as db_module
from app.config import settings
from app.models import Message
from app.providers import groq_provider
from tests.test_api import client  # noqa: F401  (fixture)

REPORT = {
    "code_finished": True,
    "went_well": [{"evidence": "Candidate: can it be empty", "time": "01:00", "when": "Early on", "what": "Clarified", "read": "Good"}],
    "to_improve": [],
    "ratings": [{"area": "problem_solving", "score": 9, "reason": "r"}, {"area": "follow_up", "score": -1, "reason": "r"}],
    "score_driver": "Trace before saying done.",
    "next_steps": [],
    "summary": "It went well.",
    "intended_approach": "One pass.",
}


class FakeGroq:
    def __init__(self, reply: dict):
        self.reply = reply
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append(json.loads(json.dumps(kwargs)))
        msg = SimpleNamespace(content=json.dumps(self.reply))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")])


@pytest.fixture
def groq_client(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "llm_provider", "groq")
    return client


def interview_with_answer(c) -> str:
    sid = c.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock"}).json()["id"]
    with Session(db_module.engine) as db:
        db.add(Message(session_id=sid, role="assistant", content_json='"Hi"', kind="ai", display_text="Hi, I'm Ren.",
                       meta_json=json.dumps({"phase": "clarify", "hint_level_given": 0, "interview_over": False,
                                             "note": "asked about edge cases"}), phase="intro"))
        db.add(Message(session_id=sid, role="user", content_json='"q"', kind="candidate",
                       display_text="Can it be empty?", code_snapshot="int x;", phase="clarify"))
        db.commit()
    return sid


def test_groq_report(groq_client, monkeypatch):
    fake = FakeGroq(REPORT)
    monkeypatch.setattr(groq_provider, "get_client", lambda: fake)
    sid = interview_with_answer(groq_client)

    report = groq_client.post(f"/api/sessions/{sid}/report").json()
    assert report["summary"] == "It went well."
    assert [x["score"] for x in report["ratings"]] == [5, 0]  # clamped into 0-5
    assert report["score"] == 10  # from the clamped ratings; follow-ups not reached
    schema = fake.calls[0]["response_format"]["json_schema"]
    assert schema["strict"] is True
    assert "enum" not in schema["schema"]["properties"]["ratings"]["items"]["properties"]["score"]
    sent = fake.calls[0]["messages"][1]["content"]
    assert "asked about edge cases" in sent and "Can it be empty?" in sent
    # The interview is closed once the report is asked for.
    assert groq_client.get(f"/api/sessions/{sid}").json()["status"] == "ended"


def test_groq_missing_key_message(groq_client, monkeypatch):
    class Broken(FakeGroq):
        async def _create(self, **kwargs):
            import groq

            raise groq.GroqError("The api_key client option must be set")

    monkeypatch.setattr(groq_provider, "get_client", lambda: Broken({}))
    sid = interview_with_answer(groq_client)
    r = groq_client.post(f"/api/sessions/{sid}/report")
    assert r.status_code == 422
    assert "GROQ_API_KEY" in r.json()["detail"]
