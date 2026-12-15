# Mock-AI

Practise a real coding interview out loud. Pick a DSA problem, and an AI interviewer ("Ren") runs a 45-minute interview with you by voice: clarifying questions, approach, coding, dry run, follow-up. You code in C++, Java or Python, and your code is never run. Ren reads and traces it, like an interviewer reading a shared doc, and at the end you get your feedback: talked through with Ren, or as a short written report.

See [docs/PLAN.md](docs/PLAN.md) for the full design.

## Requirements

Works on macOS and Windows (and Linux).

| | macOS | Windows |
|---|---|---|
| **Git** | Comes with Xcode tools (`xcode-select --install`) | https://git-scm.com/download/win |
| **uv** (installs Python 3.12 for you) | `brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh \| sh` | In PowerShell: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| **Node.js 20+** | `brew install node`, or https://nodejs.org | https://nodejs.org (LTS installer) |
| **A recent browser** | Chrome, Edge, Safari or Firefox | Chrome, Edge or Firefox |

You also need two API keys:
- **Anthropic** (Claude, Ren's brain): https://console.anthropic.com/settings/keys
- **AssemblyAI** (speech-to-text, turns your voice into text): https://www.assemblyai.com/dashboard

(Optional: `DEEPGRAM_API_KEY` from https://console.deepgram.com if you set `STT_PROVIDER=deepgram`, and `GROQ_API_KEY` from https://console.groq.com/keys if you set `LLM_PROVIDER=groq` for cheap reports.)

Close and reopen your terminal after installing uv or Node so the commands are found. Check with `uv --version` and `node --version`.

## Setup (once)

**macOS (Terminal):**

```bash
git clone https://github.com/anilnandhan/Mock-AI.git
cd Mock-AI/backend
cp .env.example .env
uv sync
cd ../frontend
npm install
```

**Windows (PowerShell):**

```powershell
git clone https://github.com/anilnandhan/Mock-AI.git
cd Mock-AI\backend
Copy-Item .env.example .env
uv sync
cd ..\frontend
npm install
```

Then open `backend/.env` in any text editor and paste your keys after `ANTHROPIC_API_KEY=` and `ASSEMBLYAI_API_KEY=`. Never commit this file or share your keys.

## Run

Use two terminal windows, both started from the `Mock-AI` folder.

**Terminal 1, backend** (same command on macOS and Windows):

```bash
cd backend
uv run uvicorn app.main:app --reload --port 8000
```

The first start downloads Ren's voice model (about 120 MB) into `backend/models/`. That takes a minute or two; wait for `voice: ready` in the output before joining a call.

**Terminal 2, frontend:**

```bash
cd frontend
npm run dev
```

Open http://localhost:5173, pick your language and a problem, and start. A quick check runs before every new mock: allow the microphone, say one sentence so the level bars show Ren can hear you, and play Ren's voice to check your speakers. Headphones or speakers both work. **Join interview** unlocks once your voice is heard. The 45-minute clock starts when Ren is ready, not during the check.

To stop, press `Ctrl+C` in each terminal.

### If something goes wrong

| Problem | Fix |
|---|---|
| `uv` or `npm` "not recognized" | Close and reopen the terminal after installing; on Windows, reopen PowerShell |
| Windows: "running scripts is disabled" when running `npm` | Run once in PowerShell: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| "address already in use" / port 8000 or 5173 busy | Another copy is still running; close it, or restart the computer |
| The join card says a key is missing, or "voice is still downloading" | Add the key to `backend/.env` and restart the backend, or wait for `voice: ready` |
| Joined but you hear nothing | Check your speakers/headphones and that the tab isn't muted; look for `call:` lines in the browser console |
| Mic not working | Click the mic icon in the address bar, allow it, then rejoin |
| The call dropped | Click **Rejoin interview**: the interview carries on where it was |
| Anything else | Send `backend/logs/mock_ai.log`. It contains what you said in your interviews, but not your API keys |

## How a call works

```
your mic -> WebRTC -> AssemblyAI (speech-to-text) -> Ren (Claude Sonnet 5.5) -> Kokoro voice -> WebRTC -> your speakers
```

The interview is a live voice call run by [Pipecat](https://github.com/pipecat-ai/pipecat) in the backend (`backend/app/call/`). There is no Send button:

- **Just talk.** When you go quiet, AssemblyAI decides you have stopped speaking, and Ren then judges whether you actually finished. If you stopped mid-sentence ("so for this…"), she waits and after about 6 seconds says something like "Mm-hm, go on". If you said "let me think", she waits quietly and checks in after about 25 seconds, without giving hints.
- **Talk over Ren** to interrupt her; she stops at once and only what you heard is kept.
- **Ren only talks.** A small fast model (Claude Haiku) reads each exchange in the background and records the interview phase, any hints she gave, and notes for the report (`backend/app/interview/tracker.py`). That adds no waiting time.
- **Your code** is sent to Ren as you type (it is never run). She sees it with your next words.
- **No typing to Ren.** The interview is spoken, like a real one. For testing without a microphone, set `VITE_ENABLE_TYPING=true` in `frontend/.env.local` to get a message box in the transcript panel (Ctrl/Cmd + Enter sends it).
- **Mute** with the mic button. If you are silent and not typing for a minute, Ren checks in (then after 2 minutes, 4 minutes, and so on, so she doesn't nag). When the time is up, or you press **End**, Ren says goodbye to close the interview.
- **Dropped connection or page reload**: click **Rejoin interview**; Ren gets the conversation and your code back and carries on.
- The screen is laid out like a video call: the shared editor in the middle (in your language), Ren's and your tiles on the right (a green ring shows who is talking), and live captions under the editor that follow Ren's voice. There is no camera; your tile lights up green while you talk.
- **Your feedback.** After Ren's goodbye you choose how to get your feedback: **Talk it through with Ren** or **Read the report** (the report is picked if you don't choose within a minute).
- **One assessment.** As soon as Ren says goodbye, the report model reviews the whole interview once (`backend/app/report/generate.py`). That assessment is both your written report and Ren's private notes for the debrief, so the two always agree.
- **Debrief.** Ren takes off the interviewer hat and becomes your mentor: someone who was in the room and saw it from the interviewer's side. She asks how you felt it went, gives her honest read (the verdict, and a number if you ask), goes through the moments that mattered one at a time, lets you try a stronger answer on the spot, and ends with the one thing to practise. It's a conversation, so steer it anywhere, including how to solve the problem (`backend/app/interview/debrief.py`, and the debrief section of `backend/app/interview/prompts.py`). Press **Finish debrief** any time; it also closes after 10 minutes, or 3 minutes of silence.
- **Report.** Two parts. *How an interviewer would see it*: the verdict (no hire to hire), a short summary, the moments that mattered with what the interviewer was thinking (and a stronger answer for each concern), and scores out of 5. *What to practise*: one to three things, each with a drill. There's no transcript and no code walkthrough. Reports made in an older format are rewritten in this one when opened.

Feedback after the interview (the written report and Ren's debrief) is **off by default** for the beta: no report is written or paid for, the debrief is not offered, and the call ends with a thank-you. To turn both on, set `FEEDBACK_ENABLED=true` in `backend/.env` and restart the backend.

### Settings in `backend/.env`

| Setting | Default | Notes |
|---|---|---|
| `STT_PROVIDER` | `assemblyai` | Or `deepgram` (Deepgram Flux, needs `DEEPGRAM_API_KEY`). AssemblyAI won our comparison; see `prototype/voice/` |
| `FILTER_INCOMPLETE_TURNS` | `true` | `false` makes Ren answer every pause, even mid-sentence |
| `SILENCE_CHECK_SECONDS` | intro/clarify 120, approach 90, code 120, dry run/follow-up 60 | Seconds of silence and no typing before Ren checks in, by phase (JSON); each further check-in waits twice as long |
| `SILENCE_CHECK_DEFAULT_SECONDS` | `60` | The same for any phase not listed |
| `INTERVIEWER_MODEL` | `claude-sonnet-5-5` | Ren is always Claude in the call |
| `TRACKER_MODEL` | `claude-haiku-5-5` | Records phase, hints and notes after each of Ren's replies |
| `LLM_PROVIDER` / `REPORT_MODEL` | `anthropic` / `claude-opus-5-5` | Set `LLM_PROVIDER=groq` for cheap reports (`openai/gpt-oss-120b`) while testing |
| `TTS_MODEL` | `int8` | `int8` starts Ren's voice about twice as fast on a CPU; `standard` is the full model (350 MB) |
| `TTS_VOICE` | `af_heart` | Others: `af_sarah`, `af_bella`, `af_aoede`, `bf_emma` (British), `hf_alpha` / `hf_beta` (Indian accent) |
| `TTS_SPEED` | `1.0` | For example `0.9` slower, `1.1` faster |
| `INTERVIEW_MINUTES` | `45` | Shorter is handy while testing |

Restart the backend after changing them. `GET /api/health` shows whether a call can start (`"call": null` means yes) and why not otherwise.

Ren's voice is [Kokoro](https://github.com/hexgrad/kokoro), a free open-source voice model that runs on your own machine. Each call loads its own copy (a second or two when you join).

## Debugging

Everything goes to `backend/logs/mock_ai.log`: the call on the server (`app.voice`: what you said, what Ren said, state changes, delays) and what the browser did (`client`: joining, mic, call events). Lines carry the first 8 characters of the interview id in brackets.

```bash
tail -f backend/logs/mock_ai.log
```

Useful things to search for:

| Search | Means |
|---|---|
| `candidate:` / `ren:` | What you said (as transcribed) and what Ren said |
| `you stopped -> Ren started` | How long Ren took to start answering |
| `reply marker=` | How Ren judged your turn: `[ok]` finished, `[mid]` stopped mid-sentence, `[wait]` thinking (then she stays quiet) |
| `interrupted` | You talked over Ren (or typed) and she stopped |
| `state phase=` | The tracker's record after Ren's reply: phase, hint, interview over, note |
| `call:` | Browser side of the call: joined, disconnected, mic problems |
| `pipecat` | Warnings and errors from the voice pipeline |
| `cost for the call` / `cost with the report` | What the mock cost so far, by part (speech-to-text, Ren, tracker, debrief, report) |

Set `LOG_LEVEL=DEBUG` in `backend/.env` to also log Pipecat's own detailed output (prompts, every frame, per-turn delay breakdown). Browser events are also in the browser console, prefixed `[mock-ai]`.

### What a mock costs

Every model call and the speech-to-text time are recorded per interview, with their cost. See the breakdown at `GET /api/sessions/<id>/cost` (for us; candidates never see it):

```bash
curl -s localhost:8000/api/sessions/<id>/cost | python3 -m json.tool
```

Prices live in `PRICES` in `backend/app/usage.py` (per model) and `STT_PRICE_PER_HOUR` in `.env`. Update them when the providers change their prices. A full 45-minute mock with a debrief and report costs roughly $0.85-0.90.

## Tests

```bash
cd backend && uv run pytest
```

Tests need no API keys, network or voice model.

## Project layout

```
backend/
  app/main.py          the FastAPI app
  app/api/             HTTP routes by area: sessions + report, joining the call, health
  app/call/            the live call (the only code that imports Pipecat)
    pipeline.py          the pipeline: mic -> speech-to-text -> Ren -> voice -> speakers
    interview_call.py    what happens in the interview as each side talks
    connection.py        WebRTC offer and network candidates
    services.py          speech-to-text, Ren's model, Kokoro voice
    turns.py             when the candidate's turn is over (coding-aware)
    processors.py        our pipeline steps: turn context, reply logger, usage
  app/principles.py    the shared prompt principles (hint, correct, on the record...), each defined once
  app/interview/       the interview itself, no voice code
    prompts.py           Ren's system prompt, phase and debrief guidance, the tracker's schema
    turn_context.py      what Ren is told each turn (time, phase, hints, code)
    record.py            reading and writing the interview's messages
    tracker.py           records phase, hints and notes after each of Ren's replies
    reasoning.py         how much Ren thinks before speaking, by phase
    debrief.py           the mentor debrief after the interview
  app/report/          the assessment: written report and Ren's debrief notes
    generate.py, record.py, fact_check.py, prompts.py
  app/clock.py         the one clock (the simulator swaps in a fake one)
  app/providers/       Anthropic and Groq for the report
  app/tts.py           downloads Ren's voice (Kokoro)
  sim/                 text simulator: whole mocks with a model candidate, checks and rates
  problems/*.json      problem bank (public + private interviewer notes)
frontend/
  src/pages/           Home, Interview, Report (pages only put pieces together)
  src/hooks/useInterviewCall.ts   the live call: join, transcript, code sync, end
  src/components/interview/       header, problem, editor, overlays, captions, controls
  src/lib/api.ts       API client
  src/lib/transcript.ts, prefs.ts   transcript helpers, remembered settings
prototype/voice/       the speech-to-text comparison (bench.py, compare.py)
```

## Adding a problem

Copy `backend/problems/best-time-to-buy-sell-stock.json`, keep the same fields, and make the `id` match the file name. Write the statement in your own words. The `topic` is for us only: it is never shown to the candidate, because knowing it's a "stack" problem gives the approach away. The backend validates every file at startup.
