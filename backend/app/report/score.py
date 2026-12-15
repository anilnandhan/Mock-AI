"""The candidate's score out of 10, worked out from the report's hidden area ratings.

The report model rates each area 1 to 5 against fixed anchors; it never picks the overall
number, which would drift between similar interviews. The weights say what matters most
in a coding interview. Areas the interview never reached (rated 0) are left out, so running
out of time before the follow-ups does not count as doing badly in them. An interview that
ended before the code was finished gets no score.
"""

import math

from .prompts import RATING_MAX

WEIGHTS = {
    "problem_solving": 30,
    "coding": 25,
    "testing": 15,
    "communication": 15,
    "follow_up": 10,
    "clarifying": 5,
}


def overall_score(report: dict) -> float | None:
    """The score out of 10, to the nearest half point; None when there is no score."""
    if not report.get("code_finished"):
        return None
    reached = [r for r in report.get("ratings", []) if r.get("area") in WEIGHTS and r.get("score", 0) > 0]
    total = sum(WEIGHTS[r["area"]] for r in reached)
    if not total:
        return None
    points = sum(WEIGHTS[r["area"]] * min(r["score"], RATING_MAX) / RATING_MAX for r in reached)
    return math.floor(points / total * 20 + 0.5) / 2  # half points round up, not to even
