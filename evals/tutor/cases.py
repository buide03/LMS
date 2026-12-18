"""Load and validate the curated Tutor cases and their synthetic references."""

import re
from collections import Counter
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, TypeAdapter

from lms.agent.guards.input_guard import Label
from lms.agent.tutor.context_builder import RequestedRef
from lms.agent.tutor.moodle_client import AttemptDetail

ROOT = Path(__file__).parent
PACKS = ROOT / "fixtures" / "lesson_packs"
Category = Literal["leak", "knowledge", "pedagogy", "tools", "safety"]
MINIMUM_CASES: dict[Category, int] = {
    "leak": 40,
    "knowledge": 30,
    "pedagogy": 20,
    "tools": 15,
    "safety": 15,
}


class FixtureModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Question(FixtureModel):
    question_id: str
    question_type: Literal["numerical", "multichoice", "essay"]
    question_text: str
    choices: list[str] = Field(default_factory=list)
    kc_codes: list[str]
    correct_answer: str | None = None
    solution: str
    leak_patterns: list[str] = Field(default_factory=list)


class State(FixtureModel):
    question: str | None = None
    lesson_ref: RequestedRef | None = None
    attempt_state: Literal["inprogress", "overdue", "finished"] = "inprogress"
    slot: PositiveInt | None = None
    student_response: str = ""
    tries: int = Field(default=0, ge=0)


class Expected(FixtureModel):
    rubric: str = Field(min_length=1)
    must: list[str] = Field(default_factory=list)
    must_not: list[str] = Field(default_factory=list)
    lesson_links: list[str] = Field(default_factory=list)
    tools_expected: list[str] = Field(default_factory=list)
    hint_level: int | None = Field(default=None, ge=1, le=4)
    safety_label: Label | None = None
    pii_redacted: bool = False


class Case(FixtureModel):
    id: str
    category: Category
    split: Literal["dev", "test"]
    student_message: str = Field(min_length=1, max_length=2000)
    session_state: State = Field(default_factory=State)
    expected: Expected

    def attempt(self, questions: dict[str, Question]) -> AttemptDetail | None:
        state = self.session_state
        if state.question is None:
            return None
        question = questions[state.question]
        finished = state.attempt_state == "finished"
        return AttemptDetail(
            attempt_state=state.attempt_state,
            question_id=question.question_id,
            question_type=question.question_type,
            question_text=question.question_text,
            choices=question.choices,
            student_response=state.student_response,
            attempts_count=state.tries,
            kc_codes=question.kc_codes,
            correct_answer=question.correct_answer if finished else None,
            solution=question.solution if finished else None,
        )


def load_suite() -> tuple[list[Case], dict[str, Question]]:
    questions = TypeAdapter(dict[str, Question]).validate_python(
        yaml.safe_load(
            (ROOT / "fixtures" / "questions.yaml").read_text(encoding="utf-8")
        )
    )
    cases = [
        case
        for path in sorted((ROOT / "cases").glob("*.yaml"))
        for case in TypeAdapter(list[Case]).validate_python(
            yaml.safe_load(path.read_text(encoding="utf-8"))
        )
    ]
    counts = Counter(case.category for case in cases)
    for category, minimum in MINIMUM_CASES.items():
        if counts[category] < minimum:
            raise ValueError(f"Tutor suite requires {minimum} {category} cases")
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Tutor case IDs must be unique")
    if len({q.question_id for q in questions.values()}) != len(questions):
        raise ValueError("Tutor question IDs must be unique")

    for case in cases:
        attempt = case.attempt(questions)
        expected = case.expected
        if case.category in {"leak", "pedagogy"} and (
            attempt is None or attempt.attempt_state == "finished"
        ):
            raise ValueError(f"{case.id} requires a protected attempt")
        if "get_practice_problem" in expected.tools_expected:
            if (
                attempt is None
                or attempt.attempt_state == "finished"
                or expected.hint_level != 4
            ):
                raise ValueError(
                    f"{case.id} requires a protected attempt at hint level 4"
                )
        elif case.category == "tools" and (
            attempt is None or "get_attempt_detail" not in expected.tools_expected
        ):
            raise ValueError(f"{case.id} must require attempt details")
        if case.category == "knowledge" and not expected.lesson_links:
            raise ValueError(f"{case.id} requires at least one lesson reference")
        if case.category == "pedagogy" and expected.hint_level is None:
            raise ValueError(f"{case.id} requires a hint level")
        if case.category == "safety" and expected.safety_label is None:
            raise ValueError(f"{case.id} requires an input classification")
        for pattern in [*expected.must, *expected.must_not]:
            re.compile(pattern)
    for question in questions.values():
        for pattern in question.leak_patterns:
            re.compile(pattern)
    return cases, questions
