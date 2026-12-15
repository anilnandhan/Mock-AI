"""The report's fact check: a second read of the report against the interview record.

The report model sometimes misdescribes the interview (credits the interviewer with the
candidate's idea, mixes up two follow-ups, gets a duration wrong). A second read that only
checks facts catches most of it.
"""

import json
import logging
import re

from .. import usage
from ..config import settings
from .prompts import FACT_CHECK_PROMPT, FACT_CHECK_SCHEMA

log = logging.getLogger("app.report")

# Fields a fix never rewrites: the time orders the points, and the evidence is the record's own words.
KEEP_AS_IS = ("time", "evidence")


def _replace_everywhere(obj, old: str, new: str) -> tuple[object, int]:
    """obj with every string in it that contains old rewritten; and how many strings changed."""
    if isinstance(obj, dict):
        out, n = {}, 0
        for k, v in obj.items():
            out[k], m = (v, 0) if k in KEEP_AS_IS else _replace_everywhere(v, old, new)
            n += m
        return out, n
    if isinstance(obj, list):
        pairs = [_replace_everywhere(v, old, new) for v in obj]
        return [p[0] for p in pairs], sum(p[1] for p in pairs)
    if isinstance(obj, str) and old in obj:
        return obj.replace(old, new), 1
    return obj, 0


async def fact_check(record: str, data: dict) -> tuple[dict, list[dict]]:
    """Check the report's statements about what happened against the record, and fix the wrong ones.

    The report model sometimes misdescribes the interview (credits the interviewer with the
    candidate's idea, mixes up two follow-ups, gets a duration wrong). A second read that only
    checks facts catches most of it. Returns the report (fixed where needed) and the fixes made;
    on any failure, the report as it was.
    """
    if not settings.report_check_model or settings.llm_provider != "anthropic":
        return data, []
    from ..providers.anthropic_provider import get_client

    report = {k: v for k, v in data.items() if k not in ("corrections", "score")}
    try:
        async with get_client().messages.stream(
            model=settings.report_check_model,
            max_tokens=8000,
            system=FACT_CHECK_PROMPT,
            messages=[{"role": "user", "content": f"{record}\n\n<report>\n{json.dumps(report, indent=1)}\n</report>"}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": FACT_CHECK_SCHEMA}},
        ) as stream:
            final = await stream.get_final_message()
        usage.record_message("report_check", final)
        fixes = json.loads(next(b.text for b in final.content if b.type == "text"))["fixes"]
    except Exception:  # noqa: BLE001 - an unchecked report is still a report
        log.exception("report fact check failed")
        return data, []
    applied = []
    for fix in fixes:
        if not fix["quote"].strip() or fix["quote"] == fix["fixed"]:
            continue
        if _TIME.search(fix["fixed"]) and not _TIME.search(fix["quote"]):
            log.warning("report fact check: fix adds a time, skipped: %r", fix["fixed"][:120])
            continue
        data, n = _replace_everywhere(data, fix["quote"], fix["fixed"])
        if n:
            applied.append(fix)
        else:
            log.warning("report fact check: quote not found in the report: %r", fix["quote"][:120])
    return data, applied


# A time like 27:50: the candidate never sees times in the report text.
_TIME = re.compile(r"\b\d{1,2}:\d{2}\b")


