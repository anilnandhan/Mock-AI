"""API tests (no network, no API keys, no voice model needed)."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app import db as db_module
from app import main, tts
from app.problems import load_problems
from app.config import settings
from tests.auth_helpers import headers, use_test_keys


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(db_module, "engine", engine)  # every module reads the engine from app.db
    monkeypatch.setattr(main, "init_db", lambda: None)
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    monkeypatch.setattr(settings, "tts_enabled", False)  # never download or load the voice model

    def override_db():
        with Session(engine) as s:
            yield s

    main.app.dependency_overrides[db_module.get_db] = override_db
    use_test_keys(monkeypatch)
    with TestClient(main.app) as c:
        c.headers.update(headers())  # signed in as the admin unless a test says otherwise
        yield c
    main.app.dependency_overrides.clear()


def test_problem_files_are_valid():
    problems = load_problems(settings.problems_dir)
    assert "best-time-to-buy-sell-stock" in problems


def test_problems_list_hides_private_fields(client):
    r = client.get("/api/problems")
    assert r.status_code == 200
    assert "best-time-to-buy-sell-stock" in [p["id"] for p in r.json()]
    assert all("topic" not in p for p in r.json())  # the topic would hint at the approach

    s = client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock"}).json()
    assert "reference_solution" not in s["problem"]
    assert "hints" not in s["problem"]
    assert "topic" not in s["problem"]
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
    from app.interview.turn_context import build_turn_text
    from app.models import InterviewSession

    s = InterviewSession(problem_id="best-time-to-buy-sell-stock", last_code_sent="int x;")
    assert "(unchanged since last turn)" in build_turn_text(s, "message", "hi", "int x;")
    assert "int y;" in build_turn_text(s, "message", "hi", "int y;")
    assert "int x;" in build_turn_text(s, "reconnected", "", "int x;", force_code=True)
    assert "<candidate_typed>" in build_turn_text(s, "typed", "use a hashmap", "int x;")


def test_new_candidate_words_get_turn_context_once(client):
    """The call adds time, phase and changed code to the newest candidate message only."""
    from pipecat.processors.aggregators.llm_context import LLMContext

    from app.call import interview_call as voice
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

    from app.call import interview_call as voice
    from app.interview import tracker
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
    message_id = call.record.save("ai", "assistant", "Yes, they can. Try thinking about the minimum so far.")
    asyncio.run(call._track("Yes, they can. Try thinking about the minimum so far.", message_id))

    assert "can prices repeat" in sent[0]["messages"][0]["content"]
    assert sent[0]["output_config"]["format"]["type"] == "json_schema"
    assert call.heard == []
    with Session(db_module.engine) as db:
        s = db.get(InterviewSession, sid)
        assert (s.phase, s.hint_level_max) == ("approach", 1)
        assert json.loads(db.get(Message, message_id).meta_json)["note"] == "asked about duplicates"


def test_hint_pacing_in_turn_context():
    """Ren sees the hints she gave and is held back from giving the next one too soon."""
    from app.interview.turn_context import HintState, hint_lines

    assert "none" in hint_lines(HintState([], 0), 300)[0]
    soon = hint_lines(HintState([(1, 380)], 3), 400)
    assert "level 1 at 06:20" in soon[0] and "Too soon" in soon[1]
    few_tries = hint_lines(HintState([(1, 380)], 1), 600)
    assert "Too soon" in few_tries[1]
    allowed = hint_lines(HintState([(1, 380)], 2), 600)
    assert "may give level 2" in allowed[1]
    assert "All hint levels are used" in hint_lines(HintState([(1, 100), (3, 380)], 5), 900)[1]


def test_hints_come_from_tracked_replies(client):
    """Hint history is read from the tracker's records; the follow-up's hints do not count."""
    import json

    from app.call import interview_call as voice
    from app.models import InterviewSession
    from app.problems import get_problem

    sid = new_session(client)
    with Session(db_module.engine) as db:
        s = db.get(InterviewSession, sid)
        s.phase = "approach"
        db.add(s)
        db.commit()
    call = voice.InterviewCall(sid, get_problem("best-time-to-buy-sell-stock"), connection=None)
    call.record.save("candidate", "user", "no idea")
    call.record.save("ai", "assistant", "Think about the lowest price so far.", meta={"hint_level_given": 1})
    call.record.save("candidate", "user", "still not sure")
    call.record.save("ai", "assistant", "What would you track?", meta={"hint_level_given": 0})
    with Session(db_module.engine) as db:
        hints = call.record.hints(db)
    assert [level for level, _ in hints.given] == [1] and hints.tries_since_last == 1

    with Session(db_module.engine) as db:
        s = db.get(InterviewSession, sid)
        s.phase = "follow_up"
        db.add(s)
        db.commit()
    call.record.save("ai", "assistant", "Try greedy.", meta={"hint_level_given": 2})
    with Session(db_module.engine) as db:
        assert [level for level, _ in call.record.hints(db).given] == [1]
    assert "hints given" not in call._turn_text("message", "ok")  # not shown after the main problem


def test_first_clause_is_spoken_early():
    """Ren's voice starts on her first clause; later text is cut at sentence ends."""
    import asyncio

    from pipecat.utils.text.base_text_aggregator import TextType

    from app.call.services import FirstClauseAggregator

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


def test_silence_check_ins_stop_and_idle_call_closes(client, monkeypatch):
    """Ren stops checking in after a few unanswered check-ins, and closes a call nobody is on."""
    import asyncio
    import time

    from app.call import interview_call as voice
    from app.config import settings
    from app.interview.turn_context import build_turn_text
    from app.models import InterviewSession
    from app.problems import get_problem

    sid = new_session(client)
    call = voice.InterviewCall(sid, get_problem("best-time-to-buy-sell-stock"), connection=None)
    sent: list[tuple[str, str]] = []

    async def fake_send(event, text=""):
        sent.append((event, text))
        call.ending = event == "idle"  # as the real send_event does

    async def one_tick(_secs):
        call.finished = len(sent) > 0 or getattr(call, "_ticks", 0) > 0
        call._ticks = getattr(call, "_ticks", 0) + 1

    monkeypatch.setattr(call, "send_event", fake_send)
    monkeypatch.setattr(asyncio, "sleep", one_tick)

    def tick():
        call.finished, call._ticks = False, 0
        asyncio.run(call.watch())

    now = time.monotonic()
    # The first check-in waits for a silence that fits the phase: longer while they read.
    with Session(db_module.engine) as db:
        assert db.get(InterviewSession, sid).phase in ("intro", "clarify")
    call.last_activity = call.last_candidate = now - 70
    tick()
    assert sent == []
    call.last_activity = call.last_candidate = now - 125
    tick()
    assert sent == [("silence", "125 seconds")]

    # In the dry run, a minute is enough.
    sent.clear()
    call.silence_checks = 0
    with Session(db_module.engine) as db:
        s = db.get(InterviewSession, sid)
        s.phase = "dry_run"
        db.add(s)
        db.commit()
    call.last_activity = call.last_candidate = now - 70
    tick()
    assert sent == [("silence", "70 seconds")]

    sent.clear()
    call.silence_checks = settings.max_silence_checks
    call.last_activity = now - 400  # long silence, but the check-ins are used up
    tick()
    assert sent == []

    call.last_candidate = now - settings.idle_end_seconds - 5  # nobody there for 10 minutes
    tick()
    assert sent == [("idle", "10 minutes")]

    with Session(db_module.engine) as db:
        s = db.get(InterviewSession, sid)
        assert "stepped away" in build_turn_text(s, "idle", "10 minutes", None)


def test_beta_feedback_is_saved_and_replaced(client):
    sid = new_session(client)
    assert client.get(f"/api/sessions/{sid}").json()["beta_feedback_given"] is False
    form = {"understood": 4, "felt_real": 5, "problems": ["slow"], "come_back": "yes", "comments": "  Felt real.  "}
    assert client.post(f"/api/sessions/{sid}/beta-feedback", json=form).status_code == 204
    again = {**form, "felt_real": 3, "problems": ["misheard", "slow", "misheard"], "come_back": "maybe"}
    assert client.post(f"/api/sessions/{sid}/beta-feedback", json=again).status_code == 204
    assert client.get(f"/api/sessions/{sid}").json()["beta_feedback_given"] is True
    with Session(db_module.engine) as db:
        from app.models import BetaFeedback

        row = db.get(BetaFeedback, sid)
        assert (row.felt_real, row.problems, row.come_back, row.comments) == (3, "misheard,slow", "maybe", "Felt real.")
    for bad in ({"felt_real": 6}, {"problems": []}, {"problems": ["other"]}, {"come_back": "sure"}):
        assert client.post(f"/api/sessions/{sid}/beta-feedback", json={**form, **bad}).status_code == 422
    assert client.post("/api/sessions/nope/beta-feedback", json=form).status_code == 404
