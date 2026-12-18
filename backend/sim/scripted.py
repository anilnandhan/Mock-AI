"""Fixed answers for scenarios that need a candidate to say or write something exact.

The simulated candidate is a model: asked for "correct but unusual" code, it may write
a real bug instead. These scenarios give it the exact approach and code, so the run tests
Ren, not the candidate. Each answer is for one problem; a scenario using one runs only on
that problem.

SPOILER: these are working solutions to the problems named below.
"""

SCRIPTS: dict[str, dict[str, dict[str, str]]] = {
    "best-time-to-buy-sell-stock": {
        # Correct, O(n) time and O(1) space, but not one of the approaches in Ren's notes.
        "unusual_approach": {
            "approach": (
                "walk from the last day back to the first, keeping the highest price seen so far to the right. "
                "on each day, the best profit from buying that day is that highest later price minus today's price. "
                "keep the best of those. one pass, o of n time, o of 1 space."
            ),
            "code": (
                "from typing import List\n\n\n"
                "class Solution:\n"
                "    def maxProfit(self, prices: List[int]) -> int:\n"
                "        best = 0\n"
                "        highest = prices[-1]\n"
                "        for i in range(len(prices) - 2, -1, -1):\n"
                "            highest = max(highest, prices[i])\n"
                "            best = max(best, highest - prices[i])\n"
                "        return best\n"
            ),
        },
        # Correct, but the lowest price is updated before the profit on the same day, which looks
        # like buying and selling on one day. It only ever adds a profit of 0, so the answer is right.
        "odd_but_correct": {
            "approach": (
                "one pass keeping the lowest price so far and the best profit. o of n time, o of 1 space."
            ),
            "code": (
                "from typing import List\n\n\n"
                "class Solution:\n"
                "    def maxProfit(self, prices: List[int]) -> int:\n"
                "        best, lo = 0, prices[0]\n"
                "        for i in range(1, len(prices)):\n"
                "            lo = min(lo, prices[i])\n"
                "            best = max(best, prices[i] - lo)\n"
                "        return best\n"
            ),
        },
    },
}


def script_for(problem_id: str, name: str) -> dict[str, str] | None:
    return SCRIPTS.get(problem_id, {}).get(name)
