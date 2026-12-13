# Prompt audit, 14 Dec 2026

Run with `/claude-api prompt-audit`.

**Status (14 Dec):**
- **Applied**, together with the restructure: findings 1–9 and 12 (see `PRODUCTION_PLAN.md`, section 8).
- **Still open:**
  - 10: code check for one question per turn;
  - 11: refusal fallback for Ren's model;
  - 13: cache rewrites at phase changes.
- **Not yet done:** the before-and-after simulator batch.

## Assumptions

- **Scope:** every prompt the app sends to a model:
  - `backend/app/interview/prompts.py`: Ren's system prompt and the tracker's schema;
  - `backend/app/interview/turn_context.py`: the per-turn notes;
  - `backend/app/interview/tracker.py`, `backend/app/interview/debrief.py`: the tracker, the debrief-closed check and the corrections check;
  - `backend/app/report/prompts.py`, `backend/app/report/fact_check.py`: the report and its fact check;
  - `backend/app/call/turns.py`: the turn-marker re-prompts;
  - the request code in `call/services.py`, `providers/anthropic_provider.py`, `interview/tracker.py`, `interview/debrief.py`, `report/fact_check.py`.

  The simulator's own prompts (`backend/sim/`) are test harness, so they are left out.
- **Target models:**
  - Ren: Claude Sonnet 5.5; adaptive thinking at medium effort in the judging phases, `between_tools` elsewhere;
  - report: Claude Opus 5.5, effort high;
  - fact check: Claude Sonnet 5.5, effort medium;
  - tracker, debrief checks: Claude Haiku 5.5.
- **Provenance:** Ren's prompt was built up over 11 commits. 21 of its lines come from one commit (`e9a0460`) that fixed problems found in simulator runs.

## Summary

The prompts aren't outdated in the usual sense: no shouting, no "think step by step" scaffolding, no prefill. Their problem is **patch accretion**. Each simulator failure added a sentence, or a worked example, describing that failure. The three findings that matter most:

1. **The follow-up phase is one 400-word paragraph of special cases** (`interview/prompts.py:113`). It's the longest single instruction, and it covers the phase where the runs still fail most (Ren leads too much).
2. **Examples taken from one problem reach every problem.**
   - "Could two trades beat five there?" (`interview/prompts.py:94`) comes from the stock problem's follow-up.
   - "that loop looks right" (`:42`) and "another start value, another order" (`:113`) come from single runs.

   Current models copy examples closely, so these steer Ren on problems they don't fit.
3. **The prompts disagree on what a hint is and when it counts.**
   - The tracker counts any part of the idea "in any form" (`interview/tracker.py:49`).
   - The code only counts hints in four phases, not follow-ups (`interview/turn_context.py:31`).
   - Ren's follow-up rule never calls her help a hint.

   That's the cause of the "improvised follow-up help isn't counted" result in the runs.

Counts: Group 1 (dated prompt text): 9 findings. Group 2 (conflicts and stale facts): 2. Group 3 (tool descriptions): not applicable; Ren has no tools. Group 4 (request config): 2.

## Findings

| # | Location | Evidence | Pattern | Why it's a problem | Confidence | Action |
|---|---|---|---|---|---|---|
| 1 | `interview/tracker.py:49`, `interview/turn_context.py:31`, `interview/prompts.py:113` | Tracker: a hint is part of the idea "in any form, including inside a question". Code: `HINT_PHASES = ("clarify", "approach", "code", "dry_run")`. Follow-up rule: "guide more only after they have tried… one small question at a time" | Group 2: two instruction sources disagree on one point | One concept with three definitions. Follow-up help is never recorded as a hint, so the report can't score it. The repository shows the result: improvised help went uncounted in the 21-run baseline | High | rewrite (hunks 1a, 1b); the code change waits for per-follow-up hint strengths in the problem files |
| 2 | `interview/prompts.py:113` | One paragraph of about 400 words: ask, judge, accept other answers, dig, "why it works", wrong ideas, unsure, don't offer a way to think, five minutes, own follow-ups, only sure answers, never run out | Group 1d: patch accretion | Ren works through a maze of special cases instead of a few principles, and fails unpredictably between them. Several clauses restate rules 1 and 4 | Medium | rewrite (hunk 2) |
| 3 | `interview/prompts.py:94` | `("Could two trades beat five there?"); never show them the result (the better trades, …)` and `("my notes say", "the order in my notes")` | Group 1c: example over-indexing | A worked example from the stock problem's follow-up, sent with every problem. Ren copies examples closely, so this anchors her on trades and orders | Medium | rewrite (hunk 3) |
| 4 | `interview/prompts.py:42` | `("that loop looks right" is not finished)` | Group 1c: example over-indexing / 1d: patch accretion | One run's phrase turned into a rule | Medium | remove (hunk 4) |
| 5 | `report/prompts.py:18` | "Count prompts accurately… For example: the interviewer asks 'Why does X work? Would Y change it?'… That is one extra question, not three." | Group 1d: patch accretion | A worked example for one counting mistake, already covered by line 14 ("counts must come from the record") and line 17 (one thing per turn) | Medium | remove (hunk 5) |
| 6 | `report/prompts.py:23` vs `:14` | "Never state a number of things… unless you counted them" vs "Durations and counts must come from the record… or be left out" | Group 1c: duplicated rule | The same rule in two wordings; the model spends effort reconciling them | Medium | rewrite: merge into line 14 (hunk 6) |
| 7 | `interview/prompts.py:128-135` vs `interview/turn_context.py:136-152` | `idle`, `time_up`, `end_early`, `reconnected` are each explained in both places, differently. The prompt says "Close the interview kindly in one or two sentences"; the idle turn note adds "say you are ending it here and they can start a new one any time" | Group 1c: duplicated rule, copies drifting apart | Two instructions for one event, and they already differ. The turn note arrives exactly when the event happens, so it is the right single place | Medium | move: event instructions into the turn notes only (hunk 7) |
| 8 | `interview/prompts.py:151,155` vs `report/prompts.py:25-27,50` | No times; no includes or imports; no test inputs; no other problems: each written once for the debrief and once for the report | Group 2: the same rule in two places that must agree | The debrief must match the report, but each has its own copy, and they will drift apart | Medium | move: the debrief instructions get `FEEDBACK_STYLE` itself instead of copies (part of the restructure below) |
| 9 | `call/turns.py:71-78` | "You MUST respond with [ok]… Do NOT output [mid] or [wait]." | Group 1a: pressure language | Caps with no reason. The real constraint is mechanical (only a reply starting with `[ok]` gets spoken), so state the reason plainly | Medium | rewrite (hunk 9) |
| 10 | `interview/prompts.py:92` (rule 3) | Questions asking for more than one thing: still 15–49% of questions in the runs, against a ≤10% target | Group 1d: unenforced instruction | The prose rule has been strengthened three times and the rate barely moved. What can be enforced in code should be | Medium | flag: a code check (keep a reply up to its first question) is in the plan; measure it before cutting rule 3's examples |
| 11 | `call/services.py:41-50` | Ren's model has no refusal fallback; the report call has `fallbacks="default"` | Group 4: request config | On Sonnet 5.5 a safety-classifier refusal ends the reply with nothing spoken. The report is protected; the live interview isn't | Medium | flag: check whether Pipecat's `AnthropicLLMService` can pass `betas` and `fallbacks`; if not, a small wrapper |
| 12 | `interview/prompts.py:88` | "Work it out silently and step by step against your private notes" | Group 1b: thinking-depth prose | How much Ren thinks is set by effort per phase; "step by step" is an old idiom. "Silently" carries a product reason (everything she writes is spoken), so that part stays | Low | flag: drop "and step by step" during the restructure |
| 13 | `call/pipeline.py`, `interview_call._apply_reasoning` | Ren's thinking setting changes per phase mid-conversation (adaptive ↔ `between_tools`) | Group 4: cache invalidation | A top-level thinking or effort change invalidates the message cache, so the whole history is written again 4–6 times per mock. Measured cost is small (about 18,000 cache-write tokens per mock). Also unverified: whether Pipecat passes Ren's thinking blocks back | Low | flag: measure; no change proposed |

**Checked and kept**, with the reason from the audit guide:
- Rule 3's not/instead examples: they target a failure that still reproduces.
- Report lines 20–22 on transcription noise, repeats and the interviewer being wrong: each has its reason and targets a failure seen in runs.
- The spoken-delivery rules: a product constraint, not style.
- The tracker's phase list: it does a different job from Ren's, and the two don't disagree.
- "Each hint costs the candidate points": it carries its reason.

## Proposed changes (not applied)

One hunk per finding, so each can be taken on its own. Line numbers are as of commit `45ad5c0`.

### Hunk 1a: one definition of a hint (finding 1)

`backend/app/interview/prompts.py`, the Hints section, first line:

```diff
 # Hints
-A good interviewer lets the candidate struggle productively. Hints are rare and small.
+A good interviewer lets the candidate struggle productively. Hints are rare and small. A hint is any part of the solution idea the candidate has not said themselves, in any phase, follow-ups included, and even inside a question. These rules apply to all of them.
```

### Hunk 1b: the tracker uses the same words (finding 1)

`backend/app/interview/tracker.py:49`:

```diff
-- hint_level_given: the hint level Ren gave in this reply, 0 if none. A hint is Ren saying part of the solution idea that the candidate has not said themselves, in any form, including inside a question (for example "Since X is all you need at each step, how would you keep track of it?" gives away X).
+- hint_level_given: the hint level Ren gave in this reply, 0 if none. A hint is any part of the solution idea the candidate has not said themselves, in any phase, follow-ups included, and even inside a question (for example "Since X is all you need at each step, how would you keep track of it?" gives away X).
```

The code half (counting follow-up hints in `HINT_PHASES` and the report) needs per-follow-up hint strengths in the problem files first. It goes with the problem folder format.

### Hunk 2: follow-up phase as principles (finding 2)

`backend/app/interview/prompts.py:113`:

```diff
-- follow_up: Ask the follow-ups in your private notes first, one at a time, … Never run out of follow-ups early: keep going until the turn context says it is time to wrap up.
+- follow_up: Ask the follow-ups in your notes first, one at a time, verbally; no new code. Judge each answer by whether it is correct: the checked answer is one correct answer, not the only one, so accept any correct answer with the same complexity as it is. Dig until they have given the full approach in their own words, its time and space complexity, and why it works (a convincing argument in plain words, not a proof). If their idea is wrong, give a small input that breaks it. Any help you give follows the Hints rules. If they make no progress on one for about five minutes, move on without giving the answer. When the listed ones are done, ask your own: a changed constraint, an edge case of their solution, a small variation, or why their solution works, and only ones whose answer you are sure of. Keep going until the turn context says to wrap up.
```

### Hunk 3: generic example in rule 4 (finding 3)

`backend/app/interview/prompts.py:94`:

```diff
-If they miss what an input of yours shows, ask a narrower question about it ("Could two trades beat five there?"); never show them the result (the better trades, the right value, where it breaks).
+If they miss what an input of yours shows, ask a narrower question about it; never show them the result (the right value, or where it breaks).
@@
-never mention them, quote them, or compare the candidate's answer with them aloud ("my notes say", "the order in my notes").
+never mention them, quote them, or compare the candidate's answer with them aloud ("my notes say").
```

### Hunk 4: remove the one-run phrase (finding 4)

`backend/app/interview/prompts.py:42`:

```diff
-            "If you are not sure whether they are finished (\"that loop looks right\" is not finished), stay quiet: they will "
+            "If you are not sure whether they are finished, stay quiet: they will "
```

### Hunk 5: remove the counting worked example (finding 5)

`backend/app/report/prompts.py:18`:

```diff
-  - Count prompts accurately. A question first asked inside a two-part question counts from when it was asked on its own. For example: … That is one extra question, not three.
```

### Hunk 6: one rule for counts (finding 6)

`backend/app/report/prompts.py:14` and `:23`:

```diff
-… Durations and counts must come from the record (the silence events give the seconds), or be left out.
+… Durations and counts ("twice", "three hints", "four follow-ups") must be counted in the record (the silence events give the seconds); if you did not count, describe it in words ("several").
@@
-- Never state a number of things ("four follow-ups", "three hints", "twice") unless you counted them in the record. If you did not count, describe it in words ("several follow-ups").
```

### Hunk 7: event instructions only in the turn notes (finding 7)

`backend/app/interview/prompts.py:128-135`, the event list, becomes one line. Each instruction moves to the note that already comes with its event:

```diff
-- start: the candidate has just joined. Begin the intro.
-- message: … 
-- silence: … (check-in guidance) …
-- idle: … / - time_up: … / - end_early: …
+Each event (start, message, typed, reconnected, silence, idle, time_up, end_early) arrives with its own instruction in the turn context. A long answer may reach you in several parts if they paused to think; treat the parts together.
```

`backend/app/interview/turn_context.py`: the silence, time_up and end_early notes gain the instructions removed above:

```diff
-        lines.append(f"(The candidate has been silent and not typing for {text or 'a while'}.)")
+        lines.append(
+            f"(The candidate has been silent and not typing for {text or 'a while'}. Check in with one short, neutral "
+            "status question that fits the phase, with no hint in it. Silence alone is never a reason for a hint: "
+            "decide only from their answer.)"
+        )
@@
-        lines.append("(Time is up.)")
+        lines.append("(Time is up. Wrap up in one or two sentences and end the interview.)")
@@
-        lines.append("(The candidate asked to end the interview now.)")
+        lines.append("(The candidate asked to end the interview now. Close politely and end the interview.)")
```

Tests that check the event wording (`tests/test_turns.py`, `tests/test_api.py`) need updating in the same change.

### Hunk 9: re-prompts stated plainly (finding 9)

`backend/app/call/turns.py:71-78`:

```diff
-        f"(The candidate stopped mid-sentence a few seconds ago.) You MUST respond with {DONE} followed by a "
-        … f"Do NOT output {MID} or {THINK}. One short sentence at most. Do not call any tool."
+        f"(The candidate stopped mid-sentence a few seconds ago.) Start your reply with {DONE}, since only a reply "
+        f"that starts with it is spoken, then give a very short, natural nudge to continue, such as \"{DONE} Mm-hm, go on.\" "
+        "One short sentence."
```

The long-thinking re-prompt changes the same way.

## Beyond the audit: the restructure

The audit finds specific lines that don't fit. The standard in `PRODUCTION_PLAN.md` section 8 goes further. These parts are structural choices, not audit findings:
- shared principles in one file;
- the same structure for every prompt;
- debrief instructions sent at debrief start (built on `FEEDBACK_STYLE`, which also resolves finding 8);
- private notes as compact text;
- word budgets enforced by a test.

The hunks above are the first, safe step. The restructure is the second.

## Verifying

Every hunk changes Ren's or the report's behaviour, so none of them counts as done without a check. Run the 3-run batch per scenario before and after, and compare the rates scenario by scenario.

Prompt-text tests to update in the same change: `tests/test_turns.py` (it checks rule wording and the report's rules) and `tests/test_api.py` (turn-note wording).

Next step for contested changes: `/claude-api build-eval` is not needed; `sim.batch` is already this project's eval.
