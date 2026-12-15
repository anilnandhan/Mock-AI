"""The mentor debrief after the interview (no network: the model calls are faked)."""

import asyncio
import json
import time
from types import SimpleNamespace

from pipecat.frames.frames import EndFrame, LLMMessagesAppendFrame, TTSSpeakFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from sqlmodel import Session, select

from app import db as db_module
from app.call import interview_call as voice
from app.interview import debrief
from app.config import settings
from app.interview.turn_context import build_turn_text
from app.models import InterviewSession, Message
from app.problems import get_problem
from app.report.record import build_report_input
from tests.test_api import client, new_session  # noqa: F401  (fixture)

NOTES = {
    "code_finished": True,
    "went_well": [
        {"evidence": "Candidate: \"can the array be empty?\"", "time": "03:10", "when": "Before solving", "what": "You asked about empty input before solving.", "read": "Good, you think about edges."},
    ],
    "to_improve": [
        {"evidence": "Candidate: \"okay let me code it\"", "time": "12:40", "when": "Before you started coding", "what": "You started coding before stating the complexity.", "read": "I wasn't sure you knew the cost.", "stronger": "This is one pass, so O of n time and O of 1 space."},
    ],
    "ratings": [
        {"area": "problem_solving", "score": 4, "reason": "Reached the optimal idea."},
        {"area": "follow_up", "score": 0, "reason": "No follow-up was asked."},
    ],
    "score_driver": "Say the complexity before you code.",
    "next_steps": [{"title": "Say the cost first", "why": "You coded before the complexity.", "drill": "On your next three problems, state time and space before typing."}],
    "summary": "You found the one-pass idea after a nudge and coded it cleanly.",
    "intended_approach": "Track the lowest price so far and the best profit, in one pass, O of n time and O of 1 space.",
    "score": 8.0,
}

REAL_SLEEP = asyncio.sleep


class FakeTask:
    rtvi = None

    def __init__(self):
        self.frames = []

    async def queue_frames(self, frames):
        self.frames += list(frames)

    async def queue_frame(self, frame):
        self.frames.append(frame)


def make_call(client, monkeypatch):  # noqa: F811
    async def quick(_secs):
        await REAL_SLEEP(0)

    monkeypatch.setattr(asyncio, "sleep", quick)
    call = voice.InterviewCall(new_session(client), get_problem("best-time-to-buy-sell-stock"), connection=None)
    call.task = FakeTask()
    return call


def session_of(call) -> InterviewSession:
    with Session(db_module.engine) as db:
        return db.get(InterviewSession, call.session_id)


def said_to_ren(frames) -> list[str]:
    return [m["content"] for f in frames if isinstance(f, LLMMessagesAppendFrame) for m in f.messages]


def fake_assessment(monkeypatch, seen: list[str] | None = None, ready: asyncio.Event | None = None):
    """The assessment without a model call (optionally held back until `ready` is set)."""

    async def fake(db, session, problem):
        if seen is not None:
            seen.extend(m.display_text for m in db.exec(select(Message).where(Message.session_id == session.id)).all())
        if ready is not None:
            await ready.wait()
        return NOTES

    monkeypatch.setattr(voice, "generate_report", fake)


def test_goodbye_offers_a_choice_and_report_hangs_up(client, monkeypatch):  # noqa: F811
    call = make_call(client, monkeypatch)
    fake_assessment(monkeypatch)
    call.record.save("candidate", "user", "I would track the minimum price")
    notified: list[dict] = []

    async def fake_notify(data):
        notified.append(data)

    monkeypatch.setattr(call, "_notify", fake_notify)

    async def scenario():
        await call.send_event("end_early")
        await call._after_goodbye()
        assert call.choosing and not call.in_debrief and not call.finished
        assert {"type": "choose_feedback"} in notified
        assert session_of(call).ended_at is not None  # the interview clock stopped
        await call.choose("report")

    asyncio.run(scenario())
    assert call.finished and not call.in_debrief and session_of(call).status == "ended"


def test_debrief_is_a_conversation_with_the_assessment_then_finish_hangs_up(client, monkeypatch):  # noqa: F811
    """Ren opens as a mentor at once, gets the assessment as a private note, and then just talks."""
    call = make_call(client, monkeypatch)
    seen: list[str] = []
    fake_assessment(monkeypatch, seen)
    checked: list[str] = []

    async def fake_closed(text):
        checked.append(text)
        return False

    monkeypatch.setattr(debrief, "closed", fake_closed)
    call.record.save("candidate", "user", "I would track the minimum price")

    async def scenario():
        await call.send_event("end_early")
        await call._after_goodbye()
        await call.choose("debrief")
        s = session_of(call)
        assert (s.status, s.phase) == ("debrief", "debrief")
        assert any(isinstance(f, TTSSpeakFrame) and f.text == debrief.OPENING for f in call.task.frames)
        assert "interviewer hat" in debrief.OPENING and "walk you through how it went" in debrief.OPENING

        assert call._after_reply(debrief.OPENING, interrupted=False) == "opening"
        for _ in range(5):
            await REAL_SLEEP(0)
        notes = [t for t in said_to_ren(call.task.frames) if t.startswith("<assessment>")]
        assert len(notes) == 1 and "Score: 8 out of 10" in notes[0] and "Say the complexity before you code." in notes[0]
        assert "A stronger answer: This is one pass" in notes[0] and "follow-up reasoning not reached" in notes[0]
        assert "(evidence: Candidate:" in notes[0] and "12:40" not in notes[0]  # the evidence, never the times
        assert call.notes_sent
        # Ren leads: with nobody speaking, her notes make her start on the feedback at once.
        sent = [f for f in call.task.frames if isinstance(f, LLMMessagesAppendFrame) and f.messages[0]["content"] == notes[0]]
        assert sent[0].run_llm

        # Their reply goes to Ren as it is: no cue, no "not ready" note.
        context = LLMContext(messages=[{"role": "user", "content": "I think it went okay."}])
        call.annotate_latest(context)
        said = context.get_messages()[-1]["content"]
        assert "I think it went okay." in said and debrief.NOT_READY not in said and "(Feedback" not in said

        assert call._after_reply("That's a fair read. Here's how it looked from my side.", interrupted=False) == "close_check"
        await REAL_SLEEP(0)
        assert checked == ["That's a fair read. Here's how it looked from my side."]

    asyncio.run(scenario())
    assert call.in_debrief and not call.finished
    assert "I would track the minimum price" in seen

    # Rejoining the debrief rebuilds the conversation with the assessment.
    rejoined = voice.InterviewCall(call.session_id, call.problem, connection=None)
    history = [m["content"] for m in rejoined.load_history()]
    assert any("chose to talk it through" in h for h in history) and any("- Before solving: You asked about empty input" in h for h in history)
    assert rejoined.notes_sent

    async def finish():
        await call.send_event("debrief_end")
        assert "Finish debrief" in said_to_ren(call.task.frames)[-1]
        await call._after_goodbye()

    asyncio.run(finish())
    assert call.finished and session_of(call).status == "ended"
    assert isinstance(call.task.frames[-1], EndFrame)


def test_reply_before_the_assessment_is_ready_tells_ren_to_wait(client, monkeypatch):  # noqa: F811
    call = make_call(client, monkeypatch)
    ready = asyncio.Event()
    fake_assessment(monkeypatch, ready=ready)
    call.record.save("candidate", "user", "hello")

    async def scenario():
        call.choosing = True
        await call.choose("debrief")
        call._after_reply(debrief.OPENING, interrupted=False)
        await REAL_SLEEP(0)
        context = LLMContext(messages=[{"role": "user", "content": "Pretty rough, honestly."}])
        call.annotate_latest(context)
        assert debrief.NOT_READY in context.get_messages()[-1]["content"]

        ready.set()
        for _ in range(5):
            await REAL_SLEEP(0)
        assert call.notes_sent
        context = LLMContext(messages=[{"role": "user", "content": "The follow-up."}])
        call.annotate_latest(context)
        assert debrief.NOT_READY not in context.get_messages()[-1]["content"]

    asyncio.run(scenario())


def test_no_debrief_when_nobody_is_there(client, monkeypatch):  # noqa: F811
    """An idle call, or one where the candidate never spoke, just hangs up."""
    call = make_call(client, monkeypatch)
    call.record.save("candidate", "user", "hello")
    call.end_reason = "idle"
    asyncio.run(call._after_goodbye())
    assert call.finished and not call.in_debrief and session_of(call).status == "ended"

    silent = make_call(client, monkeypatch)
    asyncio.run(silent._after_goodbye())
    assert silent.finished and not silent.in_debrief and not silent.choosing

    monkeypatch.setattr(settings, "feedback_enabled", False)
    off = make_call(client, monkeypatch)
    off.record.save("candidate", "user", "hello")
    asyncio.run(off._after_goodbye())
    assert off.finished and not off.in_debrief


def test_debrief_closes_after_its_time_or_silence(client, monkeypatch):  # noqa: F811
    call = make_call(client, monkeypatch)
    call.in_debrief = True
    sent: list[str] = []

    async def fake_send(event, text=""):
        sent.append(event)

    monkeypatch.setattr(call, "send_event", fake_send)
    now = time.monotonic()
    call.debrief_started, call.last_candidate = now - 30, now - 10
    asyncio.run(call._watch_debrief())
    assert sent == []  # no check-ins in the debrief

    call.last_candidate = now - settings.debrief_idle_seconds - 1
    asyncio.run(call._watch_debrief())
    call.debrief_started = now - settings.debrief_minutes * 60 - 1
    asyncio.run(call._watch_debrief())
    assert sent == ["debrief_idle", "debrief_time_up"]


def test_debrief_turn_text_has_no_clock_hints_or_code():
    s = InterviewSession(problem_id="best-time-to-buy-sell-stock", phase="debrief")
    text = build_turn_text(s, "message", "how should I have clarified?", "int x;")
    assert "mentor" in text and "how should I have clarified?" in text
    assert "elapsed" not in text and "hints given" not in text and "int x;" not in text


def test_report_keeps_the_debrief_apart(client):  # noqa: F811
    """The assessment reads the interview only, not the debrief after it."""
    sid = new_session(client)
    with Session(db_module.engine) as db:
        rows = [
            Message(session_id=sid, role="user", content_json='""', kind="candidate", display_text="Can it be empty?", phase="clarify", elapsed_seconds=60),
            Message(session_id=sid, role="assistant", content_json='""', kind="ai", display_text="Thanks, that's all.", phase="wrap_up", elapsed_seconds=600),
            Message(session_id=sid, role="user", content_json='""', kind="event", display_text="[debrief]", phase="debrief", elapsed_seconds=601),
            Message(session_id=sid, role="user", content_json='""', kind="event", display_text="[debrief_notes]", meta_json=json.dumps(NOTES), phase="debrief", elapsed_seconds=610),
            Message(session_id=sid, role="user", content_json='""', kind="candidate", display_text="How do I get faster?", phase="debrief", elapsed_seconds=640),
        ]
        session = db.get(InterviewSession, sid)
    text = build_report_input(session, get_problem("best-time-to-buy-sell-stock"), rows)
    transcript = text[text.index("<transcript>"):text.index("</transcript>")]
    assert "Can it be empty?" in transcript and "How do I get faster?" not in transcript and "debrief" not in transcript
    assert "duration: 10:00" in text
    assert "how it ended: the interviewer closed it" in text

    rows.insert(1, Message(session_id=sid, role="user", content_json='""', kind="event", display_text="[end_early]", phase="clarify", elapsed_seconds=70))
    assert "how it ended: the candidate pressed End" in build_report_input(session, get_problem("best-time-to-buy-sell-stock"), rows)
    assert "How do I get faster?" not in text  # the assessment is made before the debrief


def test_close_check_reads_the_model_answer(monkeypatch):
    class FakeStream:
        def __init__(self, reply):
            self.reply = reply

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get_final_message(self):
            usage = SimpleNamespace(input_tokens=1, output_tokens=1)
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(self.reply))], usage=usage)

    replies = iter([{"closed": True}, {"closed": False}])
    sent: list[dict] = []

    def stream(**kwargs):
        sent.append(kwargs)
        return FakeStream(next(replies))

    monkeypatch.setattr(debrief, "get_client", lambda: SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream))))
    assert asyncio.run(debrief.closed("Good luck out there, bye!")) is True
    assert asyncio.run(debrief.closed("Any other questions?")) is False
    assert sent[0]["model"] == settings.tracker_model


def test_reply_cut_off_by_finish_is_not_the_goodbye(client, monkeypatch):  # noqa: F811
    """Pressing End or Finish mid-reply cuts Ren off; the call waits for her actual goodbye."""
    call = make_call(client, monkeypatch)
    started: list[str] = []

    async def scenario():
        async def fake_after_goodbye():
            started.append("goodbye")

        monkeypatch.setattr(call, "_after_goodbye", fake_after_goodbye)
        call.in_debrief = True
        await call.send_event("debrief_end")
        assert call._after_reply("Thanks for being honest, one good", interrupted=True) == "wait"
        assert call._after_reply("Good luck, bye for now.", interrupted=False) == "goodbye"
        await REAL_SLEEP(0)

    asyncio.run(scenario())
    assert started == ["goodbye"]


def test_two_report_requests_at_once_make_one_report(client, monkeypatch):  # noqa: F811
    """The page may ask twice at once; the second waits for the first instead of failing or paying twice."""
    from app.report import generate as report_module

    sid = new_session(client)
    with Session(db_module.engine) as db:
        db.add(Message(session_id=sid, role="user", content_json='""', kind="candidate", display_text="hi", phase="clarify", elapsed_seconds=5))
        db.commit()
    calls: list[int] = []

    class FakeProvider:
        name = "fake"

        async def generate_json(self, *args):
            calls.append(1)
            await REAL_SLEEP(0.05)
            return {**NOTES, "score": None}

    monkeypatch.setattr(report_module, "get_provider", lambda _name: FakeProvider())

    async def both():
        async def one():
            with Session(db_module.engine) as db:
                return await report_module.generate_report(db, db.get(InterviewSession, sid), get_problem("best-time-to-buy-sell-stock"))

        return await asyncio.gather(one(), one())

    a, b = asyncio.run(both())
    assert a == b and len(calls) == 1
    assert a["score"] == 8.0  # worked out from the ratings, not taken from the model


def test_notes_arriving_while_someone_speaks_wait_for_the_next_reply(client, monkeypatch):  # noqa: F811
    call = make_call(client, monkeypatch)
    fake_assessment(monkeypatch)
    call.record.save("candidate", "user", "hello")

    async def scenario():
        call.choosing = True
        await call.choose("debrief")
        call.candidate_talking = True
        call._after_reply(debrief.OPENING, interrupted=False)
        for _ in range(5):
            await REAL_SLEEP(0)

    asyncio.run(scenario())
    sent = [f for f in call.task.frames if isinstance(f, LLMMessagesAppendFrame) and f.messages[0]["content"].startswith("<assessment>")]
    assert len(sent) == 1 and not sent[0].run_llm


def test_report_starts_when_the_interview_reaches_wrap_up(client, monkeypatch):  # noqa: F811
    call = make_call(client, monkeypatch)
    fake_assessment(monkeypatch)
    call.record.save("candidate", "user", "hello")

    async def scenario():
        await call._set_phase("follow_up")
        assert call.notes_task is None
        await call._set_phase("wrap_up")
        assert call.notes_task is not None
        assert await call.notes_task == NOTES

    asyncio.run(scenario())


def test_notes_are_data_only():
    """How to use the notes is in the debrief guide; the notes themselves hold no instructions."""
    text = debrief.notes_text(NOTES)
    assert text.startswith("<assessment>") and text.endswith("</assessment>")
    for instruction in ("do not", "never", "must", "(Your"):
        assert instruction not in text
    assert "no score: the interview stopped" in debrief.notes_text({**NOTES, "score": None})
    assert debrief.NOT_READY == "<assessment>not ready yet</assessment>"


def test_feedback_off_writes_no_report_and_offers_no_debrief(client, monkeypatch):  # noqa: F811
    """The beta switch: no report is written or paid for, at wrap-up or from the report page."""
    monkeypatch.setattr(settings, "feedback_enabled", False)
    written: list[str] = []
    fake_assessment(monkeypatch, written)
    call = make_call(client, monkeypatch)
    call.record.save("candidate", "user", "hello")
    asyncio.run(call._set_phase("wrap_up"))
    asyncio.run(call._after_goodbye())
    assert call.notes_task is None and not written
    assert call.finished and not call.choosing and not call.in_debrief

    assert client.get(f"/api/sessions/{call.session_id}").json()["feedback_enabled"] is False
    assert client.post(f"/api/sessions/{call.session_id}/report").status_code == 403
