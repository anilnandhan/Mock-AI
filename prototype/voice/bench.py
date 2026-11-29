"""Scripted speech-to-text benchmark: the same recorded audio sent to every provider.

    uv run bench.py                      # all providers, all voices
    uv run bench.py --voices Rishi       # one voice
    uv run bench.py --ren                # also run Ren, with and without the incomplete-turn filter

Each test case is spoken by a macOS voice (`say`), with real silences inserted
where a candidate would pause. The audio is streamed in real time through the
same Pipecat path the bot uses (speech-to-text -> user turn aggregator), and we
record every point where the provider decided "the candidate has finished".

For each case it reports:
  turns     how many turns the provider produced (ideal: 1; more = it cut you off)
  early     turns that ended while there was still speech to come
  wait      time from the last spoken word to the final turn ending
  terms     technical words heard correctly, out of those in the case

Results go to logs/bench-<time>.json. Without --ren no Claude calls are made.
"""

import asyncio
import json
import re
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

HERE = Path(__file__).resolve().parent
load_dotenv(HERE.parent.parent / "backend" / ".env")

from pipecat.audio.vad.silero import SileroVADAnalyzer  # noqa: E402
from pipecat.frames.frames import EndFrame, InputAudioRawFrame  # noqa: E402
from pipecat.pipeline.pipeline import Pipeline  # noqa: E402
from pipecat.pipeline.runner import PipelineRunner  # noqa: E402
from pipecat.pipeline.worker import PipelineParams, PipelineTask  # noqa: E402
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.processors.aggregators.llm_response_universal import (  # noqa: E402
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)

from bot import KEYTERMS, require_key  # noqa: E402

RUN_REN = "--ren" in sys.argv  # also run Ren (Claude) and record what she would say

RATE = 16000
CHUNK = 320  # 20 ms of 16-bit mono
GAP_AFTER_CASE = 6.0  # silence after each case so the last turn can finish

# (name, segments, technical terms that must appear). A float is a pause in seconds.
CASES = [
    ("question", ["Is the array guaranteed to be non-empty?"], []),
    ("complexity", ["So the time complexity will be big O of n squared, and the space complexity will be big O of one."],
     ["big o of n squared", "big o of one|big o of 1"]),
    ("terms", ["I'll use a hashmap with two pointers,", 1.5, "and maybe a sliding window."],
     ["hashmap|hash map", "two pointers|2 pointers", "sliding window"]),
    ("pause mid-sentence", ["So the idea is", 2.5, "we track the minimum price so far", 2.0, "and the max profit."],
     ["minimum price", "max profit"]),
    ("trailing and", ["So for this", 2.0, "first maintain a result variable", 1.5, "and", 2.0,
                      "a max variable, iterating from the back."], ["result variable", "max variable"]),
    ("let me think", ["Hmm, let me think.", 8.0, "Okay, I think we can use a suffix array."], ["suffix array"]),
    ("spoken code", ["for int i equals one, i less than n, i plus plus."], ["i plus plus|i\\+\\+"]),
    ("dry run numbers", ["The prices are seven, six, four, three, one,", 1.5, "so the answer is zero."],
     ["7|seven", "6|six", "4|four", "3|three", "zero|0"]),
]


def speak(text: str, voice: str) -> bytes:
    """16 kHz mono 16-bit PCM of `text` spoken by a macOS voice."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "s.wav"
        subprocess.run(["say", "-v", voice, "-o", str(out), "--file-format=WAVE",
                        "--data-format=LEI16@16000", text], check=True)
        with wave.open(str(out)) as w:
            return w.readframes(w.getnframes())


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(RATE * seconds)


def build_audio(voice: str):
    """One continuous stream, plus where each case's speech ends (seconds from start)."""
    audio = bytearray(silence(1.0))
    plan = []
    for name, segments, terms in CASES:
        start = len(audio) / 2 / RATE
        for seg in segments:
            audio += silence(seg) if isinstance(seg, float) else speak(seg, voice)
        speech_end = len(audio) / 2 / RATE
        audio += silence(GAP_AFTER_CASE)
        plan.append({"name": name, "start": start, "speech_end": speech_end,
                     "end": len(audio) / 2 / RATE, "terms": terms})
    return bytes(audio), plan


def make_stt(config: str):
    if config == "deepgram":
        from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

        return DeepgramFluxSTTService(
            api_key=require_key("DEEPGRAM_API_KEY"),
            settings=DeepgramFluxSTTService.Settings(model="flux-general-en", keyterm=KEYTERMS),
        )
    from pipecat.services.assemblyai.stt import AssemblyAISTTService

    extra = {}
    if config == "assemblyai-patient":
        # Wait longer in silence before deciding the candidate is done.
        extra = {"min_turn_silence": 800, "max_turn_silence": 2500}
    return AssemblyAISTTService(
        api_key=require_key("ASSEMBLYAI_API_KEY"),
        vad_force_turn_endpoint=False,
        settings=AssemblyAISTTService.Settings(keyterms_prompt=KEYTERMS, **extra),
    )


async def run_one(config: str, audio: bytes) -> tuple[list[dict], list[dict]]:
    """Stream `audio` in real time through STT + user aggregator (+ Ren with --ren).

    Returns (turn ends, Ren's replies). A config ending in "+filter" lets Ren judge
    whether each turn is really finished before she answers.
    """
    provider, _, mode = config.partition("+")
    stt = make_stt(provider)
    context = LLMContext()
    turn_options = {}
    if mode == "filter":
        from bot import TURN_COMPLETION
        from pipecat.turns.user_turn_strategies import (
            FilterIncompleteUserTurnStrategies,
            MergeMode,
            UserTurnStrategiesParams,
        )

        turn_options = {
            "user_turn_strategies": FilterIncompleteUserTurnStrategies(config=TURN_COMPLETION),
            "user_turn_strategies_params": UserTurnStrategiesParams(stop_merge_mode=MergeMode.EXTEND),
        }
    aggregators = LLMContextAggregatorPair(
        context, user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(), **turn_options)
    )
    processors = [stt, aggregators.user()]
    if RUN_REN:
        from bot import ren_system_prompt
        from pipecat.services.anthropic.llm import AnthropicLLMService

        context.add_message({"role": "user", "content": "(The candidate has joined. Begin the interview.)"})
        context.add_message({"role": "assistant", "content": "Hi, I'm Ren. Take a look at the problem, "
                             "then walk me through how you'd approach it."})
        llm = AnthropicLLMService(
            api_key=require_key("ANTHROPIC_API_KEY"),
            settings=AnthropicLLMService.Settings(
                model="claude-sonnet-5-5", system_instruction=ren_system_prompt(),
                enable_prompt_caching=True, effort="low",
            ),
        )
        processors += [llm, aggregators.assistant()]
    task = PipelineTask(Pipeline(processors), params=PipelineParams(audio_in_sample_rate=RATE))
    turns: list[dict] = []
    replies: list[dict] = []
    t0 = {"v": 0.0}

    @aggregators.user().event_handler("on_user_turn_stopped")
    async def on_turn(_agg, _strategy, message):
        turns.append({"t": round(time.monotonic() - t0["v"], 3), "text": message.content})

    @aggregators.assistant().event_handler("on_assistant_turn_stopped")
    async def on_reply(_agg, message):
        text = (message.content or "").strip()
        if text:
            replies.append({"t": round(time.monotonic() - t0["v"], 3), "text": text})

    async def feed():
        await asyncio.sleep(2.0)  # let the provider connect
        t0["v"] = time.monotonic()
        step = CHUNK * 2
        for i, offset in enumerate(range(0, len(audio), step)):
            await task.queue_frame(InputAudioRawFrame(audio=audio[offset:offset + step],
                                                      sample_rate=RATE, num_channels=1))
            # Pace against the clock so drift doesn't add up.
            await asyncio.sleep(max(0.0, t0["v"] + (i + 1) * CHUNK / RATE - time.monotonic()))
        await asyncio.sleep(1.0)
        await task.queue_frame(EndFrame())

    await asyncio.gather(PipelineRunner(handle_sigint=False).run(task), feed())
    return turns, replies


def norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9+ ]", " ", text.lower().replace("-", " ")).split())


def score(plan: list[dict], turns: list[dict], replies: list[dict]) -> list[dict]:
    rows = []
    for case in plan:
        mine = [t for t in turns if case["start"] <= t["t"] < case["end"]]
        said = [r for r in replies if case["start"] <= r["t"] < case["end"]]
        early = [t for t in mine if t["t"] < case["speech_end"]]
        late = [t for t in mine if t["t"] >= case["speech_end"]]
        heard = norm(" ".join(t["text"] for t in mine))
        hits = [term for term in case["terms"] if re.search(rf"\b(?:{term})(?!\w)", heard)]
        rows.append({
            "case": case["name"],
            "turns": len(mine),
            "early": len(early),
            "wait": round(late[0]["t"] - case["speech_end"], 2) if late else None,
            "terms": f"{len(hits)}/{len(case['terms'])}" if case["terms"] else "-",
            "missed": [t for t in case["terms"] if t not in hits],
            "heard": [t["text"] for t in mine],
            # Ren speaking before the candidate finished = she interrupted them.
            "ren_interrupted": [r["text"] for r in said if r["t"] < case["speech_end"]],
            "ren_after": [r["text"] for r in said if r["t"] >= case["speech_end"]],
        })
    return rows


async def main():
    voices = ["Rishi", "Samantha"]
    if "--voices" in sys.argv:
        voices = sys.argv[sys.argv.index("--voices") + 1].split(",")
    configs = ["deepgram", "assemblyai", "assemblyai-patient"]
    if RUN_REN:
        configs = ["assemblyai", "assemblyai+filter"]
    if "--configs" in sys.argv:
        configs = sys.argv[sys.argv.index("--configs") + 1].split(",")
    logger.remove()
    logger.add(sys.stderr, level="WARNING")

    results = {}
    for voice in voices:
        audio, plan = build_audio(voice)
        print(f"\n### Voice: {voice} ({len(audio) / 2 / RATE:.0f} s of audio, all providers at once)")
        outs = await asyncio.gather(*(run_one(c, audio) for c in configs), return_exceptions=True)
        for config, out in zip(configs, outs):
            if isinstance(out, Exception):
                print(f"{config}: FAILED {out!r}")
                continue
            results[f"{voice}/{config}"] = score(plan, *out)

    for key, rows in results.items():
        print(f"\n=== {key} ===")
        print(f"{'case':<20} {'turns':>5} {'early':>5} {'wait':>6} {'terms':>6}  heard")
        for r in rows:
            wait = f"{r['wait']:.2f}s" if r["wait"] is not None else "none"
            print(f"{r['case']:<20} {r['turns']:>5} {r['early']:>5} {wait:>6} {r['terms']:>6}  {' | '.join(r['heard'])}")
            if RUN_REN:
                for text in r["ren_interrupted"]:
                    print(f"{'':<20} REN CUT IN: {text[:110]}")
                for text in r["ren_after"]:
                    print(f"{'':<20} REN after:  {text[:110]}")

    print("\n=== Summary ===")
    print(f"{'run':<30} {'early cut-offs':>14} {'median wait':>12} {'terms right':>12} {'Ren cut in':>11}")
    for key, rows in results.items():
        waits = sorted(r["wait"] for r in rows if r["wait"] is not None)
        got = sum(int(r["terms"].split("/")[0]) for r in rows if r["terms"] != "-")
        total = sum(int(r["terms"].split("/")[1]) for r in rows if r["terms"] != "-")
        med = f"{waits[len(waits) // 2]:.2f}s" if waits else "-"
        cut_in = sum(len(r["ren_interrupted"]) for r in rows) if RUN_REN else "-"
        print(f"{key:<30} {sum(r['early'] for r in rows):>14} {med:>12} {got:>9}/{total} {cut_in:>11}")

    out = HERE / "logs" / f"bench-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2))
    print(f"\nSaved {out}")


if __name__ == "__main__":
    asyncio.run(main())
