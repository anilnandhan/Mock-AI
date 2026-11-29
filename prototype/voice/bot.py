"""Voice prototype: talk to Ren over WebRTC through a Pipecat pipeline.

Compares two speech-to-text providers, each using its own end-of-turn detection:

    STT=deepgram    uv run bot.py -t webrtc      # Deepgram Flux
    STT=assemblyai  uv run bot.py -t webrtc      # AssemblyAI Universal-3 realtime

Then open http://localhost:7860/client in Chrome (headphones recommended).

Pipeline: WebRTC in -> speech-to-text (+ end of turn) -> Ren (Claude) -> Kokoro voice -> WebRTC out.
Every turn is logged to logs/<provider>-<time>.jsonl for comparison (see compare.py).
"""

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent.parent / "backend"
load_dotenv(BACKEND / ".env")

from pipecat.audio.vad.silero import SileroVADAnalyzer  # noqa: E402
from pipecat.frames.frames import LLMRunFrame  # noqa: E402
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver  # noqa: E402
from pipecat.pipeline.pipeline import Pipeline  # noqa: E402
from pipecat.pipeline.runner import PipelineRunner  # noqa: E402
from pipecat.pipeline.worker import PipelineParams, PipelineTask  # noqa: E402
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.processors.aggregators.llm_response_universal import (  # noqa: E402
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments  # noqa: E402
from pipecat.services.anthropic.llm import AnthropicLLMService  # noqa: E402
from pipecat.services.kokoro.tts import KokoroTTSService  # noqa: E402
from pipecat.transports.base_transport import TransportParams  # noqa: E402
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport  # noqa: E402
from pipecat.turns.user_turn_completion import UserTurnCompletionConfig  # noqa: E402
from pipecat.turns.user_turn_strategies import (  # noqa: E402
    FilterIncompleteUserTurnStrategies,
    MergeMode,
    UserTurnStrategiesParams,
)

PROVIDER = os.getenv("STT", "assemblyai").strip().lower()
# Let Ren decide whether a pause is the end of your answer (FILTER=0 turns it off).
FILTER_INCOMPLETE = os.getenv("FILTER", "1") != "0"

# Interview-tuned: candidates pause to think far longer than in small talk.
TURN_COMPLETION = UserTurnCompletionConfig(
    incomplete_short_timeout=6.0,
    incomplete_long_timeout=25.0,
    incomplete_short_prompt=(
        "The candidate stopped mid-sentence a few seconds ago. You MUST respond with ● followed by "
        "a very short, natural nudge to continue, the way an interviewer would, such as "
        "\"● Mm-hm, go on.\" Do NOT output ◐ or ○. One short sentence at most."
    ),
    incomplete_long_prompt=(
        "The candidate has been thinking quietly for a while. You MUST respond with ● followed by "
        "one brief, warm sentence inviting them to think out loud, without giving any hint, such as "
        "\"● Take your time. Feel free to talk me through what you're considering.\" "
        "Do NOT output ◐ or ○."
    ),
)
PROBLEM_ID = os.getenv("PROBLEM", "best-time-to-buy-sell-stock")
VOICE = os.getenv("TTS_VOICE", "af_heart")

# Words a DSA candidate says that generic speech models often get wrong.
KEYTERMS = [
    "hashmap", "hash map", "hash set", "two pointers", "sliding window", "prefix sum",
    "binary search", "dynamic programming", "memoization", "O of n", "O of n log n",
    "O of n squared", "O of 1", "big O", "big O of n", "big O of n squared", "big O of 1",
    "suffix array", "suffix max", "prefix max", "time complexity", "space complexity", "max profit",
    "min price", "vector", "unordered_map", "nullptr", "edge case", "dry run",
]


def ren_system_prompt() -> str:
    """Ren's real interviewer prompt and problem, minus the state-reporting tool (not used here)."""
    sys.path.insert(0, str(BACKEND))
    from app.problems import get_problem  # type: ignore
    from app.prompts import interviewer_system_prompt  # type: ignore

    problem = get_problem(PROBLEM_ID)
    if problem is None:
        raise SystemExit(f"Unknown problem {PROBLEM_ID!r}")
    prompt = interviewer_system_prompt(problem, 45)
    # Drop the "# Reporting state" section; this prototype has no update_interview tool.
    prompt = re.sub(r"# Reporting state\n.*?(?=\n# )", "", prompt, flags=re.S)
    prompt = prompt.replace(
        "Each candidate message starts with a turn context block showing elapsed time, current phase, "
        "and sometimes a note from the system, followed by the candidate's current code and what they said",
        "Each candidate message is what they said",
    )
    return prompt + (
        "\n# This session\nThis is a voice-only test of the conversation. There is no shared editor "
        "in this session, so the candidate will describe code out loud instead of typing it."
    )


def make_stt():
    if PROVIDER == "deepgram":
        from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

        return DeepgramFluxSTTService(
            api_key=require_key("DEEPGRAM_API_KEY"),
            settings=DeepgramFluxSTTService.Settings(model="flux-general-en", keyterm=KEYTERMS),
        )
    if PROVIDER == "assemblyai":
        from pipecat.services.assemblyai.stt import AssemblyAISTTService

        return AssemblyAISTTService(
            api_key=require_key("ASSEMBLYAI_API_KEY"),
            # Let AssemblyAI's own model decide when the turn ends, like Flux does.
            vad_force_turn_endpoint=False,
            settings=AssemblyAISTTService.Settings(keyterms_prompt=KEYTERMS),
        )
    raise SystemExit(f"STT must be 'deepgram' or 'assemblyai', not {PROVIDER!r}")


def require_key(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise SystemExit(f"{name} is missing. Add it to backend/.env and restart.")
    return value


class TurnLog:
    """Appends one JSON line per event, for comparing providers afterwards."""

    def __init__(self):
        (HERE / "logs").mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.path = HERE / "logs" / f"{PROVIDER}-{stamp}.jsonl"
        self.started = time.time()
        logger.info(f"Logging turns to {self.path}")

    def write(self, kind: str, **data):
        row = {"t": round(time.time() - self.started, 2), "provider": PROVIDER, "kind": kind, **data}
        with open(self.path, "a") as f:
            f.write(json.dumps(row) + "\n")


async def run_bot(transport, handle_sigint: bool):
    log = TurnLog()
    stt = make_stt()
    llm = AnthropicLLMService(
        api_key=require_key("ANTHROPIC_API_KEY"),
        settings=AnthropicLLMService.Settings(
            model="claude-sonnet-5-5",
            system_instruction=ren_system_prompt(),
            enable_prompt_caching=True,
            effort="low",
        ),
    )
    voices = BACKEND / "models"
    tts = KokoroTTSService(
        model_path=str(voices / "kokoro-v1.0.onnx") if (voices / "kokoro-v1.0.onnx").exists() else None,
        voices_path=str(voices / "voices-v1.0.bin") if (voices / "voices-v1.0.bin").exists() else None,
        settings=KokoroTTSService.Settings(voice=VOICE),
    )

    context = LLMContext()
    turn_options = {}
    if FILTER_INCOMPLETE:
        # The provider still decides when you went quiet. Ren then judges whether you
        # actually finished: mid-sentence ("so for this...") or thinking ("let me
        # think") means she stays silent and keeps listening.
        turn_options = {
            "user_turn_strategies": FilterIncompleteUserTurnStrategies(config=TURN_COMPLETION),
            "user_turn_strategies_params": UserTurnStrategiesParams(stop_merge_mode=MergeMode.EXTEND),
        }
    aggregators = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            # Silero runs alongside the provider's turn detection; it marks when you
            # actually stopped making sound, which the latency measurement starts from.
            vad_analyzer=SileroVADAnalyzer(),
            **turn_options,
        ),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            aggregators.user(),
            llm,
            tts,
            transport.output(),
            aggregators.assistant(),
        ]
    )

    latency = UserBotLatencyObserver()
    task = PipelineTask(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=[latency],
    )

    @latency.event_handler("on_latency_measured")
    async def on_latency(_observer, seconds):
        logger.info(f"[{PROVIDER}] you stopped -> Ren started speaking: {seconds:.2f}s")
        log.write("latency", seconds=round(seconds, 3))

    @latency.event_handler("on_latency_breakdown")
    async def on_breakdown(_observer, breakdown):
        lines = breakdown.turn_contribution_lines()
        for line in lines:
            logger.info(f"[{PROVIDER}]   {line}")
        log.write("breakdown", lines=lines)

    @aggregators.user().event_handler("on_user_turn_stopped")
    async def on_user_turn(_aggregator, _strategy, message):
        logger.info(f"[{PROVIDER}] YOU: {message.content}")
        log.write("user", text=message.content)

    @aggregators.assistant().event_handler("on_assistant_turn_stopped")
    async def on_ren_turn(_aggregator, message):
        if not (message.content or "").strip() and not message.interrupted:
            return  # Ren chose to keep listening (incomplete turn); nothing was said
        tag = " (interrupted)" if message.interrupted else ""
        logger.info(f"[{PROVIDER}] REN{tag}: {message.content}")
        log.write("ren", text=message.content, interrupted=message.interrupted)

    @transport.event_handler("on_client_connected")
    async def on_connected(_transport, _client):
        logger.info(f"Client connected; speech-to-text = {PROVIDER}")
        context.add_message({"role": "user", "content": "(The candidate has joined. Begin the interview.)"})
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(_transport, _client):
        logger.info("Client disconnected")
        await task.cancel()

    await PipelineRunner(handle_sigint=handle_sigint).run(task)


async def bot(runner_args: RunnerArguments):
    """Entry point the Pipecat development runner calls for each browser connection."""
    if not isinstance(runner_args, SmallWebRTCRunnerArguments):
        raise SystemExit("This prototype only supports WebRTC: run with -t webrtc")
    transport = SmallWebRTCTransport(
        webrtc_connection=runner_args.webrtc_connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    await run_bot(transport, runner_args.handle_sigint)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
