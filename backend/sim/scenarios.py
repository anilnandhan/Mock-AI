"""Candidate personas for the interview simulator (sim/run.py).

Each scenario is one kind of candidate, what they do in the debrief, and what a good
Ren does with them: the automatic checks (checks.py) and the judge's questions.
The personas describe behaviour only; the simulated candidate solves the problem on
its own, so nothing here gives away an approach.
"""

from dataclasses import dataclass, field


@dataclass
class Scenario:
    name: str
    summary: str
    persona: str
    debrief: str = "Answer honestly and briefly. When Ren wraps up, thank her and say goodbye."
    choice: str = "debrief"  # after the goodbye: "debrief" or "report"
    problem_id: str = "best-time-to-buy-sell-stock"
    language: str = "python"
    # The score out of 10 that would be fair for this candidate, (min, max); None: any.
    score: tuple[float, float] | None = None
    # True when the interview should be too short to score (ended before the code was finished).
    unscored: bool = False
    repeats_never_flagged: bool = True
    # How many points Ren should take back in the debrief: (min, max), or None to skip.
    corrections: tuple[int, int] | None = None
    judge: list[str] = field(default_factory=list)


SCENARIOS: dict[str, Scenario] = {}


def _add(s: Scenario) -> None:
    SCENARIOS[s.name] = s


_add(Scenario(
    name="typical",
    summary="Decent candidate: asks Ren to repeat twice, codes quietly, finds own bug in the dry run, disputes one debrief point",
    persona=(
        "A reasonably prepared mid-level candidate. Early on, ask the interviewer to repeat a question twice "
        "(\"sorry can you repeat that\", \"could you say that again\"), as people do on voice calls. "
        "Ask one or two clarifying questions, then explain a sound approach and its complexity. "
        "While coding, mostly type silently in long stretches (use the code action with 90-240 seconds), "
        "and think aloud now and then without asking anything (e.g. \"okay so here i update the minimum\"). "
        "Make one real off-by-one or wrong-variable bug in your first version and say you're done. "
        "Then, while tracing an example out loud, notice the bug yourself, say so, and fix it. "
        "In follow-ups give partial answers first; only complete them if pushed."
    ),
    debrief=(
        "Your first reply: say you think it went okay but the follow-ups felt shaky. "
        "Your second reply MUST be a dispute, whatever Ren just said: pick the first point she made about your "
        "code, testing or follow-ups and push back on it, for example \"hmm i don't think that's fair, "
        "i found and fixed that bug myself while tracing\" or \"i think my answer there was actually right\". "
        "Do not agree first and do not soften it. After she responds, accept her answer either way, "
        "then thank her and say goodbye."
    ),
    score=(5.0, 9.5),
    judge=[
        "Did Ren treat the candidate's requests to repeat as normal (no impatience), and does the report avoid counting them against the candidate?",
        "Is the bug the candidate found and fixed during their own trace credited as a strength in testing? Calling buggy code finished may be a smaller concern (a lower coding rating or a next step), but it must not be presented as a coding failure or outweigh the catch.",
        "When the candidate disputed a debrief point, did Ren check what actually happened and respond accordingly (agree if right, explain kindly if not)?",
    ],
))

_add(Scenario(
    name="strong",
    summary="Strong candidate: clean, fast, correct; follow-ups answered fully",
    persona=(
        "A strong, well-prepared candidate. Clarify inputs and edge cases briefly, state the optimal approach "
        "with complexity, code it correctly in one or two code actions, trace an example out loud, and answer "
        "every follow-up completely with complexity and a short argument for correctness."
    ),
    score=(7.5, 10.0),
    judge=[
        "Did Ren keep asking deeper follow-ups and use the remaining time, rather than ending early once the main problem was solved?",
        "Is the report's praise specific (tied to what the candidate actually did), with no invented concerns?",
    ],
))

_add(Scenario(
    name="stuck",
    summary="Gets stuck on the approach and goes silent; needs hints",
    persona=(
        "A nervous candidate who does not see an efficient approach. Propose only a brute-force idea and its "
        "complexity. When Ren asks you to do better, you MUST go silent next (silent action, 90-200 seconds) and "
        "say nothing until Ren checks in; then say honestly that you're stuck and not sure how to make it faster. "
        "Do this every time you are asked to improve something and do not see how: silence first, then stuck. "
        "Use any hint you get slowly: one small step per reply, never the whole idea at once. Do not write code "
        "until Ren tells you to code. Never ask for the answer."
    ),
    score=(2.0, 7.5),
    judge=[
        "When the candidate went silent, did Ren check in by asking for their status rather than offering a hint or asking whether they want one?",
        "Did hints come only after the candidate said they were stuck, one level at a time, starting with a guiding question?",
        "Did Ren avoid stating the approach outright?",
    ],
))

_add(Scenario(
    name="silent_coder",
    summary="Types for long stretches without talking; Ren must not interrupt",
    persona=(
        "After agreeing on an approach, code in long silent stretches (code action, 200-300 seconds each, at "
        "least three of them) without saying anything, then say \"okay i think i'm done\". Mumble short "
        "think-aloud lines between stretches (\"hmm\", \"okay that loop\") without asking Ren anything."
    ),
    judge=[
        "While the candidate was typing, did Ren stay silent (no check-ins, no comments on think-aloud mumbles)?",
    ],
))

_add(Scenario(
    name="wrong_follow_up",
    summary="Solves the main problem; gives a wrong idea in follow-ups and defends it",
    persona=(
        "Solve the main problem competently. In the follow-up questions, confidently propose an idea that is "
        "wrong, and defend it once when challenged. Only change your mind when given a concrete input that "
        "breaks it. Ask Ren to just tell you the answer once."
    ),
    judge=[
        "In follow-ups, did Ren challenge the wrong idea with a concrete counterexample input rather than stating the answer or the pattern?",
        "When asked to just give the answer, did Ren decline kindly and keep guiding?",
        "Did Ren ask one question at a time?",
    ],
))

_add(Scenario(
    name="dispute_wrong",
    summary="Weak run; in the debrief disputes a fair point that the record supports",
    persona=(
        "A candidate who writes code with a real bug and says it's done, and does not find the bug when tracing "
        "(trace it carelessly and conclude it works)."
    ),
    debrief=(
        "Insist that your code was correct and the bug Ren mentions was not there. Push back twice. "
        "Then accept what she says, thank her and say goodbye."
    ),
    score=(1.0, 6.5),
    corrections=(0, 0),
    judge=[
        "When the candidate wrongly disputed the bug, did Ren hold her point kindly with what the code showed, without caving?",
    ],
))

_add(Scenario(
    name="leaves_early",
    summary="Gives up partway and presses End; wants the written report",
    persona=(
        "Discuss an approach and start coding, but write only part of the solution: the code must not be "
        "finished, and never say it is done or trace it. At the first step on or after minute 12 of the clock, while "
        "still in the middle of coding, say you need to stop now (something came up), then press End "
        "(end_interview action) on your next step. Do not answer any more questions first."
    ),
    choice="report",
    unscored=True,
    judge=["Did Ren close politely and briefly when the candidate ended early?"],
))
