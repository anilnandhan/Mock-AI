"""The live interview call: one Pipecat pipeline per connected candidate.

    browser mic -> WebRTC -> speech-to-text (AssemblyAI) -> turn context (time, phase, code)
        -> Ren (Claude) -> Kokoro voice -> WebRTC -> browser speakers

After the candidate goes quiet, Ren first judges whether they actually finished
(Pipecat's incomplete-turn filter): mid-sentence or "let me think" means she keeps
listening. The browser sends code edits, typed messages and "end" over the call's
data channel; the server sends phase/status updates back the same way. What each
side says is saved as it happens, so the transcript and report work as before,
and a page reload rejoins the same interview.
"""

import asyncio
import json
import logging
import re
import time

from sqlmodel import Session, select

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    EndFrame,
    Frame,
    LLMContextFrame,
    InterruptionFrame,
    LLMMarkerResponseFrame,
    LLMMessagesAppendFrame,
    TTSSpeakFrame,
)
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.utils.types import NOT_GIVEN
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (  # noqa: F401  (used by main.py)
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.turns.user_turn_completion import UserTurnCompletionConfig
from pipecat.utils.text.base_text_aggregator import Aggregation, TextType
from pipecat.utils.text.simple_text_aggregator import SimpleTextAggregator, _LookaheadState
from pipecat.workers.runner import WorkerRunner
from pipecat.turns.user_turn_strategies import (
    FilterIncompleteUserTurnStrategies,
    MergeMode,
    UserTurnStrategiesParams,
)

from . import tts
from .config import settings
from .db import engine
from .interviewer import (
    TURN_CONTEXT_TAG,
    HINT_PHASES,
    HintState,
    TurnEvent,
    build_turn_text,
    elapsed_seconds,
    fmt_mmss,
)
from .models import InterviewSession, Message, utcnow
from .problems import Problem
from .prompts import interviewer_system_prompt
from .providers import DEFAULT_MODELS
from .readiness import call_problem
from .tracker import track

log = logging.getLogger("app.voice")

webrtc = SmallWebRTCRequestHandler()

# Words a DSA candidate says that generic speech models often get wrong.
KEYTERMS = [
    "hashmap", "hash map", "hash set", "two pointers", "sliding window", "prefix sum", "suffix array",
    "suffix max", "prefix max", "binary search", "dynamic programming", "memoization", "big O", "big O of n",
    "big O of n squared", "big O of 1", "O of n", "O of n log n", "O of 1", "time complexity",
    "space complexity", "vector", "unordered_map", "nullptr", "edge case", "dry run", "array", "index",
    "subarray", "substring", "linked list", "binary tree", "graph", "BFS", "DFS", "heap", "stack", "queue",
]


def keyterms_for(problem: Problem) -> list[str]:
    """The general DSA words plus this problem's own (its title and key nouns)."""
    words = [problem.title] + [w for w in re.findall(r"[A-Za-z]+", problem.title) if len(w) > 3]
    extra = {
        "best-time-to-buy-sell-stock": ["buy", "sell", "stock", "profit", "max profit", "min price", "transaction"],
    }.get(problem.id, [])
    seen: dict[str, None] = {}
    for term in KEYTERMS + words + extra:
        seen.setdefault(term, None)
    return list(seen)

# Interview-tuned: candidates pause to think much longer than in small talk.
# The re-prompts start with "(" so they are never mistaken for the candidate's words.
# The marker Ren starts each reply with: finished / stopped mid-sentence / thinking.
# Plain ASCII on purpose: the default ●/◐/○ sometimes arrived garbled ("โ—") from the
# streaming API, so the filter missed it and the garbage could even be spoken.
DONE, MID, THINK = "[ok]", "[mid]", "[wait]"

# Interview-tuned: candidates pause to think much longer than in small talk.
# The re-prompts start with "(" so they are never mistaken for the candidate's words.
TURN_COMPLETION = UserTurnCompletionConfig(
    complete_marker=DONE,
    incomplete_short_marker=MID,
    incomplete_long_marker=THINK,
    incomplete_short_timeout=6.0,
    incomplete_long_timeout=25.0,
    incomplete_short_prompt=(
        f"(The candidate stopped mid-sentence a few seconds ago.) You MUST respond with {DONE} followed by a "
        f"very short, natural nudge to continue, the way an interviewer would, such as \"{DONE} Mm-hm, go on.\" "
        f"Do NOT output {MID} or {THINK}. One short sentence at most. Do not call any tool."
    ),
    incomplete_long_prompt=(
        f"(The candidate has been thinking quietly for a while.) You MUST respond with {DONE} followed by one "
        f"brief, warm sentence inviting them to think out loud, without giving any hint, such as \"{DONE} Take "
        f"your time. Feel free to talk me through what you're considering.\" Do NOT output {MID} or {THINK}. "
        "Do not call any tool."
    ),
)

def greeting(problem: Problem) -> list[str]:
    """Ren's opening line, spoken the moment the candidate joins. The short first part
    gets her voice going in well under a second; the rest is made while it plays."""
    return [
        "Hi, I'm Ren.",
        f"I'll be your interviewer today. The problem, {problem.title}, is on your screen. "
        "Take a moment to read it, and feel free to ask me anything you'd like to clarify.",
    ]


class CallUnavailable(Exception):
    """The call cannot start; the message is safe to show the candidate."""


# One live call per interview: a new connection (page reload) replaces the old one.
_calls: dict[str, "InterviewCall"] = {}


async def handle_offer(session_id: str, problem: Problem, request) -> dict | None:
    """Answer the browser's WebRTC offer and start the call in the background."""
    problem_text = call_problem()
    if problem_text:
        raise CallUnavailable(problem_text)

    async def on_connection(connection: SmallWebRTCConnection):
        old = _calls.get(session_id)
        if old:
            log.info("[%s] new connection replaces the open call", session_id[:8])
            await old.stop()
        call = InterviewCall(session_id, problem, connection)
        _calls[session_id] = call
        task = asyncio.create_task(call.run(), name=f"call-{session_id[:8]}")
        call.runner_task = task

    return await webrtc.handle_web_request(request=request, webrtc_connection_callback=on_connection)


async def handle_ice(request) -> None:
    await webrtc.handle_patch_request(request)


def _make_stt(keyterms: list[str]):
    if settings.stt_provider == "deepgram":
        from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

        return DeepgramFluxSTTService(
            api_key=settings.deepgram_api_key,
            settings=DeepgramFluxSTTService.Settings(model="flux-general-en", keyterm=keyterms),
        )
    from pipecat.services.assemblyai.stt import AssemblyAISTTService

    return AssemblyAISTTService(
        api_key=settings.assemblyai_api_key,
        # AssemblyAI's own model decides when the candidate went quiet.
        vad_force_turn_endpoint=False,
        settings=AssemblyAISTTService.Settings(keyterms_prompt=keyterms),
    )


def _make_llm(system: str):
    """Ren is always Claude in the live call (LLM_PROVIDER only changes the report model)."""
    model = (settings.llm_provider == "anthropic" and settings.interviewer_model) or DEFAULT_MODELS["anthropic"]["interviewer"]
    from pipecat.services.anthropic.llm import AnthropicLLMService

    return AnthropicLLMService(
        api_key=settings.anthropic_api_key,
        settings=AnthropicLLMService.Settings(
            model=model,
            system_instruction=system,
            enable_prompt_caching=True,
            # No up-front thinking: faster, and Ren can't "say" her answer only in her
            # private thinking (Sonnet 5.5 calls this "between_tools").
            thinking=AnthropicLLMService.ThinkingConfig(type="between_tools")
            if model.startswith("claude-sonnet-5-5")
            else NOT_GIVEN,
        ),
    )


# The first clause of a reply, once something follows it: "Right, you make one buy" -> "Right,"
# (at least 4 characters, so a stray "I," or "So," isn't a piece of its own).
FIRST_CLAUSE = re.compile(r"^([\s\S]{4,}?[,;:])\s+\S$")


class FirstClauseAggregator(SimpleTextAggregator):
    """Hands Ren's first clause to the voice as soon as it is written.

    Kokoro makes each piece of text in one go, so the wait before Ren starts talking
    grows with her first sentence (about 0.3 s for a short one, 1.5 s for a long one).
    Speaking the first clause on its own starts her voice sooner; the rest is made
    while it plays. After that, text is cut at sentence ends as usual.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._first_sent = False

    async def aggregate(self, text: str):
        if self._aggregation_type == TextType.TOKEN or self._first_sent:
            async for piece in super().aggregate(text):
                yield piece
            return
        for char in text:
            self._text += char
            result = await self._check_sentence_with_lookahead(char)
            if result:
                self._first_sent = True
                yield result
            elif not self._first_sent and (match := FIRST_CLAUSE.match(self._text)):
                self._first_sent = True
                self._text = self._text[match.end(1):].lstrip()
                self._lookahead_state = _LookaheadState.IDLE
                yield Aggregation(text=match.group(1).strip(), type=TextType.SENTENCE)

    async def flush(self):
        self._first_sent = False  # end of a reply: the next one starts fresh
        return await super().flush()

    async def handle_interruption(self):
        self._first_sent = False
        await super().handle_interruption()

    async def reset(self):
        self._first_sent = False
        await super().reset()


def _make_tts():
    from pipecat.transcriptions.language import Language

    from .voice_timing import TimedKokoroTTSService as KokoroTTSService

    voice_settings = {"voice": settings.tts_voice, "speed": settings.tts_speed}
    if settings.tts_voice.startswith("b"):  # British voices
        voice_settings["language"] = Language.EN_GB
    service = KokoroTTSService(
        model_path=str(tts.model_path()),
        voices_path=str(tts.voices_path()),
        settings=KokoroTTSService.Settings(**voice_settings),
    )
    # Pipecat has no option for this yet, so swap in our aggregator (pipecat-ai==1.17.0).
    service._text_aggregator = FirstClauseAggregator(
        aggregation_type=TextType.SENTENCE, language=service._text_aggregator.language
    )
    return service


class ReplyLogger(FrameProcessor):
    """Logs each of Ren's raw replies with its turn marker, and every interruption.

    Sits right after the LLM. The marker says how Ren judged the candidate's turn:
    [ok] finished, [mid] stopped mid-sentence, [wait] still thinking.
    """

    def __init__(self, call: "InterviewCall"):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMMarkerResponseFrame):
            log.info("[%s] reply marker=%s raw=%r", self._call.sid, frame.marker, frame.raw[:200])
        elif isinstance(frame, InterruptionFrame) and self._call.bot_speaking:
            log.info("[%s] interrupted (the candidate talked over Ren)", self._call.sid)
        await self.push_frame(frame, direction)


class TurnContextAdder(FrameProcessor):
    """Adds the turn context (time, phase, changed code) to each new candidate message.

    Sits between the user aggregator and the LLM. Only the newest message is ever
    touched, and only once, so earlier history is never edited.
    """

    def __init__(self, call: "InterviewCall"):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            self._call.annotate_latest(frame.context)
        await self.push_frame(frame, direction)


class InterviewCall:
    def __init__(self, session_id: str, problem: Problem, connection: SmallWebRTCConnection):
        self.session_id = session_id
        self.sid = session_id[:8]
        self.problem = problem
        self.connection = connection
        self.runner_task: asyncio.Task | None = None
        self.task: PipelineWorker | None = None
        self.context: LLMContext | None = None
        with Session(engine) as db:
            session = db.get(InterviewSession, session_id)
            self.code: str = session.last_code_sent if session.last_code_sent is not None else problem.starter_code
        self.code_changed_since_reconnect = False
        self.rejoining = False
        self.heard: list[str] = []  # what the candidate said since Ren's last reply (for the tracker)
        self.track_lock = asyncio.Lock()
        self.ending = False  # the interview is over once Ren finishes speaking
        self.finished = False
        self.time_up_sent = False
        self.last_activity = time.monotonic()  # anyone's: the candidate's or Ren's (for check-in timing)
        self.last_candidate = time.monotonic()  # the candidate's own: speech, typing or a code edit
        self.bot_speaking = False
        self.silence_checks = 0  # check-ins since the candidate last spoke
        self.greeting_left = 0  # parts of the opening greeting still to be spoken
        self.greeting_said: list[str] = []

    # ---- database -------------------------------------------------------------------

    def _session(self, db: Session) -> InterviewSession:
        return db.get(InterviewSession, self.session_id)

    def _save(self, kind: str, role: str, text: str, code: str | None = None, meta: dict | None = None) -> int:
        with Session(engine) as db:
            session = self._session(db)
            message = Message(
                session_id=self.session_id,
                role=role,
                content_json=json.dumps(text),
                meta_json=json.dumps(meta) if meta else None,
                kind=kind,
                display_text=text,
                code_snapshot=code,
                phase=session.phase,
                elapsed_seconds=elapsed_seconds(session),
            )
            db.add(message)
            db.commit()
            return message.id

    def _history(self) -> list[dict]:
        """The conversation so far as plain messages (used when rejoining)."""
        with Session(engine) as db:
            rows = db.exec(
                select(Message).where(Message.session_id == self.session_id).order_by(Message.id)
            ).all()
        messages = []
        for m in rows:
            if m.kind == "candidate" and m.display_text:
                messages.append({"role": "user", "content": m.display_text})
            elif m.kind == "ai" and m.display_text:
                messages.append({"role": "assistant", "content": m.display_text})
        return messages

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
        last["content"] = self._turn_text("message", text)

    def _hints(self, db: Session) -> HintState:
        """The hints Ren has given (from the tracker's records) and the candidate's turns since."""
        rows = db.exec(
            select(Message).where(Message.session_id == self.session_id).order_by(Message.id)
        ).all()
        given: list[tuple[int, int]] = []
        tries = 0
        for m in rows:
            level = json.loads(m.meta_json).get("hint_level_given", 0) if m.kind == "ai" and m.meta_json else 0
            if level and m.phase in HINT_PHASES:
                given.append((level, m.elapsed_seconds))
                tries = 0
            elif m.kind == "candidate":
                tries += 1
        return HintState(given, tries)

    def _recent(self, db: Session, before: int, limit: int = 8) -> list[str]:
        """The last few things said before a message, oldest first, for the tracker."""
        rows = db.exec(
            select(Message)
            .where(Message.session_id == self.session_id, Message.id < before, Message.kind.in_(("candidate", "ai")))
            .order_by(Message.id.desc())
            .limit(limit)
        ).all()
        rows = list(reversed(rows))
        while rows and rows[-1].kind == "candidate":
            rows.pop()  # said since Ren's last reply: the tracker gets those separately
        who = {"candidate": "Candidate", "ai": "Ren"}
        return [f"{who[m.kind]}: {m.display_text}" for m in rows if m.display_text]

    def _turn_text(self, event: TurnEvent, text: str) -> str:
        with Session(engine) as db:
            session = self._session(db)
            hints = self._hints(db)  # this turn's words are already saved, so they count as a try
            body = build_turn_text(session, event, text, self.code, force_code=self.rejoining, hints=hints)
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
        if event == "typed":
            self._save("candidate", "user", text.strip(), code=self.code)
            self.heard.append(f"(typed) {text.strip()}")
        elif event not in ("start", "reconnected"):
            self._save("event", "user", f"[{event}]", code=self.code)
        if event in ("time_up", "end_early", "idle"):
            self.ending = True
        if event in ("typed", "end_early") and self.bot_speaking and self.task.rtvi:
            # Like talking over her: Ren stops, and only what was heard is kept.
            await self.task.rtvi.interrupt_bot()
        content = self._turn_text(event, text)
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

    async def _set_phase(self, phase: str) -> None:
        with Session(engine) as db:
            session = self._session(db)
            if session.phase != phase:
                session.phase = phase
                session.phase_started_at = utcnow()
                db.add(session)
                db.commit()
        await self._send_state()

    async def _notify(self, data: dict) -> None:
        if self.task and self.task.rtvi:
            await self.task.rtvi.send_server_message(data)

    async def _send_state(self) -> None:
        with Session(engine) as db:
            s = self._session(db)
            await self._notify({"type": "state", "phase": s.phase, "status": s.status, "hint_level_max": s.hint_level_max})

    # ---- Ren's interview state tool -------------------------------------------------

    async def _track(self, ren_text: str, message_id: int) -> None:
        """Record the interview state after Ren's reply (runs in the background)."""
        heard, self.heard = self.heard, []
        async with self.track_lock:
            with Session(engine) as db:
                session = self._session(db)
                phase, elapsed = session.phase, fmt_mmss(elapsed_seconds(session))
                hints = [(level, fmt_mmss(at)) for level, at in self._hints(db).given]
                recent = self._recent(db, before=message_id)
            state = await track(self.problem, phase, elapsed, heard, ren_text, recent=recent, hints=hints)
            if not state:
                return
            with Session(engine) as db:
                session = self._session(db)
                if state["phase"] != session.phase:
                    session.phase = state["phase"]
                    session.phase_started_at = utcnow()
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
            if state["interview_over"]:
                await self._finish()

    # ---- ending ---------------------------------------------------------------------

    async def _finish(self) -> None:
        """Ren has said goodbye: close the interview and hang up."""
        if self.finished:
            return
        self.finished = True
        await asyncio.sleep(1.0)  # let the last words play out
        with Session(engine) as db:
            session = self._session(db)
            if session.status != "ended":
                session.status = "ended"
                session.ended_at = utcnow()
                db.add(session)
                db.commit()
        log.info("[%s] interview over; hanging up", self.sid)
        await self._send_state()
        await self._notify({"type": "ended"})
        await asyncio.sleep(0.5)
        if self.task:
            await self.task.queue_frame(EndFrame())

    async def stop(self) -> None:
        if self.task:
            await self.task.cancel()

    # ---- time and silence -----------------------------------------------------------

    async def _watch(self) -> None:
        total = settings.interview_minutes * 60
        while not self.finished:
            await asyncio.sleep(2)
            with Session(engine) as db:
                elapsed = elapsed_seconds(self._session(db))
            if not self.time_up_sent and elapsed >= total:
                self.time_up_sent = True
                await self.send_event("time_up")
                continue
            if self.bot_speaking or self.ending:
                continue
            # Nobody there for a long time: close the call instead of checking in forever.
            away = time.monotonic() - self.last_candidate
            if away >= settings.idle_end_seconds:
                await self.send_event("idle", f"{round(away / 60)} minutes")
                continue
            # Check in after a minute of silence, then wait twice as long each time,
            # and stop after a few unanswered check-ins.
            if self.silence_checks >= settings.max_silence_checks:
                continue
            limit = min(settings.silence_check_seconds * 2**self.silence_checks, 300)
            quiet = time.monotonic() - self.last_activity
            if quiet > limit:
                self.last_activity = time.monotonic()
                self.silence_checks += 1
                await self.send_event("silence", f"{round(quiet)} seconds")

    # ---- the pipeline ---------------------------------------------------------------

    async def run(self) -> None:
        transport = SmallWebRTCTransport(
            webrtc_connection=self.connection,
            params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
        )
        system = interviewer_system_prompt(self.problem, settings.interview_minutes)
        llm = _make_llm(system)

        history = self._history()
        self.rejoining = bool(history)
        self.context = LLMContext(messages=history)

        turn_options = {}
        if settings.filter_incomplete_turns:
            turn_options = {
                "user_turn_strategies": FilterIncompleteUserTurnStrategies(config=TURN_COMPLETION),
                "user_turn_strategies_params": UserTurnStrategiesParams(stop_merge_mode=MergeMode.EXTEND),
            }
        aggregators = LLMContextAggregatorPair(
            self.context,
            user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(), **turn_options),
        )
        pipeline = Pipeline(
            [
                transport.input(),
                _make_stt(keyterms_for(self.problem)),
                aggregators.user(),
                TurnContextAdder(self),
                llm,
                ReplyLogger(self),
                _make_tts(),
                transport.output(),
                aggregators.assistant(),
            ]
        )
        latency = UserBotLatencyObserver()
        self.task = task = PipelineWorker(
            pipeline,
            params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
            observers=[latency],
            idle_timeout_secs=None,
        )

        @latency.event_handler("on_latency_measured")
        async def on_latency(_observer, seconds):
            log.info("[%s] you stopped -> Ren started: %.2fs", self.sid, seconds)

        @latency.event_handler("on_latency_breakdown")
        async def on_breakdown(_observer, breakdown):
            log.debug("[%s] latency: %s", self.sid, " | ".join(x.strip() for x in breakdown.turn_contribution_lines()))

        @aggregators.user().event_handler("on_user_turn_started")
        async def on_user_started(_aggregator, *_args):
            self.last_activity = self.last_candidate = time.monotonic()

        @aggregators.user().event_handler("on_user_turn_message_added")
        async def on_user_message(_aggregator, message):
            text = (message.content or "").strip()
            if text:
                self.silence_checks = 0
                log.info("[%s] candidate: %s", self.sid, text[:300])
                self._save("candidate", "user", text, code=self.code)
                self.heard.append(text)
            self.last_activity = self.last_candidate = time.monotonic()

        @aggregators.assistant().event_handler("on_assistant_turn_started")
        async def on_ren_started(_aggregator, *_args):
            self.bot_speaking = True

        @aggregators.assistant().event_handler("on_assistant_turn_stopped")
        async def on_ren_message(_aggregator, message):
            self.bot_speaking = False
            self.last_activity = time.monotonic()
            text = (message.content or "").strip()
            if self.greeting_left:
                # Each part of the greeting arrives as its own turn; keep them as one message.
                self.greeting_said.append(text)
                self.greeting_left -= 1
                if self.greeting_left and not message.interrupted:
                    return
                self.greeting_left = 0
                text = " ".join(t for t in self.greeting_said if t)
                if text:
                    log.info("[%s] ren (greeting): %s", self.sid, text[:300])
                    self._save("ai", "assistant", text)
                await self._set_phase("clarify")
                return
            if not text:
                return
            log.info("[%s] ren%s: %s", self.sid, " (cut off)" if message.interrupted else "", text[:300])
            message_id = self._save("ai", "assistant", text)
            if self.ending:  # time is up or the candidate pressed End: this was the goodbye
                asyncio.create_task(self._finish())
            else:
                asyncio.create_task(self._track(text, message_id))

        @transport.event_handler("on_client_connected")
        async def on_connected(_transport, _client):
            log.info("[%s] candidate connected (speech-to-text: %s)", self.sid, settings.stt_provider)
            await self._send_state()
            await self.send_event("reconnected" if self.rejoining else "start")

        @transport.event_handler("on_client_disconnected")
        async def on_disconnected(_transport, _client):
            log.info("[%s] candidate disconnected", self.sid)
            await task.cancel()

        @task.rtvi.event_handler("on_client_message")
        async def on_client_message(_rtvi, msg):
            data = msg.data if isinstance(msg.data, dict) else {}
            if msg.type == "code":
                code = data.get("code")
                if isinstance(code, str) and code != self.code:
                    self.code = code[:50_000]
                    self.last_activity = self.last_candidate = time.monotonic()
            elif msg.type == "typed":
                text = str(data.get("text", "")).strip()[:4000]
                if text:
                    self.last_activity = self.last_candidate = time.monotonic()
                    self.silence_checks = 0
                    await self.send_event("typed", text)
            elif msg.type == "end":
                await self.send_event("end_early")
            else:
                log.warning("[%s] unknown client message %r", self.sid, msg.type)

        watcher = asyncio.create_task(self._watch(), name=f"watch-{self.sid}")
        try:
            runner = WorkerRunner(handle_sigint=False)
            await runner.add_workers(task)
            await runner.run()
        except Exception:
            log.exception("[%s] call crashed", self.sid)
        finally:
            self.finished = True
            watcher.cancel()
            if _calls.get(self.session_id) is self:
                del _calls[self.session_id]
            log.info("[%s] call closed", self.sid)
