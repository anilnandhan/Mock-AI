"""Groq (OpenAI-style chat completions): cheap, fast reports for early testing."""

import copy
import json
import logging
from functools import lru_cache
from typing import Any

import groq

from ..config import settings
from ..report.prompts import RATING_MAX
from .base import ProviderError

log = logging.getLogger(__name__)


@lru_cache
def get_client() -> groq.AsyncGroq:
    if settings.groq_api_key:
        return groq.AsyncGroq(api_key=settings.groq_api_key)
    return groq.AsyncGroq()  # reads GROQ_API_KEY from the environment


def _loosen_for_groq(schema: Any) -> Any:
    """Groq's strict mode documents only string enums, so turn integer enums
    into plain integers. Values are range-checked after parsing."""
    if isinstance(schema, dict):
        out = {k: _loosen_for_groq(v) for k, v in schema.items()}
        if out.get("type") == "integer" and "enum" in out:
            out.pop("enum")
        return out
    if isinstance(schema, list):
        return [_loosen_for_groq(v) for v in schema]
    return schema


MAX_ATTEMPTS = 3


class GroqProvider:
    name = "groq"

    def __init__(self, interviewer_model: str, report_model: str):
        self.interviewer_model = interviewer_model
        self.report_model = report_model

    async def generate_json(self, system: str, user_text: str, schema: dict, name: str) -> dict:
        # Structured outputs on Groq do not support streaming. gpt-oss sometimes
        # writes JSON that Groq rejects as off-schema; that is worth a retry.
        for attempt in range(MAX_ATTEMPTS):
            try:
                resp = await get_client().chat.completions.create(
                    model=self.report_model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user_text}],
                    response_format={
                        "type": "json_schema",
                        "json_schema": {"name": name, "strict": True, "schema": _loosen_for_groq(copy.deepcopy(schema))},
                    },
                    reasoning_effort="medium",
                    max_completion_tokens=8192,
                )
                break
            except groq.BadRequestError as e:
                if "json_validate_failed" not in str(e) or attempt == MAX_ATTEMPTS - 1:
                    raise
                log.warning("Groq report JSON failed validation (attempt %d of %d)", attempt + 1, MAX_ATTEMPTS)
        choice = resp.choices[0]
        if choice.finish_reason == "length":
            raise ProviderError("The report was cut off. Please try again.")
        data = json.loads(choice.message.content or "")
        # Restore the 0-5 range that the loosened schema could not enforce.
        for score in data.get("ratings", []):
            if isinstance(score.get("score"), int):
                score["score"] = min(RATING_MAX, max(0, score["score"]))
        return data

    def describe_error(self, exc: Exception) -> str:
        if isinstance(exc, ProviderError):
            return str(exc)
        if isinstance(exc, groq.AuthenticationError) or (
            isinstance(exc, groq.GroqError) and "api_key" in str(exc).lower()
        ):
            return "The Groq API key is missing or invalid. Set GROQ_API_KEY in backend/.env and restart the backend."
        if isinstance(exc, groq.RateLimitError) or getattr(exc, "status_code", None) == 413:
            return (
                "Groq's rate limit was hit (the free tier allows only a few thousand tokens per minute). "
                "Wait a minute and try again, or use a shorter interview for testing."
            )
        if isinstance(exc, groq.APIConnectionError):
            return "Could not reach Groq. Check your internet connection and try again."
        return "The interviewer hit an error. Please try again."
