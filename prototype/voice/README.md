# Voice prototype: Pipecat + Deepgram vs AssemblyAI

A bare voice call with Ren to compare two speech-to-text providers before rebuilding the app on Pipecat. Each provider also decides when your turn is over.

```
your mic -> WebRTC -> speech-to-text + end of turn -> Ren (Claude Sonnet 5.5) -> Kokoro af_heart -> WebRTC -> your speakers
```

It uses Ren's real interviewer prompt and the problem from `backend/problems/`. There is no code editor here: describe your code out loud.

## Setup

Add both keys to `backend/.env` (never commit them):

```
DEEPGRAM_API_KEY=...
ASSEMBLYAI_API_KEY=...
```

`ANTHROPIC_API_KEY` must already be set. Then:

```bash
cd prototype/voice
uv sync
```

## Run one provider at a time

AssemblyAI is the default. Ren also judges whether a pause is really the end of your answer (Pipecat's incomplete-turn filter): if you stop mid-sentence or say "let me think", she stays quiet, says "Mm-hm, go on" after about 6 s, and checks in after about 25 s. Add `FILTER=0` to turn that off.

```bash
STT=deepgram uv run bot.py -t webrtc
```

```bash
STT=assemblyai uv run bot.py -t webrtc
```

On Windows PowerShell, set the variable first: `$env:STT="assemblyai"; uv run bot.py -t webrtc`.

Open http://localhost:7860/client in Chrome, click **Connect**, allow the mic, and use headphones. Stop with `Ctrl+C` before switching provider.

## Test script (about 5 minutes per provider)

Do the same things with each provider:

1. Answer the intro normally and ask one clarifying question.
2. Explain the approach with technical words: "I'll keep the minimum price so far and the max profit, so it's O of n time and O of 1 space."
3. Pause mid-sentence for about 3 seconds ("so the idea is... [pause] ...we track the minimum"). Ren should wait.
4. Say "let me think" and stay quiet for about 8 seconds.
5. Talk over Ren while she is speaking. She should stop quickly.
6. Say a short "mm-hm" or "okay" while she talks. Ideally she keeps going.
7. Describe a line of code out loud: "for int i equals one, i less than n, i plus plus".

## Automated benchmark (no mic needed)

`bench.py` speaks scripted test cases with macOS voices (with real pauses) and streams the same audio to every provider at once:

```bash
uv run bench.py                 # Deepgram vs AssemblyAI vs AssemblyAI with longer silence
uv run bench.py --ren           # also runs Ren (Claude), with and without the turn filter
```

It reports, per case, how many turns the provider made, how many ended while you were still mid-thought, the wait after your last word, technical words heard right, and (with `--ren`) whether Ren cut in. Results are saved to `logs/bench-*.json`. Synthetic voices are cleaner than a real mic, so use it for turn-taking; check accuracy with a live call.

## Compare live calls

```bash
uv run compare.py --last
```

It prints, per provider: number of turns, the median and slowest-10% wait from when you stopped talking to when Ren started, how often Ren was cut off, and every transcript of what you said. The backend log also prints a per-turn breakdown (endpointing wait, transcription, Claude, voice).

Write down for each provider: words it got wrong, times it cut you off too early, times it waited too long, and how quickly Ren stopped when you interrupted.
