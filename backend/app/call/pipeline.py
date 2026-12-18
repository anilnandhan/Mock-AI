"""Ren's live pipeline: one per connected candidate.

    browser mic -> WebRTC -> speech-to-text (AssemblyAI) -> turn context (time, phase, code)
        -> Ren (Claude) -> Kokoro voice -> WebRTC -> browser speakers

The pipeline only moves audio and text. What the interview does with them (saving what
was said, phases, check-ins, the goodbye and the debrief) is InterviewCall's job; the
event handlers here just tell it what happened.
"""

import asyncio
import logging

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.turns.user_turn_strategies import MergeMode, UserTurnStrategiesParams
from pipecat.workers.runner import WorkerRunner

from .. import usage
from ..config import settings
from ..interview.prompts import interviewer_system_prompt
from ..interview.reasoning import interviewer_model, ren_reasoning
from .interview_call import InterviewCall
from .processors import ReplyLogger, TurnContextAdder, UsageObserver
from .services import make_llm, make_stt, make_tts
from .turns import THINK, TURN_COMPLETION, CodingAwareTurnStrategies, keyterms_for

log = logging.getLogger("app.voice")


async def run(call: InterviewCall) -> None:
    """Build the pipeline for this call and run it until the call ends."""
    transport = SmallWebRTCTransport(
        webrtc_connection=call.connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    usage.current_session.set(call.session_id)  # model calls made during the call count towards it
    system = interviewer_system_prompt(
        call.problem, settings.interview_minutes, call.language, THINK if settings.filter_incomplete_turns else None
    )
    phase = call.record.phase()
    llm = make_llm(system, phase)
    call.reasoning = ren_reasoning(interviewer_model(), phase)
    call.context = LLMContext(messages=call.load_history())

    turn_options = {}
    if settings.filter_incomplete_turns:
        turn_options = {
            "user_turn_strategies": CodingAwareTurnStrategies(
                config=TURN_COMPLETION, last_active=lambda: call.last_candidate, coding=call.coding
            ),
            "user_turn_strategies_params": UserTurnStrategiesParams(stop_merge_mode=MergeMode.EXTEND),
        }
    aggregators = LLMContextAggregatorPair(
        call.context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(), **turn_options),
    )
    pipeline = Pipeline(
        [
            transport.input(),  # 1. audio from the browser
            make_stt(keyterms_for(call.problem, call.language)),  # 2. audio -> text
            aggregators.user(),  # 3. gather words into a turn; decide when it is done
            TurnContextAdder(call),  # 4. add time, phase, hints and code to the turn
            llm,  # 5. Ren writes her reply
            ReplyLogger(call),  # 6. log the turn marker and interruptions
            make_tts(),  # 7. text -> Ren's voice
            transport.output(),  # 8. audio to the browser
            aggregators.assistant(),  # 9. save what Ren said into the conversation
        ]
    )
    latency = UserBotLatencyObserver()
    call.task = task = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=[latency, UsageObserver(call, interviewer_model())],
        idle_timeout_secs=None,
    )

    # The handlers only tell the call what happened; InterviewCall decides what to do.

    @latency.event_handler("on_latency_measured")
    async def on_latency(_observer, seconds):
        log.info("[%s] you stopped -> Ren started: %.2fs", call.sid, seconds)

    @latency.event_handler("on_latency_breakdown")
    async def on_breakdown(_observer, breakdown):
        log.debug("[%s] latency: %s", call.sid, " | ".join(x.strip() for x in breakdown.turn_contribution_lines()))

    @aggregators.user().event_handler("on_user_turn_started")
    async def on_user_started(_aggregator, *_args):
        call.candidate_started()

    @aggregators.user().event_handler("on_user_turn_message_added")
    async def on_user_message(_aggregator, message):
        call.candidate_said((message.content or "").strip())

    @aggregators.assistant().event_handler("on_assistant_turn_started")
    async def on_ren_started(_aggregator, *_args):
        call.bot_speaking = True

    @aggregators.assistant().event_handler("on_assistant_turn_stopped")
    async def on_ren_message(_aggregator, message):
        await call.ren_said((message.content or "").strip(), message.interrupted)

    @transport.event_handler("on_client_connected")
    async def on_connected(_transport, _client):
        log.info("[%s] candidate connected (speech-to-text: %s)", call.sid, settings.stt_provider)
        await call.connected()

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(_transport, _client):
        log.info("[%s] candidate disconnected", call.sid)
        call.disconnected()
        await task.cancel()

    @task.rtvi.event_handler("on_client_message")
    async def on_client_message(_rtvi, msg):
        await call.client_message(msg.type, msg.data if isinstance(msg.data, dict) else {})

    watcher = asyncio.create_task(call.watch(), name=f"watch-{call.sid}")
    stt = usage.SttMeter(call.session_id)  # speech-to-text is billed for as long as its connection is open
    stt_saver = asyncio.create_task(stt.save_every_minute(), name=f"stt-{call.sid}")
    try:
        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(task)
        await runner.run()
    except Exception:
        log.exception("[%s] call crashed", call.sid)
    finally:
        call.closed()
        watcher.cancel()
        stt_saver.cancel()
        stt.save()
        usage.log_summary(call.session_id, "for the call")
        log.info("[%s] call closed", call.sid)
