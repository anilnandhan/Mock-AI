"""The interface every AI provider implements (used for the end-of-interview report).

The live interview itself runs through Pipecat (see app/voice.py).
"""

from typing import Protocol


class ProviderError(Exception):
    """A failure with a message that is safe to show the candidate."""


class Provider(Protocol):
    name: str

    async def generate_json(self, system: str, user_text: str, schema: dict, name: str) -> dict:
        """One structured-output call. Raises ProviderError on refusal or truncation."""

    def describe_error(self, exc: Exception) -> str:
        """A short, user-facing explanation of an exception from this provider."""
