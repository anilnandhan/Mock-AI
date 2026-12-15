"""The one structure every prompt follows (docs/PRODUCTION_PLAN.md, section 8).

A prompt opens with its role: who the model is and the one job of this prompt. Then come
its sections, each marked with the part of the structure it belongs to, always in this order:

    principles  what is true in every situation (shared definitions first)
    guidance    one section per situation, only what is specific to it
    output      what to write or say, and in what form
    data        what each tagged input holds, or the data itself

build_prompt refuses sections out of order, so no prompt can drift from the standard.
"""

from typing import NamedTuple

PRINCIPLES = "principles"
GUIDANCE = "guidance"
OUTPUT = "output"
DATA = "data"
PARTS = (PRINCIPLES, GUIDANCE, OUTPUT, DATA)


class Section(NamedTuple):
    part: str
    heading: str
    body: str


def build_prompt(role: str, *sections: Section) -> str:
    """The role, then each section as "# heading" and its body, in the standard order."""
    if not role.strip():
        raise ValueError("a prompt starts with its role")
    order = [PARTS.index(s.part) for s in sections]  # an unknown part raises here
    if order != sorted(order):
        raise ValueError(f"sections out of order: {[s.part for s in sections]}; expected {PARTS}")
    return "\n\n".join([role, *(f"# {s.heading}\n{s.body}" for s in sections)])
