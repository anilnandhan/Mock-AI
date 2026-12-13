"""When the candidate's turn is over: speech-to-text hints and the coding-aware turn gate.

After the candidate goes quiet, Ren first judges whether they actually finished
(Pipecat's incomplete-turn filter): she starts each reply with a marker, and
mid-sentence or "let me think" means she keeps listening.
"""

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

from pipecat.frames.frames import LLMMessagesAppendFrame
from pipecat.turns.user_stop.llm_turn_completion_user_turn_stop_strategy import (
    LLMTurnCompletionUserTurnStopStrategy,
)
from pipecat.turns.user_turn_completion import UserTurnCompletionConfig
from pipecat.turns.user_turn_strategies import (
    FilterIncompleteUserTurnStrategies,
    UserTurnStrategies,
)

from .. import clock
from ..problems import Problem

log = logging.getLogger("app.voice")

# Words a DSA candidate says that generic speech models often get wrong.
KEYTERMS = [
    "hashmap", "hash map", "hash set", "two pointers", "sliding window", "prefix sum", "suffix array",
    "suffix max", "prefix max", "binary search", "dynamic programming", "memoization", "big O", "big O of n",
    "big O of n squared", "big O of 1", "O of n", "O of n log n", "O of 1", "time complexity",
    "space complexity", "vector", "unordered_map", "edge case", "dry run", "array", "index",
    "subarray", "substring", "linked list", "binary tree", "graph", "BFS", "DFS", "heap", "stack", "queue",
]

# Words each language's speakers say that speech-to-text tends to miss.
LANGUAGE_KEYTERMS = {
    "cpp": ["C plus plus", "std", "auto", "size_t", "INT_MAX", "pair", "emplace_back"],
    "java": ["Java", "ArrayList", "HashMap", "HashSet", "Integer.MAX_VALUE", "int array", "length"],
    "python": ["Python", "list", "dict", "set", "tuple", "len", "enumerate", "float inf", "self"],
}


def keyterms_for(problem: Problem, language: str = "cpp") -> list[str]:
    """The general DSA words plus this problem's own (its title and key nouns)."""
    words = [problem.title] + [w for w in re.findall(r"[A-Za-z]+", problem.title) if len(w) > 3]
    extra = {
        "best-time-to-buy-sell-stock": ["buy", "sell", "stock", "profit", "max profit", "min price", "transaction"],
    }.get(problem.id, [])
    seen: dict[str, None] = {}
    for term in KEYTERMS + LANGUAGE_KEYTERMS.get(language, []) + words + extra:
        seen.setdefault(term, None)
    return list(seen)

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
    # Only a reply that starts with the finished marker is spoken, so these re-prompts ask for
    # it plainly with that reason (a [mid] or [wait] here would leave the candidate in silence).
    incomplete_short_prompt=(
        f"(The candidate stopped mid-sentence a few seconds ago.) Start your reply with {DONE}, since only a reply "
        f"that starts with it is spoken, then give one very short, natural nudge to continue, the way an interviewer "
        f"would, such as \"{DONE} Mm-hm, go on.\""
    ),
    incomplete_long_prompt=(
        f"(The candidate has been thinking quietly for a while.) Start your reply with {DONE}, since only a reply "
        f"that starts with it is spoken, then give one brief, warm sentence inviting them to think out loud, with no "
        f"hint in it, such as \"{DONE} Take your time. Feel free to talk me through what you're considering.\""
    ),
)

class CodingAwareTurnGate(LLMTurnCompletionUserTurnStopStrategy):
    """Pipecat's turn-completion gate, tuned for a candidate who is coding.

    After Ren answers [mid] or [wait], Pipecat waits a few seconds and then asks her to
    nudge the candidate ("Mm-hm, go on" / "take your time"). Two changes:
    - The wait counts from the candidate's last speech or keystroke, so it never runs
      out while they are typing.
    - While they code there is no nudge at all: the turn just ends (their words are
      already saved), and the regular silence check, which also watches typing, checks in
      if they go quiet for a long time.
    """

    def __init__(self, *, last_active: Callable[[], float], coding: Callable[[], bool], **kwargs):
        super().__init__(**kwargs)
        self._last_active = last_active
        self._coding = coding

    async def _reprompt_handler(self, timeout: float, prompt: str):
        started = clock.monotonic()
        while (left := timeout - (clock.monotonic() - max(started, self._last_active()))) > 0:
            await asyncio.sleep(left)
        self._reprompt_task = None
        await self.report_user_turn_stopped()
        if self._coding():
            log.debug("candidate quiet after thinking aloud while coding: no nudge")
            return
        # As in Pipecat: words heard after the turn's inference get an answer of their own.
        if not self._awaited:
            await self.push_frame(LLMMessagesAppendFrame(messages=[{"role": "developer", "content": prompt}], run_llm=True))


@dataclass
class CodingAwareTurnStrategies(FilterIncompleteUserTurnStrategies):
    """FilterIncompleteUserTurnStrategies with CodingAwareTurnGate as its gate."""

    last_active: Callable[[], float] | None = None
    coding: Callable[[], bool] | None = None

    def __post_init__(self):
        UserTurnStrategies.__post_init__(self)
        gate = CodingAwareTurnGate(config=self.config, last_active=self.last_active, coding=self.coding)
        self.stop = [*(self.stop or []), gate]
        self._stop_extension = [*(self._stop_extension or []), gate]
