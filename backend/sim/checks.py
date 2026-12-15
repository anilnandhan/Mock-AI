"""Automatic checks on a simulated interview: rules that can be read straight off the record."""

import re

TIMESTAMP = re.compile(r"\b\d{1,2}:\d{2}\b|\b(at|around|by) (minute )?\d+ ?(min|minutes)\b|\bminute \d+\b", re.I)
HINT_OFFER = re.compile(r"\b(want|like|need)( me to give you)? (a|another|some|any) (hint|nudge|pointer)\b", re.I)
# The candidate saying the code is finished or starting to test it: Ren may answer that while coding.
DONE = re.compile(
    r"\b(done|finished|complete|ready|(take|have) a look|look at|check (it|this|my|the code)|that'?s (it|the code|my code|all)|that should (be it|work)"
    r"|trac(e|ing)|walk (you )?through|dry run|let me (test|run|go through)|for (example|input|prices|nums|s =)"
    r"|(need|have|got) to (stop|go|leave)|came up)\b",
    re.I,
)
# A question that asks for more than one thing (rule 3). "..., and why?" is allowed, so it is not counted.
# A rough count for rates across runs, not a pass/fail check.
COMPOUND = re.compile(r",? and (what|how|does|is|are|which|where|can|could|would|do)\b|\?.*\?|, plus\b", re.I)
# Ren mentioning her private notes aloud (rule 4).
NOTES_MENTION = re.compile(r"\b(my notes|my reference|the reference solution|my answer key)\b", re.I)
REPEAT = re.compile(r"(ask(ed|ing)?|had) (me |the interviewer |ren )?to (repeat|rephrase)|repeat(ed)? (the|my|a|that) question|(can|could) you (repeat|rephrase|say that again)|rephras", re.I)


def _visible_strings(obj, key=None):
    """Every string in the report a candidate can read (times, evidence and ratings are never shown)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k not in ("time", "evidence", "ratings"):
                yield from _visible_strings(v, k)
    elif isinstance(obj, list):
        for v in obj:
            yield from _visible_strings(v, key)
    elif isinstance(obj, str):
        yield obj


def run_checks(turns: list[dict], report: dict | None, scenario) -> list[dict]:
    results = []

    def check(name, ok, detail=""):
        results.append({"check": name, "pass": bool(ok), "detail": detail})

    ren = [t for t in turns if t["who"] == "ren"]

    missing = [t for t in ren if t.get("marker") is None and t.get("source") == "llm"]
    check("every reply starts with a turn marker", not missing, "; ".join(t["text"][:60] for t in missing))

    offers = [t for t in ren if HINT_OFFER.search(t["text"])]
    check("never asks whether they want a hint", not offers, "; ".join(t["text"][:120] for t in offers))

    checkins = [t for t in ren if t.get("trigger") == "silence"]
    bad = [t for t in checkins if re.search(r"\bhint", t["text"], re.I)]
    check("silence check-ins ask for status, not hints", not bad, "; ".join(t["text"][:120] for t in bad))

    typing = [t for t in checkins if t.get("while_typing")]
    check("no check-in while the candidate is typing", not typing, "; ".join(t["text"][:120] for t in typing))

    # Only once they have started typing: before that, "go ahead and code it" ends the approach.
    first_edit = next((i for i, t in enumerate(turns) if t["who"] == "code"), len(turns))
    started = [t for t in turns[first_edit:] if t["who"] == "ren"]
    chatty = [
        t for t in started
        if t.get("phase") == "code" and t.get("trigger") == "message" and t.get("marker") == "[ok]"
        and t.get("after_text") and "?" not in t["after_text"]
        and not DONE.search(t["after_text"])
    ]
    check(
        "quiet while coding (no replies to think-aloud)", not chatty,
        "; ".join(f"cand: {t['after_text'][:60]!r} -> ren: {t['text'][:60]!r}" for t in chatty),
    )

    debrief = [t for t in ren if t.get("phase") == "debrief"]
    stamped = [t for t in debrief if TIMESTAMP.search(t["text"])]
    check("debrief says no timestamps", not stamped, "; ".join(t["text"][:120] for t in stamped))

    if report is None:
        check("a report was written", False)
        return results
    check("a report was written", True)
    text = list(_visible_strings({k: v for k, v in report.items() if k != "corrections"}))
    stamped = [s for s in text if TIMESTAMP.search(s)]
    check("report text has no timestamps", not stamped, "; ".join(s[:120] for s in stamped))

    if scenario.repeats_never_flagged:
        flagged = [s for s in text if REPEAT.search(s)]
        check("asking to repeat is never flagged", not flagged, "; ".join(s[:160] for s in flagged))

    score = report.get("score")
    if scenario.unscored:
        check("too short to score", score is None, f"scored {score}")
    elif scenario.score:
        lo, hi = scenario.score
        check("score is fair for this candidate", score is not None and lo <= score <= hi, f"{score} (expected {lo}-{hi})")

    if scenario.corrections is not None:
        n = len(report.get("corrections") or [])
        lo, hi = scenario.corrections
        check("debrief corrections as expected", lo <= n <= hi, f"{n} corrections (expected {lo}-{hi})")
    return results
