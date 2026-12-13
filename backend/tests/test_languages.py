"""Interviews in C++, Java or Python."""

from sqlalchemy import create_engine, inspect, text

from app import db as db_module
from app.interview.prompts import interviewer_system_prompt
from app.problems import LANGUAGES, all_problems, get_problem
from app.report.record import build_report_input
from app.models import InterviewSession
from tests.test_api import client  # noqa: F401  (fixture)


def test_every_problem_has_starter_code_in_every_language():
    for problem in all_problems().values():
        assert set(problem.starter_code) == set(LANGUAGES), problem.id
        assert all(code.strip() for code in problem.starter_code.values()), problem.id


def test_a_session_keeps_its_language_and_starts_with_that_code(client):  # noqa: F811
    s = client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock", "language": "python"}).json()
    assert (s["language"], s["language_name"]) == ("python", "Python")
    assert "def maxProfit" in s["code"]
    again = client.get(f"/api/sessions/{s['id']}").json()
    assert again["language"] == "python"

    default = client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock"}).json()
    assert default["language"] == "cpp" and "vector<int>" in default["code"]

    bad = client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock", "language": "rust"})
    assert bad.status_code == 422


def test_ren_and_the_report_know_the_language():
    problem = get_problem("best-time-to-buy-sell-stock")
    java = interviewer_system_prompt(problem, 45, "java")
    assert "problem in Java in a shared editor" in java and "help with Java syntax" in java
    assert "int[] prices" in java and "C++ syntax" not in java

    session = InterviewSession(problem_id=problem.id, language="java")
    record = build_report_input(session, problem, [])
    assert "language: Java" in record and "int[] prices" in record  # starter code stands in when nothing was written


def test_an_older_database_gets_the_language_column(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:  # a session table from before languages existed
        conn.execute(text(
            "CREATE TABLE interviewsession (id VARCHAR PRIMARY KEY, problem_id VARCHAR NOT NULL, provider VARCHAR NOT NULL, "
            "phase VARCHAR NOT NULL, phase_started_at DATETIME NOT NULL, hint_level_max INTEGER NOT NULL, status VARCHAR NOT NULL, "
            "started_at DATETIME NOT NULL, ended_at DATETIME, pending_tool_use_ids VARCHAR NOT NULL, last_code_sent VARCHAR)"
        ))
        conn.execute(text("INSERT INTO interviewsession VALUES ('old', 'best-time-to-buy-sell-stock', 'anthropic', 'code', '2026-01-01', 0, 'ended', '2026-01-01', NULL, '[]', NULL)"))
    monkeypatch.setattr(db_module, "engine", engine)
    db_module.init_db()
    assert "language" in {c["name"] for c in inspect(engine).get_columns("interviewsession")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT language FROM interviewsession WHERE id = 'old'")).scalar() == "cpp"
