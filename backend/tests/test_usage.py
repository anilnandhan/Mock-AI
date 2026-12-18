"""The per-mock cost log."""

import asyncio
from types import SimpleNamespace

import pytest
from pipecat.frames.frames import MetricsFrame
from pipecat.metrics.metrics import LLMTokenUsage, LLMUsageMetricsData

from app import usage
from app.config import settings
from app.call.processors import UsageObserver
from tests.test_api import client  # noqa: F401  (fixture)


def test_token_cost_matches_the_price_list():
    # Ren's replies in a real 20-minute mock: about $0.136 on Sonnet 5.5.
    cost = usage.token_cost("claude-sonnet-5-5", 96, 33_124, 346_788, 1_838)
    assert cost == pytest.approx(0.1361, abs=0.0005)
    # A dated model id uses its family's price.
    assert usage.token_cost("claude-opus-5-5-20261101", 1_000_000, 0, 0, 0) == pytest.approx(4.0)
    # Haiku costs 5x for a prompt over 100k tokens.
    assert usage.token_cost("claude-haiku-5-5", 100_001, 0, 0, 0) == pytest.approx(100_001 * 0.10 / 1e6 * 5)
    # A model with no price counts as free (and logs a warning) rather than failing.
    assert usage.token_cost("openai/gpt-oss-120b", 1000, 0, 0, 1000) == 0.0


def test_usage_adds_up_per_session_source_and_model(client, monkeypatch):  # noqa: F811
    sid = client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock"}).json()["id"]
    monkeypatch.setattr(settings, "stt_price_per_hour", 0.45)

    token = usage.current_session.set(sid)
    try:
        message = SimpleNamespace(
            model="claude-haiku-5-5",
            usage=SimpleNamespace(input_tokens=1000, cache_creation_input_tokens=0, cache_read_input_tokens=0, output_tokens=100),
        )
        usage.record_message("tracker", message)
        usage.record_message("tracker", message)
    finally:
        usage.current_session.reset(token)
    usage.record_message("tracker", message)  # no session set: not counted anywhere
    usage.record_stt(sid, 1800)  # half an hour

    cost = client.get(f"/api/sessions/{sid}/cost").json()
    by_source = {i["source"]: i for i in cost["items"]}
    assert by_source["tracker"]["calls"] == 2 and by_source["tracker"]["input_tokens"] == 2000
    assert by_source["stt"]["seconds"] == 1800 and by_source["stt"]["cost_usd"] == pytest.approx(0.225)
    assert [i["source"] for i in cost["items"]] == ["stt", "tracker"]  # listed in a fixed order
    assert cost["total_usd"] == pytest.approx(0.225 + 2 * (1000 * 0.10 + 100 * 0.50) / 1e6, abs=1e-4)

    assert client.get("/api/sessions/nope/cost").status_code == 404


def test_rens_replies_are_counted_once_and_split_interview_from_debrief(client):  # noqa: F811
    sid = client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock"}).json()["id"]
    call = SimpleNamespace(session_id=sid, in_debrief=False)
    observer = UsageObserver(call, "claude-sonnet-5-5")

    def metrics():
        tokens = LLMTokenUsage(prompt_tokens=4, completion_tokens=30, total_tokens=34, cache_read_input_tokens=6000, cache_creation_input_tokens=100)
        return MetricsFrame(data=[LLMUsageMetricsData(processor="llm", model="claude-sonnet-5-5", value=tokens)])

    async def run():
        frame = metrics()
        for _ in range(3):  # the same frame seen at three hops in the pipeline
            await observer.on_push_frame(SimpleNamespace(frame=frame))
        call.in_debrief = True
        await observer.on_push_frame(SimpleNamespace(frame=metrics()))

    asyncio.run(run())
    items = {i["source"]: i for i in client.get(f"/api/sessions/{sid}/cost").json()["items"]}
    assert items["interviewer"]["calls"] == 1 and items["interviewer"]["cache_read_tokens"] == 6000
    assert items["debrief"]["calls"] == 1


def test_speech_to_text_time_is_saved_as_the_call_runs(client, monkeypatch):  # noqa: F811
    """A server stop mid-call must not lose the call's speech-to-text time (the spend cap reads it)."""
    sid = client.post("/api/sessions", json={"problem_id": "best-time-to-buy-sell-stock"}).json()["id"]
    monkeypatch.setattr(settings, "stt_price_per_hour", 0.45)
    now = [1000.0]
    monkeypatch.setattr(usage.clock, "monotonic", lambda: now[0])

    meter = usage.SttMeter(sid)
    for _ in range(3):  # three minutes, saved each minute
        now[0] += 60
        meter.save()
    meter.save()  # the call closes with nothing new: no change

    stt = {i["source"]: i for i in client.get(f"/api/sessions/{sid}/cost").json()["items"]}["stt"]
    assert stt["seconds"] == pytest.approx(180) and stt["calls"] == 1
    assert stt["cost_usd"] == pytest.approx(180 / 3600 * 0.45)


def test_the_meter_saves_every_minute_while_running(monkeypatch):
    saves = []
    meter = usage.SttMeter("s")
    monkeypatch.setattr(meter, "save", lambda: saves.append(1))
    monkeypatch.setattr(usage, "STT_SAVE_SECONDS", 0.01)

    async def run_briefly():
        task = asyncio.create_task(meter.save_every_minute())
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(run_briefly())
    assert len(saves) >= 2
