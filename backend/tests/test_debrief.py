"""The mentor debrief after the interview (no network: the model calls are faked)."""

import asyncio
import json
import time
from types import SimpleNamespace

from pipecat.frames.frames import EndFrame, LLMMessagesAppendFrame, TTSSpeakFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from sqlmodel import Session

from app import db as db_module
from app import debrief, voice
from app.config import settings
from app.interviewer import build_turn_text
from app.models import InterviewSession, Message
from app.problems import get_problem
from app.report import build_report_input
from tests.test_api import client, new_session  # noqa: F401  (fixture)

NOTES = {
    "overall": "You reached the optimal idea with one hint.",
    "did_well": [{"time": "03:10", "what": "You asked about empty input before solving."}],
    "improve": [{"time": "12:40", "what": "You started coding before stating the complexity. Say it out loud before you type."}],
    "suggestions": ["Practice Maximum Subarray, which uses the same best-so-far pattern."],
    "intended_approach": "Track the lowest price so far and the best profit, in one pass, O of n time and O of 1 space.",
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

    monkeypatch.setattr(voice.asyncio, "sleep", quick)
    call = voice.InterviewCall(new_session(client), get_problem("best-time-to-buy-sell-stock"), connection=None)
    call.task = FakeTask()
    return call


def session_of(call) -> InterviewSession:
    with Session(db_module.engine) as db:
        return db.get(InterviewSession, call.session_id)


def said_to_ren(frames) -> list[str]:
    return [m["content"] for f in frames if isinstance(f, LLMMessagesAppendFrame) for m in f.messages]


def cues(frames) -> list[str]:
    return [t for t in said_to_ren(frames) if t.startswith("(Feedback, part")]


def test_goodbye_offers_a_choice_and_report_hangs_up(client, monkeypatch):  # noqa: F811
    call = make_call(client, monkeypatch)
    monkeypatch.setattr(debrief, "assess", lambda *a: _notes())
    call._save("candidate", "user", "I would track the minimum price")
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


async def _notes():
    return NOTES


def test_debrief_gives_feedback_part_by_part_then_finish_hangs_up(client, monkeypatch):  # noqa: F811
    """Ren congratulates, then gives what went well, what to improve and suggestions, one after another."""
    call = make_call(client, monkeypatch)
    seen: list[str] = []

    async def fake_assess(session, problem, rows):
        seen.extend(m.display_text for m in rows)
        return NOTES

    monkeypatch.setattr(debrief, "assess", fake_assess)
    call._save("candidate", "user", "I would track the minimum price")

    async def scenario():
        await call.send_event("end_early")
        await call._after_goodbye()
        await call.choose("debrief")
        s = session_of(call)
        assert (s.status, s.phase) == ("debrief", "debrief")
        assert any(isinstance(f, TTSSpeakFrame) and f.text == debrief.OPENING for f in call.task.frames)
        assert cues(call.task.frames) == []  # nothing until the opening has been spoken

        assert call._after_reply(debrief.OPENING, interrupted=False) == "opening"
        for _ in range(5):
            await REAL_SLEEP(0)
        texts = said_to_ren(call.task.frames)
        assert any("Practice Maximum Subarray" in t for t in texts)  # the notes reached Ren first
        assert len(cues(call.task.frames)) == 1 and "part 1 of 3" in cues(call.task.frames)[0]

        assert call._after_reply("You clarified well.", interrupted=False) == "feedback"
        for _ in range(5):
            await REAL_SLEEP(0)
        assert "part 2 of 3" in cues(call.task.frames)[-1]
        assert call._after_reply("Work on stating complexity.", interrupted=False) == "feedback"
        for _ in range(5):
            await REAL_SLEEP(0)
        assert "part 3 of 3" in cues(call.task.frames)[-1]
        assert not call.feedback_left

    asyncio.run(scenario())
    assert call.in_debrief and not call.finished
    assert "I would track the minimum price" in seen

    # Rejoining the debrief rebuilds the conversation with the notes.
    history = [m["content"] for m in call._history()]
    assert any("chose to talk through their feedback" in h for h in history) and any("at 03:10" in h for h in history)

    async def finish():
        await call.send_event("debrief_end")
        assert "Finish debrief" in said_to_ren(call.task.frames)[-1]
        await call._after_goodbye()

    asyncio.run(finish())
    assert call.finished and session_of(call).status == "ended"
    assert isinstance(call.task.frames[-1], EndFrame)


def test_cutting_in_during_feedback_answers_and_finishes_that_part_in_one_reply(client, monkeypatch):  # noqa: F811
    call = make_call(client, monkeypatch)
    monkeypatch.setattr(debrief, "assess", lambda *a: _notes())
    call._save("candidate", "user", "hello")

    async def scenario():
        call.choosing = True
        await call.choose("debrief")
        call._after_reply(debrief.OPENING, interrupted=False)
        for _ in range(5):
            await REAL_SLEEP(0)
        assert call.feedback_part == "did_well"
        # The candidate talks over Ren: no next part while they speak.
        call.candidate_talking = True
        assert call._after_reply("You clarified", interrupted=True) == "feedback"
        assert call.feedback_left[0] == "did_well" and call.feedback_part is None
        call.candidate_talking = False
        # Their question arrives: Ren is told to answer it and finish the part in the same reply.
        context = LLMContext(messages=[{"role": "user", "content": "Why does that matter?"}])
        call.annotate_latest(context)
        asked = context.get_messages()[-1]["content"]
        assert "Why does that matter?" in asked and "part 1 of 3" in asked and "cut you off" in asked
        assert call.feedback_part == "did_well" and call.feedback_left == ["improve", "suggestions"]
        # After that reply she goes straight on to the next part, not the same one again.
        assert call._after_reply("Good question. And to finish: ...", interrupted=False) == "feedback"
        for _ in range(5):
            await REAL_SLEEP(0)
        assert "part 2 of 3" in cues(call.task.frames)[-1]
        assert sum("part 1 of 3" in c for c in cues(call.task.frames)) == 1

    asyncio.run(scenario())


def test_no_debrief_when_nobody_is_there(client, monkeypatch):  # noqa: F811
    """An idle call, or one where the candidate never spoke, just hangs up."""
    call = make_call(client, monkeypatch)
    call._save("candidate", "user", "hello")
    call.end_reason = "idle"
    asyncio.run(call._after_goodbye())
    assert call.finished and not call.in_debrief and session_of(call).status == "ended"

    silent = make_call(client, monkeypatch)
    asyncio.run(silent._after_goodbye())
    assert silent.finished and not silent.in_debrief and not silent.choosing

    monkeypatch.setattr(settings, "debrief_enabled", False)
    off = make_call(client, monkeypatch)
    off._save("candidate", "user", "hello")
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
    """The debrief is shown to the report model separately, not as part of the interview."""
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
    assert "<debrief_conversation>" in text and "[10:40] Candidate: How do I get faster?" in text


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
    from app import report as report_module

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
            return {"did_well": [], "verdict": "close"}

    monkeypatch.setattr(report_module, "get_provider", lambda _name: FakeProvider())

    async def both():
        async def one():
            with Session(db_module.engine) as db:
                return await report_module.generate_report(db, db.get(InterviewSession, sid), get_problem("best-time-to-buy-sell-stock"))

        return await asyncio.gather(one(), one())

    a, b = asyncio.run(both())
    assert a == b and len(calls) == 1
