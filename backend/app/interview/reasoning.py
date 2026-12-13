"""How much Ren thinks before she speaks, by phase."""

from ..config import settings
from ..providers import DEFAULT_MODELS

# Phases where Ren judges what the candidate says (an approach, finished code, a trace, a
# follow-up answer, or what happened, in the debrief). There she thinks briefly before she
# speaks (medium effort by default, INTERVIEWER_JUDGING_EFFORT), so her first words
# ("Right", "Careful") come after she has checked, not before.
# Elsewhere (intro, clarify, wrap-up) she answers at once.
JUDGING_PHASES = frozenset({"approach", "code", "dry_run", "follow_up", "debrief"})


def interviewer_model() -> str:
    """Ren is always Claude in the live call (LLM_PROVIDER only changes the report model)."""
    return (settings.llm_provider == "anthropic" and settings.interviewer_model) or DEFAULT_MODELS["anthropic"]["interviewer"]


def ren_reasoning(model: str, phase: str) -> dict:
    """How Ren reasons before a reply in this phase: {"thinking": {...}, "effort": ...}, or {} for the model's default.

    Sonnet 5.5 only (the default interviewer): short adaptive thinking at the judging
    effort (INTERVIEWER_JUDGING_EFFORT) in the judging phases, no up-front thinking
    ("between_tools") elsewhere.
    """
    if not model.startswith("claude-sonnet-5-5"):
        return {}
    if phase in JUDGING_PHASES:
        return {"thinking": {"type": "adaptive"}, "effort": settings.interviewer_judging_effort}
    return {"thinking": {"type": "between_tools"}, "effort": None}
