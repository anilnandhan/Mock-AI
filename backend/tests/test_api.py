"""API tests (no network, no API keys, no voice model needed)."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app import db as db_module
from app import main, tts
from app.problems import load_problems
from app.config import settings


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(db_module, "engine", engine)
    from app import voice

    monkeypatch.setattr(voice, "engine", engine)
    monkeypatch.setattr(main, "init_db", lambda: None)
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    monkeypatch.setattr(settings, "tts_enabled", False)  # never download or load the voice model

    def override_db():
        with Session(engine) as s:
            yield s

    main.app.dependency_overrides[main.get_db] = override_db
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


def test_problem_files_are_valid():
    problems = load_problems(settings.problems_dir)
    assert "best-time-to-buy-sell-stock" in problems


def test_problems_list_hides_private_fields(client):
    r = client.get("/api/problems")
    assert r.status_code == 200
    assert r.json()[0]["id"] == "best-time-to-buy-sell-stock"

    s = client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock"}).json()
    assert "reference_solution" not in s["problem"]
    assert "hints" not in s["problem"]
    assert s["problem"]["starter_code"]


def test_client_log_is_written(client, caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="client"):
        r = client.post(
            "/api/client-log",
            json={"session_id": "abcdef123456", "entries": [{"t": "10:00:00.000", "msg": "mic: heard", "data": {"text": "hi"}}]},
        )
    assert r.status_code == 204
    assert "[abcdef12] 10:00:00.000 mic: heard" in caplog.text


def new_session(client) -> str:
    return client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock"}).json()["id"]


OFFER = {"sdp": "v=0", "type": "offer"}


def test_call_refused_while_voice_downloads(client, monkeypatch):
    monkeypatch.setattr(tts, "_state", "loading")
    r = client.post(f"/api/sessions/{new_session(client)}/offer", json=OFFER)
    assert r.status_code == 503
    assert "still downloading" in r.json()["detail"]


def test_call_refused_without_speech_to_text_key(client, monkeypatch):
    monkeypatch.setattr(tts, "_state", "ready")
    monkeypatch.setattr(settings, "anthropic_api_key", "test")
    monkeypatch.setattr(settings, "stt_provider", "assemblyai")
    monkeypatch.setattr(settings, "assemblyai_api_key", None)
    r = client.post(f"/api/sessions/{new_session(client)}/offer", json=OFFER)
    assert r.status_code == 503
    assert "ASSEMBLYAI_API_KEY" in r.json()["detail"]


def test_call_refused_after_interview_ended(client):
    from app.models import InterviewSession

    sid = new_session(client)
    with Session(db_module.engine) as db:
        s = db.get(InterviewSession, sid)
        s.status = "ended"
        db.add(s)
        db.commit()
    assert client.post(f"/api/sessions/{sid}/offer", json=OFFER).status_code == 409


def test_turn_text_includes_code_only_when_changed():
    from app.interviewer import build_turn_text
    from app.models import InterviewSession

    s = InterviewSession(problem_id="best-time-to-buy-sell-stock", last_code_sent="int x;")
    assert "(unchanged since last turn)" in build_turn_text(s, "message", "hi", "int x;")
    assert "int y;" in build_turn_text(s, "message", "hi", "int y;")
    assert "int x;" in build_turn_text(s, "reconnected", "", "int x;", force_code=True)
    assert "<candidate_typed>" in build_turn_text(s, "typed", "use a hashmap", "int x;")


def test_new_candidate_words_get_turn_context_once(client):
    """The call adds time, phase and changed code to the newest candidate message only."""
    from pipecat.processors.aggregators.llm_context import LLMContext

    from app import voice
    from app.problems import get_problem

    sid = new_session(client)
    call = voice.InterviewCall(sid, get_problem("best-time-to-buy-sell-stock"), connection=None)
    call.code = "int maxProfit() { return 0; }"
    context = LLMContext(
        messages=[
            {"role": "assistant", "content": "Hi, I'm Ren."},
            {"role": "user", "content": "can the array be empty"},
        ]
    )
    call.annotate_latest(context)
    first = context.get_messages()[-1]["content"]
    assert first.startswith("<turn_context>")
    assert "can the array be empty" in first and "int maxProfit()" in first

    call.annotate_latest(context)  # never annotated twice
    assert context.get_messages()[-1]["content"] == first

    context.add_message({"role": "user", "content": "and what about one price"})
    call.annotate_latest(context)
    assert "(unchanged since last turn)" in context.get_messages()[-1]["content"]

    context.add_message({"role": "developer", "content": "(The candidate stopped mid-sentence.)"})
    call.annotate_latest(context)  # system re-prompts are left alone
    assert context.get_messages()[-1]["content"] == "(The candidate stopped mid-sentence.)"


def test_tracker_records_state_after_rens_reply(client, monkeypatch):
    """Ren only talks; a background model records phase, hints and notes from each exchange."""
    import asyncio
    import json
    from types import SimpleNamespace

    from app import tracker, voice
    from app.models import InterviewSession, Message
    from app.problems import get_problem

    sent: list[dict] = []
    state = {"phase": "approach", "hint_level_given": 1, "interview_over": False, "note": "asked about duplicates"}

    class FakeStream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get_final_message(self):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(state))])

    def stream(**kwargs):
        sent.append(kwargs)
        return FakeStream()

    monkeypatch.setattr(tracker, "get_client", lambda: SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream))))

    sid = new_session(client)
    call = voice.InterviewCall(sid, get_problem("best-time-to-buy-sell-stock"), connection=None)
    call.heard = ["can prices repeat"]
    message_id = call._save("ai", "assistant", "Yes, they can. Try thinking about the minimum so far.")
    asyncio.run(call._track("Yes, they can. Try thinking about the minimum so far.", message_id))

    assert "can prices repeat" in sent[0]["messages"][0]["content"]
    assert sent[0]["output_config"]["format"]["type"] == "json_schema"
    assert call.heard == []
    with Session(db_module.engine) as db:
        s = db.get(InterviewSession, sid)
        assert (s.phase, s.hint_level_max) == ("approach", 1)
        assert json.loads(db.get(Message, message_id).meta_json)["note"] == "asked about duplicates"


def test_first_clause_is_spoken_early():
    """Ren's voice starts on her first clause; later text is cut at sentence ends."""
    import asyncio

    from pipecat.utils.text.base_text_aggregator import TextType

    from app.voice import FirstClauseAggregator

    async def pieces(chunks: list[str]) -> list[str]:
        agg = FirstClauseAggregator(aggregation_type=TextType.SENTENCE)
        out = [p.text for c in chunks async for p in agg.aggregate(c)]
        rest = await agg.flush()
        return out + ([rest.text] if rest and rest.text else [])

    assert asyncio.run(pieces(["Right, you buy once", " and sell later, for profit. Okay?"])) == [
        "Right,", "you buy once and sell later, for profit.", "Okay?",
    ]
    assert asyncio.run(pieces(["Good question. The array, as given, is never empty."])) == [
        "Good question.", "The array, as given, is never empty.",
    ]
