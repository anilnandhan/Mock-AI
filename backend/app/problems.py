import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .config import settings


# Languages a candidate can interview in: id -> name. The ids match the editor's language modes.
LANGUAGES = {"cpp": "C++", "java": "Java", "python": "Python"}
Language = Literal["cpp", "java", "python"]


class Example(BaseModel):
    input: str
    output: str
    explanation: str | None = None


class TrickyCase(BaseModel):
    input: str
    expected: str
    why: str


class FollowUp(BaseModel):
    """One follow-up in the problem's bank. Ren picks from the bank to fit the conversation;
    the tags help her pick, and help keep candidates who got different questions comparable."""

    question: str
    # Relative to the main problem: lets Ren go harder when they are strong and easier when they struggle.
    difficulty: Literal["easier", "same", "harder"]
    # What it tests: why the solution works, a better complexity, a changed constraint, a variation of the
    # problem, a generalisation, or an edge case.
    probes: Literal["why", "complexity", "constraint", "variation", "generalise", "edge_case"]
    answer: str  # checked worked answer: the approach, its complexity and why it works


class Problem(BaseModel):
    id: str
    title: str
    topic: str  # private: never shown to the candidate, since it hints at the approach
    difficulty: Literal["easy", "medium", "hard"]
    statement: str
    examples: list[Example] = Field(min_length=1)
    constraints: list[str]
    starter_code: dict[Language, str]  # one per language in LANGUAGES

    # Private to the interviewer: never sent to the browser.
    reference_solution: str
    optimal_complexity: str
    acceptable_approaches: list[str]
    tricky_cases: list[TrickyCase] = Field(min_length=1)
    clarifying_questions: list[str]
    hints: list[str] = Field(min_length=3, max_length=3)
    follow_ups: list[FollowUp] = Field(min_length=1)
    common_mistakes: list[str]

    @field_validator("starter_code")
    @classmethod
    def _every_language(cls, v: dict[str, str]) -> dict[str, str]:
        missing = set(LANGUAGES) - set(v)
        if missing:
            raise ValueError(f"starter_code is missing {', '.join(sorted(missing))}")
        return v

    def starter(self, language: str) -> str:
        return self.starter_code.get(language) or self.starter_code["cpp"]


class PublicProblem(BaseModel):
    # No topic: it would hint at the approach, as a real interview wouldn't.
    id: str
    title: str
    difficulty: str
    statement: str
    examples: list[Example]
    constraints: list[str]
    starter_code: dict[Language, str]


def to_public(p: Problem) -> PublicProblem:
    return PublicProblem(**p.model_dump(include=set(PublicProblem.model_fields)))


def load_problems(directory: Path) -> dict[str, Problem]:
    problems: dict[str, Problem] = {}
    for path in sorted(directory.glob("*.json")):
        problem = Problem.model_validate(json.loads(path.read_text()))
        if problem.id != path.stem:
            raise ValueError(f"{path.name}: id '{problem.id}' must match the file name")
        problems[problem.id] = problem
    return problems


@lru_cache
def all_problems() -> dict[str, Problem]:
    return load_problems(settings.problems_dir)


def get_problem(problem_id: str) -> Problem | None:
    return all_problems().get(problem_id)
