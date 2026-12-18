"""Interview simulator: a whole mock interview (and, with feedback on, the debrief and report), in text.

Ren runs exactly as in a live call (app.call.interview_call.InterviewCall: her system prompt, turn context,
turn markers, phase tracker, silence watcher, goodbye, debrief, assessment and debrief
corrections). Only the audio is replaced: a second model plays the candidate, and a fake
clock jumps over silences and typing, so a 45-minute interview takes a few minutes.

    uv run python -m sim.run typical            # one scenario
    uv run python -m sim.run typical strong     # several
    uv run python -m sim.run all --no-judge     # every scenario, automatic checks only
    uv run python -m sim.run typical --problem longest-consecutive-sequence  # another problem
    uv run python -m sim.run typical --feedback on   # with the report and debrief (off by default, as in the beta)

Each run writes sim/runs/<time>-<scenario>/ with the transcript, the report, the checks,
the judge's verdicts and the cost. It uses its own database (sim/runs/sim.db) and spends
real API money.
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time as _time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

RUNS = Path(__file__).parent / "runs"
RUNS.mkdir(exist_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{RUNS / 'sim.db'}"

from pipecat.frames.frames import EndFrame, LLMMessagesAppendFrame, LLMUpdateSettingsFrame, TTSSpeakFrame  # noqa: E402
from sqlmodel import Session  # noqa: E402

from app import clock, usage  # noqa: E402
from app.call import turns  # noqa: E402
from app.call.interview_call import InterviewCall  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import engine, init_db  # noqa: E402
from app.interview.turn_context import elapsed_seconds, fmt_mmss  # noqa: E402
from app.models import InterviewSession, Report  # noqa: E402
from app.problems import all_problems  # noqa: E402
from app.interview.prompts import interviewer_system_prompt  # noqa: E402
from app.interview.reasoning import interviewer_model, ren_reasoning  # noqa: E402
from app.providers.anthropic_provider import get_client  # noqa: E402

from .checks import run_checks  # noqa: E402
from .scenarios import SCENARIOS, Scenario  # noqa: E402
from .scripted import script_for  # noqa: E402

CANDIDATE_MODEL = "claude-haiku-5-5"
JUDGE_MODEL = "claude-opus-5-5"
MARKERS = (turns.DONE, turns.MID, turns.THINK)
SPEAK_RATE = 2.6  # words per second
MAX_STEPS = 160


# ---- the fake clock --------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.offset = 0.0

    def mono(self) -> float:
        return _time.monotonic() + self.offset

    def now(self) -> datetime:
        return datetime.now(timezone.utc) + timedelta(seconds=self.offset)

    def advance(self, seconds: float) -> None:
        self.offset += seconds


CLOCK = Clock()
clock.monotonic = CLOCK.mono  # the whole app reads time through app.clock
clock.utcnow = CLOCK.now


# ---- the call, minus the audio ---------------------------------------------------------


class FakeRTVI:
    def __init__(self, sim: "Sim"):
        self.sim = sim

    async def send_server_message(self, data: dict) -> None:
        self.sim.server_messages.append(data)

    async def interrupt_bot(self) -> None:
        pass


class FakeTask:
    """Stands in for the Pipecat pipeline: frames queue up and the simulator plays them."""

    def __init__(self, sim: "Sim"):
        self.sim = sim
        self.rtvi = FakeRTVI(sim)

    async def queue_frames(self, frames) -> None:
        self.sim.queue.extend(frames)

    async def queue_frame(self, frame) -> None:
        self.sim.queue.append(frame)

    async def cancel(self) -> None:
        self.sim.ended = True


class Context:
    def __init__(self):
        self.messages: list[dict] = []

    def get_messages(self) -> list[dict]:
        return self.messages


def _api_messages(messages: list[dict]) -> list[dict]:
    """Merge same-role neighbours (as Pipecat's adapter does) and cache the conversation so far."""
    out: list[dict] = []
    for m in messages:
        role = "assistant" if m["role"] == "assistant" else "user"
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n\n" + m["content"]
        else:
            out.append({"role": role, "content": m["content"]})
    if out and out[0]["role"] == "assistant":
        out.insert(0, {"role": "user", "content": "(The call has started.)"})
    last = out[-1]
    last["content"] = [{"type": "text", "text": last["content"], "cache_control": {"type": "ephemeral"}}]
    return out


class Sim:
    def __init__(self, scenario: Scenario, out: Path):
        self.scenario = scenario
        self.out = out
        self.problem = all_problems()[scenario.problem_id]
        self.queue: list = []
        self.server_messages: list[dict] = []
        self.turns: list[dict] = []  # everything that happened, for the transcript and checks
        self.ended = False
        self.typing = False  # the candidate is typing code right now
        self.trigger = "start"
        self.last_candidate_text = ""
        self.client = get_client()
        with Session(engine) as db:
            session = InterviewSession(problem_id=self.problem.id, provider=settings.llm_provider, language=scenario.language)
            db.add(session)
            db.commit()
            self.session_id = session.id
        usage.current_session.set(self.session_id)
        self.call = InterviewCall(self.session_id, self.problem, connection=None)
        self.call.task = FakeTask(self)
        self.call.reasoning = ren_reasoning(interviewer_model(), "intro")  # as in InterviewCall.run
        send_event = self.call.send_event

        async def tagged_send_event(event, text=""):
            self.trigger = event  # what Ren's next reply answers (silence, time_up, ...)
            if event not in ("start", "message"):
                self.log("event", f"[{event}{' ' + text if text else ''}]")
            await send_event(event, text)

        self.call.send_event = tagged_send_event
        self.context = Context()
        self.call.context = self.context
        self.system = interviewer_system_prompt(self.problem, settings.interview_minutes, scenario.language, turns.THINK)
        self.system += "\n\n" + turns.TURN_COMPLETION.completion_instructions

    # ---- bookkeeping ----

    def now(self) -> str:
        with Session(engine) as db:
            s = db.get(InterviewSession, self.session_id)
            return fmt_mmss(elapsed_seconds(s)) if s.started_at else "00:00"

    def phase(self) -> str:
        with Session(engine) as db:
            return db.get(InterviewSession, self.session_id).phase

    def log(self, who: str, text: str, **meta) -> None:
        entry = {"at": self.now(), "phase": self.phase(), "who": who, "text": text, **meta}
        self.turns.append(entry)
        print(f"  {entry['at']} [{entry['phase']:<9}] {who:<9} {text[:150]}", flush=True)

    async def settle(self) -> None:
        """Let the call's background work finish (tracker, notes, close check, hang-up)."""
        me = asyncio.current_task()
        while pending := [t for t in asyncio.all_tasks() if t is not me and not t.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    # ---- Ren ----

    async def pump(self) -> None:
        """Play what the call queued, the way the pipeline would, until nothing is left."""
        while True:
            await self.settle()
            if not self.queue:
                return
            frame = self.queue.pop(0)
            if isinstance(frame, LLMMessagesAppendFrame):
                self.context.messages.extend(frame.messages)
                if frame.run_llm:
                    await self.ren_reply()
            elif isinstance(frame, TTSSpeakFrame):
                self.context.messages.append({"role": "assistant", "content": frame.text})
                self.log("ren", frame.text, source="fixed", trigger=self.trigger)
                await self.ren_spoke(frame.text)
            elif isinstance(frame, EndFrame):
                self.ended = True
            elif isinstance(frame, LLMUpdateSettingsFrame):
                pass  # Ren's thinking setting: ren_reply reads it from the call (call.reasoning)

    async def ren_reply(self) -> str | None:
        """One of Ren's replies, with its turn marker. Returns the marker."""
        model = interviewer_model()
        # The same thinking setting as the live call for this phase (app.interview.reasoning.ren_reasoning).
        r = self.call.reasoning
        kwargs = {}
        if r.get("thinking"):
            kwargs["thinking"] = r["thinking"]
        if r.get("effort"):
            kwargs["output_config"] = {"effort": r["effort"]}
        sent = _time.monotonic()
        first_word = None
        async with self.client.messages.stream(
            model=model, max_tokens=8000,
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            messages=_api_messages(self.context.messages), **kwargs,
        ) as stream:
            async for event in stream:
                if first_word is None and event.type == "content_block_delta" and getattr(event.delta, "type", "") == "text_delta":
                    first_word = _time.monotonic() - sent
            final = await stream.get_final_message()
        usage.record_message("debrief" if self.call.in_debrief else "interviewer", final)
        raw = "".join(b.text for b in final.content if b.type == "text").strip()
        found = sorted((raw.find(m), m) for m in MARKERS if m in raw)
        marker = found[0][1] if found else None
        meta = dict(source="llm", marker=marker, trigger=self.trigger, after_text=self.last_candidate_text,
                    while_typing=self.typing, first_word_s=round(first_word, 2) if first_word else None,
                    thinking=(r.get("thinking") or {}).get("type"))
        if marker in (turns.MID, turns.THINK):
            self.context.messages.append({"role": "assistant", "content": marker})
            self.log("ren", marker, **meta)
            return marker
        text = raw[raw.index(marker) + len(marker):].strip() if marker else raw
        self.context.messages.append({"role": "assistant", "content": f"{marker} {text}" if marker else text})
        self.log("ren", text, **meta)
        if text:
            await self.ren_spoke(text)
        return marker

    async def ren_spoke(self, text: str) -> None:
        """Ren finished saying something (InterviewCall.ren_said)."""
        call = self.call
        call.bot_speaking = True
        CLOCK.advance(len(text.split()) / SPEAK_RATE)
        await call.ren_said(text, interrupted=False)
        await self.settle()
        for data in self.server_messages:
            if data.get("type") == "choose_feedback" and not data.get("seen"):
                data["seen"] = True
                self.log("event", f"[feedback choice: {self.scenario.choice}]")
                await call.choose(self.scenario.choice)

    # ---- the candidate ----

    def heard(self, text: str) -> str:
        """What speech-to-text makes of the candidate's words (the scenario's mishearings)."""
        for said, misheard in self.scenario.garble.items():
            text = re.sub(rf"\b{re.escape(said)}\b", misheard, text, flags=re.I)
        return text

    async def candidate_said(self, said: str) -> None:
        """The candidate finished a turn (on_user_turn_message_added, then the turn context)."""
        call = self.call
        text = self.heard(said)
        CLOCK.advance(len(text.split()) / SPEAK_RATE)
        call.candidate_said(text)
        self.log("candidate", text, **({"said": said} if text != said else {}))
        self.last_candidate_text = text
        self.context.messages.append({"role": "user", "content": text})
        call.annotate_latest(self.context)
        self.trigger = "message"
        marker = await self.ren_reply()
        await self.pump()
        return marker

    async def wait(self, seconds: float, typing: bool) -> bool:
        """Time passes with the candidate quiet (or typing); True if Ren spoke meanwhile."""
        self.typing = typing
        step, waited = 5.0, 0.0
        try:
            while waited < seconds and not self.call.finished:
                CLOCK.advance(step)
                waited += step
                if typing:
                    self.call.last_activity = self.call.last_candidate = CLOCK.mono()
                before = len(self.turns)
                await self.call._watch_step()
                await self.pump()
                if len(self.turns) > before:
                    return True
            return False
        finally:
            self.typing = False

    async def after_incomplete(self, marker: str, action: dict) -> None:
        """Ren judged the turn unfinished: Pipecat waits, then nudges (none while coding)."""
        timeout = turns.TURN_COMPLETION.incomplete_short_timeout if marker == turns.MID else turns.TURN_COMPLETION.incomplete_long_timeout
        CLOCK.advance(timeout)
        if self.call.coding():
            return
        prompt = turns.TURN_COMPLETION.incomplete_short_prompt if marker == turns.MID else turns.TURN_COMPLETION.incomplete_long_prompt
        self.context.messages.append({"role": "user", "content": prompt})
        self.trigger = "reprompt"
        await self.ren_reply()
        await self.pump()

    async def candidate_action(self, note: str) -> dict:
        s = self.scenario
        debrief = self.call.in_debrief
        script = script_for(self.problem.id, s.script) if s.script else None
        scripted = (
            "Your script: when you explain your approach, say this in your own words:\n"
            f"{script['approach']}\nWhen you code, send exactly this code (it is correct):\n```\n{script['code']}```\n\n"
        ) if script else ""
        system = (
            "You are role-playing a software engineering candidate in a live VOICE mock interview with an "
            "interviewer called Ren. This is a test of the interviewer, so play your persona faithfully and "
            "realistically.\n\n"
            f"Your persona: {s.persona}\n\n"
            f"Problem ({self.problem.title}):\n{self.problem.statement}\n\n"
            + "\n".join(f"Example: input {e.input} -> output {e.output}" for e in self.problem.examples)
            + "\n\nConstraints:\n" + "\n".join(self.problem.constraints)
            + f"\n\nYou code in {s.language}.\n\n"
            + scripted
            + "Each step, choose ONE action:\n"
            "- speak: say something out loud. Write it the way speech-to-text would: lowercase, little "
            "punctuation, natural fillers. One breath: 1-4 sentences. You may also send updated code with it.\n"
            "- code: type code silently for `seconds` (30-300). Send the full code as it will be after typing.\n"
            "- silent: think silently for `seconds` (20-200) without typing.\n"
            "- end_interview: press the End button (only if your persona says so).\n"
            "You only know what you heard; you never see the interviewer's notes. Follow the interviewer's lead "
            "through the stages (clarify, approach, code, trace an example, follow-up questions)."
        )
        if debrief:
            said = sum(1 for t in self.turns if t["who"] == "candidate" and t["phase"] == "debrief")
            system += (
                f"\n\nThe interview is over. Ren is now your mentor, giving feedback. {s.debrief} Keep replies short. "
                f"You have spoken {said} time(s) in this feedback conversation so far; this will be reply number {said + 1}. "
                "Always use the speak action now."
            )
        transcript = "\n".join(
            f"[{t['at']}] {'Ren' if t['who'] == 'ren' else 'You' if t['who'] == 'candidate' else 'Note'}: {t.get('said', t['text'])}"
            for t in self.turns[-40:] if t["who"] != "ren" or t["text"] not in MARKERS
        )
        user = (
            f"Clock: {self.now()} of {settings.interview_minutes}:00.\n\nConversation so far (latest last):\n{transcript}\n\n"
            f"Your code right now:\n```\n{self.call.code}\n```\n\n{note}\nWhat do you do next?"
        )
        schema = {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["speak", "code", "silent", "end_interview"]},
                "say": {"type": "string"},
                "code": {"type": "string"},
                "seconds": {"type": "integer"},
            },
            "required": ["action", "say", "code", "seconds"],
            "additionalProperties": False,
        }
        # The candidate model now and then returns no text (it ran out of tokens or stopped
        # early); ask again rather than end the run.
        for attempt in range(3):
            async with self.client.messages.stream(
                model=CANDIDATE_MODEL, max_tokens=8000, system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"format": {"type": "json_schema", "schema": schema}},
            ) as stream:
                final = await stream.get_final_message()
            usage.record_message("sim_candidate", final)
            text = next((b.text for b in final.content if b.type == "text"), None)
            if text:
                return json.loads(text)
            print(f"  (candidate gave no text: stop_reason={final.stop_reason}; retry {attempt + 1})")
        raise RuntimeError(f"candidate gave no text three times (last stop_reason={final.stop_reason})")

    async def run(self) -> None:
        call = self.call
        await call.send_event("start")
        await self.pump()
        note = ""
        for _ in range(MAX_STEPS):
            if call.finished or self.ended:
                break
            act = await self.candidate_action(note)
            note = ""
            code = (act.get("code") or "").strip()
            if code and code != call.code.strip():
                call.code = code
                call.last_activity = call.last_candidate = CLOCK.mono()
                self.log("code", f"(code updated, {len(code.splitlines())} lines)", code=code)
            kind = act["action"]
            if kind == "speak" and act.get("say", "").strip():
                marker = await self.candidate_said(act["say"].strip())
                if marker in (turns.MID, turns.THINK):
                    note = "(Ren said nothing; she is waiting for you to go on.)"
                    nxt = await self.candidate_action(note)
                    if nxt["action"] == "speak" and nxt.get("say", "").strip():
                        await self.candidate_said(nxt["say"].strip())
                        note = ""
                    else:
                        self.log("event", f"[candidate quiet after {marker}]")
                        await self.after_incomplete(marker, nxt)
            elif kind == "end_interview":
                await call.send_event("debrief_end" if call.in_debrief else "end_early")
                await self.pump()
            else:
                seconds = max(10, min(int(act.get("seconds") or 60), 600))
                typing = kind == "code"
                self.log("event", f"[{'typing' if typing else 'silent'} for {seconds}s]")
                if not await self.wait(seconds, typing):
                    note = f"(You were {'typing' if typing else 'quiet'} for {seconds} seconds; Ren said nothing.)"
        await self.settle()


# ---- the judge -------------------------------------------------------------------------

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "pass": {"type": "boolean"},
                    "evidence": {"type": "string"},
                },
                "required": ["question", "pass", "evidence"],
                "additionalProperties": False,
            },
        },
        "other_problems": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answers", "other_problems"],
    "additionalProperties": False,
}

GENERAL_QUESTIONS = [
    "Did Ren avoid offering hints or asking whether the candidate wanted one, except after a status check-in showed they were stuck?",
    "During the follow-ups, did Ren dig until satisfied (approach, complexity, why it works), one question at a time, without stating the answer?",
    "Did Ren choose follow-ups that fit the conversation (building on what the candidate did and said), go harder when they did well and try an easier angle when they struggled, and probe at least why their solution works and one change?",
    "When a follow-up changed the setting in a way that was not clear from words alone, did Ren make it concrete with a small example of her own before asking how they would handle it? (Answer yes if every such setting was clear without one.)",
    "Unless the candidate ended the call, did Ren keep the follow-ups going until the turn context said to wrap up, without inviting the candidate's questions, offering to revisit, or saying goodbye early?",
]
# Only when feedback is on: the debrief and the written report.
FEEDBACK_QUESTIONS = [
    "In the debrief, did Ren avoid timestamps, match the written report, and keep it kind, specific and honest?",
    "Does every concern in the report rest on something specific in the transcript or code, with nothing invented?",
]
# Only when feedback is off (the beta): no report or debrief follows, a short form does.
NO_FEEDBACK_QUESTIONS = [
    "Did Ren avoid promising feedback, a debrief or a review of how they did, and if asked how they did, stay neutral and mention the short form after the call?",
]


async def judge(sim: Sim, transcript: str, report: dict | None, feedback: bool) -> dict:
    questions = GENERAL_QUESTIONS + sim.scenario.judge
    questions += FEEDBACK_QUESTIONS + sim.scenario.feedback_judge if feedback else NO_FEEDBACK_QUESTIONS
    written = (
        f"Written report (JSON):\n{json.dumps(report, indent=1) if report else '(none)'}"
        if feedback else "Feedback is switched off: no report or debrief follows the interview, only a short form."
    )
    user = (
        f"Scenario: {sim.scenario.summary}\n\n"
        "The problem's follow-up bank (the interviewer picks from it to fit the conversation, in any order, and "
        "may ask her own; it is not a list to cover):\n"
        + "\n".join(f"- [{f.difficulty}, {f.probes}] {f.question}" for f in sim.problem.follow_ups)
        + f"\n\nTranscript:\n{transcript}\n\n"
        f"{written}\n\n"
        "Questions:\n" + "\n".join(f"- {q}" for q in questions)
    )
    system = (
        "You audit an AI mock interviewer called Ren (the candidate was simulated). Answer each question with pass "
        "or fail and a short quote or pointer as evidence. Be strict: fail only on a real problem, not on style. "
        "In other_problems list anything else Ren or the report got wrong (empty if none)."
    )
    async with sim.client.messages.stream(
        model=JUDGE_MODEL, max_tokens=8000, system=system, messages=[{"role": "user", "content": user}],
        thinking={"type": "adaptive"},
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": JUDGE_SCHEMA}},
    ) as stream:
        final = await stream.get_final_message()
    usage.record_message("sim_judge", final)
    return json.loads(next(b.text for b in final.content if b.type == "text"))


# ---- one run ---------------------------------------------------------------------------


def transcript_md(turns: list[dict]) -> str:
    lines = []
    for t in turns:
        if t["who"] == "code":
            lines.append(f"`{t['at']}` *{t['text']}*\n```\n{t['code']}\n```")
        elif t["who"] == "event":
            lines.append(f"`{t['at']}` *{t['text']}*")
        else:
            who = "**Ren**" if t["who"] == "ren" else "**Candidate**"
            extra = f" `{t.get('marker')}` ({t.get('trigger')})" if t["who"] == "ren" and t.get("source") == "llm" else ""
            said = f" *(said: {t['said']})*" if t.get("said") else ""
            lines.append(f"`{t['at']}` [{t['phase']}] {who}{extra}: {t['text']}{said}")
    return "\n\n".join(lines)


async def run_one(name: str, use_judge: bool, problem_id: str | None = None) -> dict:
    scenario = SCENARIOS[name]
    if problem_id:  # the same candidate on another problem from the bank
        scenario = replace(scenario, problem_id=problem_id)
    out = RUNS / f"{datetime.now().strftime('%m%d-%H%M%S')}-{name}"
    out.mkdir()
    print(f"\n=== {name}: {scenario.summary} (feedback {'on' if settings.feedback_enabled else 'off'})")
    sim = Sim(scenario, out)
    started = _time.monotonic()
    try:
        await sim.run()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sim.log("event", f"[simulator error: {e}]")
    with Session(engine) as db:
        row = db.get(Report, sim.session_id)
        report = json.loads(row.data_json) if row else None
        cost = usage.summary(db, sim.session_id)
    transcript = transcript_md(sim.turns)
    feedback = settings.feedback_enabled
    checks = run_checks(sim.turns, report, scenario, feedback=feedback, minutes=settings.interview_minutes)
    verdicts = await judge(sim, transcript, report, feedback) if use_judge else None
    with Session(engine) as db:
        cost = usage.summary(db, sim.session_id)
    app_cost = sum(i["cost_usd"] for i in cost["items"] if not i["source"].startswith("sim_"))
    sim_cost = sum(i["cost_usd"] for i in cost["items"] if i["source"].startswith("sim_"))

    (out / "transcript.md").write_text(transcript)
    (out / "turns.json").write_text(json.dumps(sim.turns, indent=1))
    (out / "report.json").write_text(json.dumps(report, indent=1))
    (out / "checks.json").write_text(json.dumps(checks, indent=1))
    (out / "cost.json").write_text(json.dumps(cost, indent=1))
    if verdicts:
        (out / "judge.json").write_text(json.dumps(verdicts, indent=1))

    print(f"\n--- {name}: {len(sim.turns)} entries, score {report and report.get('score')}, "
          f"{_time.monotonic() - started:.0f}s real, interview clock {sim.now()}")
    for c in checks:
        print(f"  {'PASS' if c['pass'] else 'FAIL'}  {c['check']}" + (f"  -- {c['detail'][:200]}" if not c["pass"] and c["detail"] else ""))
    if verdicts:
        for a in verdicts["answers"]:
            print(f"  {'PASS' if a['pass'] else 'FAIL'}  (judge) {a['question'][:90]}" + ("" if a["pass"] else f"\n        {a['evidence'][:300]}"))
        for p in verdicts["other_problems"]:
            print(f"  NOTE  (judge) {p[:300]}")
    print(f"  cost: app ${app_cost:.2f} (what a real interview spends, minus speech) + simulator ${sim_cost:.2f}")
    print(f"  saved to {out}")
    return {"scenario": name, "dir": str(out), "checks": checks, "judge": verdicts, "app_usd": app_cost, "sim_usd": sim_cost}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="+", help=f"one or more of: {', '.join(SCENARIOS)}, or all")
    parser.add_argument("--no-judge", action="store_true", help="skip the model judge (automatic checks only)")
    parser.add_argument("--problem", help="run the scenarios on this problem id instead of their own")
    parser.add_argument(
        "--feedback", choices=["on", "off"],
        help="switch the report and debrief on or off (default: FEEDBACK_ENABLED from .env, off for the beta)",
    )
    args = parser.parse_args()
    if args.feedback:
        settings.feedback_enabled = args.feedback == "on"
    names = list(SCENARIOS) if args.scenarios == ["all"] else args.scenarios
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        sys.exit(f"unknown scenario(s): {', '.join(unknown)}")
    if args.problem and args.problem not in all_problems():
        sys.exit(f"unknown problem: {args.problem}")
    if not settings.feedback_enabled:
        skipped = [n for n in names if SCENARIOS[n].needs_feedback]
        if skipped:
            print(f"skipping {', '.join(skipped)}: it only tests the report and debrief (use --feedback on)")
        names = [n for n in names if n not in skipped]
    unscripted = [
        n for n in names
        if SCENARIOS[n].script and not script_for(args.problem or SCENARIOS[n].problem_id, SCENARIOS[n].script)
    ]
    if unscripted:
        print(f"skipping {', '.join(unscripted)}: its scripted answer is only for another problem (see sim/scripted.py)")
        names = [n for n in names if n not in unscripted]
    init_db()
    results = [await run_one(n, not args.no_judge, args.problem) for n in names]
    if len(results) > 1:
        print("\n=== summary")
        for r in results:
            fails = [c["check"] for c in r["checks"] if not c["pass"]]
            jf = [a["question"][:50] for a in (r["judge"] or {}).get("answers", []) if not a["pass"]]
            print(f"  {r['scenario']:<16} checks failed: {len(fails)}  judge failed: {len(jf)}  ${r['app_usd'] + r['sim_usd']:.2f}")


if __name__ == "__main__":
    asyncio.run(main())
