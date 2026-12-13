"""The feedback works from what really happened: the code history, moments in words, corrections."""

import asyncio
import json

from sqlmodel import Session

from app import db as db_module
from app.interview import debrief
from app.report import generate as report
from app.report.record import code_history
from app.models import Message, Report
from tests.test_api import client, new_session  # noqa: F401  (fixture)
from tests.test_debrief import NOTES


def _msg(phase: str, secs: int, code: str | None, kind: str = "candidate", text: str = "") -> Message:
    return Message(session_id="s", role="user", content_json="{}", kind=kind, display_text=text,
                   code_snapshot=code, phase=phase, elapsed_seconds=secs)


BUGGY = "for i:\n    temp[i] = nums[i] + 1\n    temp[i] = nums[i] - 1\n"
FIXED = "for i:\n    temp[i] = nums[i] + 1\n    temp[i] = temp[i] - 1\n"


def test_code_history_shows_the_finished_code_and_later_logic_changes():
    rows = [
        _msg("code", 600, "draft"),
        _msg("code", 800, BUGGY),
        _msg("dry_run", 815, None),
        _msg("dry_run", 900, BUGGY + "// 1 1 2 2\n"),  # a comment while tracing: not a change
        _msg("dry_run", 1020, FIXED + "// 1 1 2 2\n"),
        _msg("follow_up", 1300, FIXED + "// notes on large k\n"),
    ]
    history = code_history(rows)
    assert "when they said it was finished" in history and "(at 13:20)" in history
    assert BUGGY.strip() in history  # the code they called finished, in full
    assert "change to the logic at 17:00" in history
    assert "-    temp[i] = nums[i] - 1" in history and "+    temp[i] = temp[i] - 1" in history
    assert history.count("change to the logic") == 1  # comment-only edits are left out
    assert "draft" not in history


def test_fix_typed_before_the_first_trace_still_shows_the_bug():
    # As in a real call: "done" with buggy code, Ren asks for a trace, and the candidate
    # spots the bug and fixes it before their first dry-run message is saved.
    rows = [
        _msg("code", 340, BUGGY, text="okay i think that's done"),
        _msg("code", 349, None, kind="ai", text="Walk me through it."),
        _msg("dry_run", 383, FIXED, text="wait that's wrong, fixing it"),
        _msg("follow_up", 600, FIXED),
    ]
    history = code_history(rows)
    assert "when they said it was finished (at 05:40)" in history
    assert BUGGY.strip() in history.split("change to the logic")[0]
    assert "change to the logic at 06:23" in history
    assert "+    temp[i] = temp[i] - 1" in history


def test_no_code_history_before_the_dry_run():
    assert code_history([_msg("code", 600, "x = 1")]) == ""


def test_debrief_notes_describe_moments_in_words():
    notes = dict(NOTES, moments=[dict(m, when=w) for m, w in zip(NOTES["moments"], ["Before solving", "Right before coding"])])
    text = debrief.notes_text(notes, "--- the code when the dry run started ---\nx")
    assert "- Before solving (strength)" in text and "03:10" not in text
    assert "check here if they dispute" in text and "the code when the dry run started" in text


def test_debrief_corrections_reach_the_report(client, monkeypatch):  # noqa: F811
    sid = new_session(client)
    with Session(db_module.engine) as db:
        db.add(Report(session_id=sid, data_json=json.dumps(NOTES)))
        db.add(Message(session_id=sid, role="user", content_json="{}", kind="candidate", phase="debrief",
                       display_text="I actually fixed that bug myself while tracing."))
        db.add(Message(session_id=sid, role="assistant", content_json="{}", kind="ai", phase="debrief",
                       display_text="You're right, you caught it yourself."))
        db.commit()
    seen: list[str] = []

    async def fake(assessment_text, debrief_text):
        seen.append(debrief_text)
        return [{"point": "Testing", "correction": "You found and fixed the bug yourself while tracing."}]

    monkeypatch.setattr(debrief, "corrections", fake)
    asyncio.run(report.apply_debrief_corrections(sid))
    assert "Candidate: I actually fixed that bug" in seen[0]
    with Session(db_module.engine) as db:
        data = json.loads(db.get(Report, sid).data_json)
    assert data["corrections"][0]["correction"].startswith("You found and fixed")

    asyncio.run(report.apply_debrief_corrections(sid))  # checked once only
    assert len(seen) == 1
