"""One interview call: what happens in the interview as the candidate and Ren talk.

The pipeline (pipeline.py) moves the audio and tells this class what happened: the
candidate started or finished a turn, Ren finished a reply, the browser sent code, a
typed message or "end". From there this class runs the interview: it saves what each
side says (interview/record.py), tells Ren the time, phase and code each turn, records
the interview state after her replies (the tracker), checks in after silences, and
handles the goodbye, the feedback choice and the debrief. The browser gets phase and
status updates back over the call's data channel, and a page reload rejoins the same
interview.
"""

import asyncio
import json
import logging

from pipecat.frames.frames import (
    EndFrame,
    LLMMessagesAppendFrame,
    LLMUpdateSettingsFrame,
    TTSSpeakFrame,
)
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection

from .. import clock
from ..config import settings
from ..interview import debrief
from ..interview.prompts import PHASE_GUIDE, WRAP_UP_RESERVE_MINUTES, phase_guide
from ..interview.reasoning import interviewer_model, ren_reasoning
from ..interview.record import SessionRecord
from ..interview.tracker import track
from ..interview.turn_context import (
    CLOSING_EVENTS,
    TURN_CONTEXT_TAG,
    TurnEvent,
    build_turn_text,
    debrief_start_text,
    elapsed_seconds,
    fmt_mmss,
    greeting,
)
from ..models import InterviewSession, Message
from ..problems import Problem
from ..report.generate import apply_debrief_corrections, generate_report
from .services import llm_reasoning_settings

log = logging.getLogger("app.voice")

# Minutes past the interview's time limit after which the call is ended even without Ren's goodbye.
HARD_STOP_MINUTES = 15


class InterviewCall:
    def __init__(self, session_id: str, problem: Problem, connection: SmallWebRTCConnection):
        self.session_id = session_id
        self.sid = session_id[:8]
        self.problem = problem
        self.connection = connection
        self.runner_task: asyncio.Task | None = None
        self.task: PipelineWorker | None = None
        self.context: LLMContext | None = None
        self.record = SessionRecord(session_id)
        with self.record.open() as db:
            session = self.record.session(db)
            self.language = session.language
            self.code: str = session.last_code_sent if session.last_code_sent is not None else problem.starter(session.language)
            # After the interview, Ren mentors the candidate for a few minutes (interview/debrief.py).
            self.in_debrief = session.status == "debrief"
        self.code_changed_since_reconnect = False
        self.rejoining = False
        self.heard: list[str] = []  # what the candidate said since Ren's last reply (for the tracker)
        self.track_lock = asyncio.Lock()
        self.ending = False  # the interview is over once Ren finishes speaking
        self.finished = False
        self.time_up_sent = False
        self.last_activity = clock.monotonic()  # anyone's: the candidate's or Ren's (for check-in timing)
        self.last_candidate = clock.monotonic()  # the candidate's own: speech, typing or a code edit
        self.bot_speaking = False
        self.silence_checks = 0  # check-ins since the candidate last spoke
        self.greeting_left = 0  # parts of the opening greeting still to be spoken
        self.greeting_said: list[str] = []
        self.end_reason: str | None = None  # the event that ended the interview (or the debrief)
        self.debrief_started = clock.monotonic()
        self.debrief_opening = False  # Ren's fixed debrief opening is still to be spoken
        self.corrections_checked = False
        # After the goodbye the candidate chooses: talk it through with Ren, or read the report.
        self.choosing = False
        self.choice_started = 0.0
        # The assessment (report.py): the written report and Ren's debrief notes, started at the goodbye.
        self.notes_task: asyncio.Task | None = None
        self.notes_sent = False  # the assessment has reached Ren's conversation
        self.candidate_talking = False
        self.reasoning: dict = {}  # Ren's current thinking setting (ren_reasoning)
        # The phase whose guidance Ren last got in the turn context (prompts.phase_guide). None on a
        # new or rebuilt call, so the current phase's guidance is sent again after a rejoin.
        self.guided_phase: str | None = None

    # ---- what the pipeline tells the call ------------------------------------------

    def load_history(self) -> list[dict]:
        """The conversation so far, for Ren's context; a rejoin when there is any."""
        history, notes_sent = self.record.history()
        self.notes_sent = self.notes_sent or notes_sent
        self.rejoining = bool(history)
        return history

    async def connected(self) -> None:
        await self._send_state()
        await self.send_event("reconnected" if self.rejoining else "start")
        if self.in_debrief and not self.notes_sent:  # rejoined before the assessment reached Ren
            self._start_notes()
            asyncio.create_task(self._send_notes())

    def disconnected(self) -> None:
        self._check_corrections()

    def candidate_started(self) -> None:
        self.candidate_talking = True
        self.last_activity = self.last_candidate = clock.monotonic()

    def candidate_said(self, text: str) -> None:
        """The candidate finished a spoken turn (it reaches Ren through the pipeline)."""
        self.candidate_talking = False
        if text:
            self.silence_checks = 0
            log.info("[%s] candidate: %s", self.sid, text[:300])
            self.record.save("candidate", "user", text, code=self.code)
            self.heard.append(text)
        self.last_activity = self.last_candidate = clock.monotonic()

    async def ren_said(self, text: str, interrupted: bool) -> None:
        """Ren finished speaking a reply (or was cut off)."""
        self.bot_speaking = False
        self.last_activity = clock.monotonic()
        if self.greeting_left:
            # Each part of the greeting arrives as its own turn; keep them as one message.
            self.greeting_said.append(text)
            self.greeting_left -= 1
            if self.greeting_left and not interrupted:
                return
            self.greeting_left = 0
            text = " ".join(t for t in self.greeting_said if t)
            if text:
                log.info("[%s] ren (greeting): %s", self.sid, text[:300])
                self.record.save("ai", "assistant", text)
            await self._set_phase("clarify")
            return
        if text:
            self._after_reply(text, interrupted)

    async def client_message(self, kind: str, data: dict) -> None:
        """A message from the browser over the call's data channel."""
        if kind == "code":
            code = data.get("code")
            if isinstance(code, str) and code != self.code:
                self.code = code[:50_000]
                self.last_activity = self.last_candidate = clock.monotonic()
        elif kind == "typed":
            text = str(data.get("text", "")).strip()[:4000]
            if text:
                self.last_activity = self.last_candidate = clock.monotonic()
                self.silence_checks = 0
                await self.send_event("typed", text)
        elif kind == "end":
            if self.choosing:
                await self.choose("report")
            else:
                await self.send_event("debrief_end" if self.in_debrief else "end_early")
        elif kind == "feedback":
            await self.choose("debrief" if data.get("choice") == "debrief" else "report")
        else:
            log.warning("[%s] unknown client message %r", self.sid, kind)

    def closed(self) -> None:
        """The call is over (hung up, left, or crashed)."""
        if self.choosing:  # they left without choosing: the interview is over either way
            self.choosing = False
            self.record.mark_ended()
        self.finished = True

    # ---- what Ren is told -------------------------------------------------------------

    def annotate_latest(self, context: LLMContext) -> None:
        messages = context.get_messages()
        if not messages:
            return
        last = messages[-1]
        if not isinstance(last, dict) or last.get("role") != "user" or not isinstance(last.get("content"), str):
            return
        text = last["content"]
        if text.startswith(TURN_CONTEXT_TAG) or text.startswith("("):
            return  # already annotated, or a system note
        content = self._turn_text("message", text)
        if self.in_debrief and not self.notes_sent:
            content += "\n" + debrief.NOT_READY
        last["content"] = content

    def _turn_text(self, event: TurnEvent, text: str) -> str:
        with self.record.open() as db:
            session = self.record.session(db)
            hints = self.record.hints(db)  # this turn's words are already saved, so they count as a try
            guide = None
            if session.phase != self.guided_phase and session.phase in PHASE_GUIDE:
                # A phase just started (or the call was rebuilt): send its guidance once.
                guide, self.guided_phase = phase_guide(session.phase), session.phase
            body = build_turn_text(
                session, event, text, self.code, force_code=self.rejoining, hints=hints, guide=guide
            )
            if session.last_code_sent != self.code or self.rejoining:
                session.last_code_sent = self.code
                db.add(session)
                db.commit()
        self.rejoining = False
        return body

    async def send_event(self, event: TurnEvent, text: str = "") -> None:
        """Tell Ren something happened (joined, typed, silence, time up...) and let her answer."""
        if self.finished or not self.task:
            return
        log.info("[%s] event %s %s", self.sid, event, repr(text[:80]) if text else "")
        if event == "start":
            # The clock starts when Ren first speaks, not when the session was made:
            # the pre-call check before joining is not interview time.
            with self.record.open() as db:
                session = self.record.session(db)
                session.started_at = session.phase_started_at = clock.utcnow()
                db.add(session)
                db.commit()
        if event == "typed":
            self.record.save("candidate", "user", text.strip(), code=self.code)
            self.heard.append(f"(typed) {text.strip()}")
        elif event not in ("start", "reconnected"):
            self.record.save("event", "user", f"[{event}]", code=self.code)
        if event in CLOSING_EVENTS:
            self.ending = True
            self.end_reason = event
        if event in ("typed", "end_early", "debrief_end") and self.bot_speaking and self.task.rtvi:
            # Like talking over her: Ren stops, and only what was heard is kept.
            await self.task.rtvi.interrupt_bot()
        content = self._turn_text(event, text)
        if event == "typed":
            content = self._with_resume(content)
        if event == "start":
            parts = greeting(self.problem)
            self.greeting_left, self.greeting_said = len(parts), []
            # Ren's opening line is always the same, so speak it at once instead of
            # waiting for Claude's first reply (about 4 s, since nothing is cached yet).
            # The greeting is added to the conversation like anything Ren says.
            await self.task.queue_frames(
                [
                    LLMMessagesAppendFrame(messages=[{"role": "user", "content": content}], run_llm=False),
                    *[TTSSpeakFrame(text=part) for part in parts],
                ]
            )
            return
        await self.task.queue_frames([LLMMessagesAppendFrame(messages=[{"role": "user", "content": content}], run_llm=True)])

    def coding(self) -> bool:
        """Is the candidate writing their code right now?"""
        return self.record.phase() == "code"

    async def _set_phase(self, phase: str) -> None:
        self.record.set_phase(phase)
        await self._send_state()
        await self._apply_reasoning(phase)
        if phase == "wrap_up":
            # The interview's substance is over: start the report now, so Ren's debrief notes
            # (and the report page) are ready by the time the goodbye is said.
            self._start_notes()

    async def _apply_reasoning(self, phase: str) -> None:
        """Switch Ren's thinking for the phase she is now in (see JUDGING_PHASES)."""
        wanted = ren_reasoning(interviewer_model(), phase)
        if wanted == self.reasoning or not self.task:
            return
        self.reasoning = wanted
        from pipecat.services.anthropic.llm import AnthropicLLMService

        delta = AnthropicLLMService.Settings(**llm_reasoning_settings(interviewer_model(), phase))
        await self.task.queue_frames([LLMUpdateSettingsFrame(delta=delta)])
        log.info("[%s] reasoning for %s: %s", self.sid, phase, wanted)

    async def _notify(self, data: dict) -> None:
        if self.task and self.task.rtvi:
            await self.task.rtvi.send_server_message(data)

    async def _send_state(self) -> None:
        with self.record.open() as db:
            s = self.record.session(db)
            await self._notify({"type": "state", "phase": s.phase, "status": s.status, "hint_level_max": s.hint_level_max})

    # ---- Ren's interview state tool -------------------------------------------------

    async def _track(self, ren_text: str, message_id: int) -> None:
        """Record the interview state after Ren's reply (runs in the background)."""
        heard, self.heard = self.heard, []
        async with self.track_lock:
            with self.record.open() as db:
                session = self.record.session(db)
                phase, elapsed = session.phase, fmt_mmss(elapsed_seconds(session))
                hints = [(level, fmt_mmss(at)) for level, at in self.record.hints(db).given]
                recent = self.record.recent(db, before=message_id)
            state = await track(self.problem, phase, elapsed, heard, ren_text, recent=recent, hints=hints)
            if not state:
                return
            with self.record.open() as db:
                session = self.record.session(db)
                if self._too_early_to_wrap_up(session, state):
                    log.info("[%s] tracker said wrap_up with follow-up time left; staying in follow_up", self.sid)
                    state["phase"] = "follow_up"
                if state["phase"] != session.phase:
                    session.phase = state["phase"]
                    session.phase_started_at = clock.utcnow()
                session.hint_level_max = max(session.hint_level_max, state["hint_level_given"])
                db.add(session)
                message = db.get(Message, message_id)
                if message:
                    message.meta_json = json.dumps(state)
                    db.add(message)
                db.commit()
            log.info(
                "[%s] state phase=%s->%s hint=%s over=%s note=%r",
                self.sid, phase, state["phase"], state["hint_level_given"], state["interview_over"], state["note"],
            )
            await self._send_state()
            await self._apply_reasoning(state["phase"])
            if state["interview_over"]:
                await self._after_goodbye()

    @staticmethod
    def _too_early_to_wrap_up(session: InterviewSession, state: dict) -> bool:
        """The follow-up uses all the time left: only the clock (or Ren's goodbye) ends it."""
        left = settings.interview_minutes * 60 - elapsed_seconds(session) - WRAP_UP_RESERVE_MINUTES * 60
        return session.phase == "follow_up" and state["phase"] == "wrap_up" and left > 0 and not state["interview_over"]

    # ---- ending and the debrief -------------------------------------------------------

    async def _after_goodbye(self) -> None:
        """Ren has said goodbye: offer the feedback choice, or hang up (after the debrief, or when nobody is there)."""
        if self.finished:
            return
        if self.in_debrief or not settings.feedback_enabled or self.end_reason == "idle" or not self.record.candidate_spoke():
            await self._finish()
        else:
            await self._offer_choice()

    async def _offer_choice(self) -> None:
        """Ask the candidate how they want their feedback; Ren's notes are prepared meanwhile."""
        if self.choosing or self.in_debrief:
            return
        self.choosing, self.choice_started = True, clock.monotonic()
        self.ending, self.end_reason = False, None
        with self.record.open() as db:
            session = self.record.session(db)
            session.ended_at = session.ended_at or clock.utcnow()  # the interview clock stops here
            db.add(session)
            db.commit()
        log.info("[%s] interview over; candidate chooses debrief or report", self.sid)
        self._start_notes()
        await self._notify({"type": "choose_feedback"})

    async def choose(self, choice: str) -> None:
        """The candidate's answer to the feedback choice (or the default when they don't pick)."""
        if not self.choosing:
            return
        self.choosing = False
        log.info("[%s] feedback choice: %s", self.sid, choice)
        if choice == "debrief":
            await self._start_debrief()
        else:
            await self._finish()

    def _start_notes(self) -> None:
        if not settings.feedback_enabled:  # beta: no report is written (or paid for)
            return
        if self.notes_task is None:
            self.notes_task = asyncio.create_task(self._prepare_notes(), name=f"debrief-notes-{self.sid}")

    async def _prepare_notes(self) -> dict | None:
        """The assessment, saved as the report; None if it failed (Ren can still talk, the page can retry)."""
        started = clock.monotonic()
        try:
            with self.record.open() as db:
                data = await generate_report(db, self.record.session(db), self.problem)
        except Exception:  # noqa: BLE001
            log.exception("[%s] assessment failed", self.sid)
            return None
        log.info("[%s] assessment ready in %.1fs", self.sid, clock.monotonic() - started)
        return data

    async def _start_debrief(self) -> None:
        """Switch Ren to mentor: she speaks her opening at once, then it is a conversation."""
        if self.in_debrief or not self.task:
            return
        self.in_debrief = True
        self.ending, self.end_reason = False, None
        self.silence_checks = 0
        self.debrief_started = self.last_candidate = self.last_activity = clock.monotonic()
        self._start_notes()
        with self.record.open() as db:
            session = self.record.session(db)
            session.status = "debrief"
            session.phase = "debrief"
            session.phase_started_at = clock.utcnow()
            session.ended_at = session.ended_at or clock.utcnow()
            db.add(session)
            db.commit()
        log.info("[%s] debrief starts", self.sid)
        await self._apply_reasoning("debrief")
        self.record.save("event", "user", "[debrief]", code=self.code)
        await self._send_state()
        self.debrief_opening = True
        await self.task.queue_frames(
            [
                LLMMessagesAppendFrame(messages=[{"role": "user", "content": debrief_start_text()}], run_llm=False),
                TTSSpeakFrame(text=debrief.OPENING),
            ]
        )

    async def _send_notes(self) -> None:
        """Once the assessment is ready, add it to Ren's conversation (it runs in the background)."""
        if self.notes_sent or not self.notes_task:
            return
        notes = await self.notes_task
        if self.notes_sent or not notes or self.finished or not self.task:
            return
        self.notes_sent = True
        self.record.save("event", "user", "[debrief_notes]", meta=notes)
        # Ren leads the debrief: with her notes in hand she starts on the feedback at once,
        # unless someone is speaking, in which case she uses them in her next reply.
        lead = not (self.candidate_talking or self.bot_speaking)
        log.info("[%s] assessment reached Ren%s", self.sid, "; she starts the feedback" if lead else "")
        await self.task.queue_frames(
            [LLMMessagesAppendFrame(messages=[{"role": "user", "content": debrief.notes_text(notes, self.record.code_history())}], run_llm=lead)]
        )

    async def _check_debrief_closed(self, text: str) -> None:
        if await debrief.closed(text):
            log.info("[%s] Ren closed the debrief", self.sid)
            await self._finish()

    def _after_reply(self, text: str, interrupted: bool) -> str:
        """Save one of Ren's replies and start what follows it; returns what was started."""
        log.info("[%s] ren%s: %s", self.sid, " (cut off)" if interrupted else "", text[:300])
        message_id = self.record.save("ai", "assistant", text)
        if self.ending and interrupted:
            return "wait"  # cut off by End / Finish debrief: her goodbye is the reply that follows
        if self.ending:  # time is up or the candidate pressed End: this was the goodbye
            asyncio.create_task(self._after_goodbye())
            return "goodbye"
        if self.in_debrief:
            if self.debrief_opening:
                self.debrief_opening = False
                asyncio.create_task(self._send_notes())
                return "opening"
            asyncio.create_task(self._check_debrief_closed(text))
            return "close_check"
        asyncio.create_task(self._track(text, message_id))
        return "track"

    async def _finish(self) -> None:
        """Ren has said goodbye: close the interview and hang up."""
        if self.finished:
            return
        self.finished = True
        self._check_corrections()
        await asyncio.sleep(1.0)  # let the last words play out
        self.record.mark_ended()
        log.info("[%s] interview over; hanging up", self.sid)
        await self._send_state()
        await self._notify({"type": "ended"})
        await asyncio.sleep(0.5)
        if self.task:
            await self.task.queue_frame(EndFrame())

    def _check_corrections(self) -> None:
        """Once the debrief is over, add the points Ren took back in it to the written report."""
        if self.in_debrief and self.notes_sent and not self.corrections_checked:
            self.corrections_checked = True
            asyncio.create_task(apply_debrief_corrections(self.session_id))

    async def stop(self) -> None:
        if self.task:
            await self.task.cancel()

    # ---- time and silence -----------------------------------------------------------

    async def watch(self) -> None:
        while not self.finished:
            await asyncio.sleep(2)
            await self._watch_step()

    async def _watch_step(self) -> None:
        """One look at the clock: time up, nobody there, or a silence worth a check-in."""
        if self.choosing:
            if clock.monotonic() - self.choice_started >= settings.feedback_choice_seconds:
                await self.choose("report")  # no answer: the written report it is
            return
        if self.in_debrief:
            await self._watch_debrief()
            return
        with self.record.open() as db:
            session = self.record.session(db)
            elapsed, phase = elapsed_seconds(session), session.phase
        if self.time_up_sent and elapsed >= (settings.interview_minutes + HARD_STOP_MINUTES) * 60:
            # Ren should have said goodbye after "time's up"; if she somehow hasn't, end the call
            # anyway so one call can't keep running up cost.
            log.warning("[%s] still open %d minutes after time's up; ending the call", self.sid, HARD_STOP_MINUTES)
            await self._finish()
            return
        if not self.time_up_sent and elapsed >= settings.interview_minutes * 60:
            self.time_up_sent = True
            await self.send_event("time_up")
            return
        if self.bot_speaking or self.ending:
            return
        # Nobody there for a long time: close the call instead of checking in forever.
        away = clock.monotonic() - self.last_candidate
        if away >= settings.idle_end_seconds:
            await self.send_event("idle", f"{round(away / 60)} minutes")
            return
        # Check in after a silence that fits the phase, then wait twice as long each time,
        # and stop after a few unanswered check-ins.
        if self.silence_checks >= settings.max_silence_checks:
            return
        first = settings.silence_check_seconds.get(phase, settings.silence_check_default_seconds)
        limit = min(first * 2**self.silence_checks, 300)
        quiet = clock.monotonic() - self.last_activity
        if quiet > limit:
            self.last_activity = clock.monotonic()
            self.silence_checks += 1
            await self.send_event("silence", f"{round(quiet)} seconds")

    async def _watch_debrief(self) -> None:
        """No check-ins in the debrief: it closes after its time, or when the candidate goes quiet."""
        if self.bot_speaking or self.ending:
            return
        now = clock.monotonic()
        if now - self.debrief_started >= settings.debrief_minutes * 60:
            await self.send_event("debrief_time_up")
        elif now - self.last_candidate >= settings.debrief_idle_seconds:
            await self.send_event("debrief_idle")

