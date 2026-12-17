"""Structured schemas for textbook OCR pages and exported lesson packs."""

import re
from collections.abc import Iterable
from datetime import datetime
from math import isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lms.content.books import BookId

PageType = Literal["toc", "content", "answer_key", "cover", "blank", "other"]
BlockKind = Literal[
    "heading",
    "paragraph",
    "formula",
    "figure",
    "table",
    "definition_box",
    "lesson_goals",
    "activity",
    "example",
    "practice",
    "application",
    "question",
    "exercise",
    "note",
    "fun_fact",
    "glossary",
    "answer_key",
]
Difficulty = Literal["easy", "medium", "hard"]


class Block(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str
    kind: BlockKind
    heading_level: Literal[1, 2, 3, 4] | None
    label: str | None
    text_md: str
    alt_text: str | None
    bbox: list[float] | None
    confidence: Literal["high", "medium", "low"]

    @field_validator("id")
    @classmethod
    def check_id(cls, value: str) -> str:
        if not re.fullmatch(r"p[0-9]{4}-b[0-9]{2}", value):
            raise ValueError("Block ID must have the form pNNNN-bNN")
        return value

    @field_validator("bbox")
    @classmethod
    def check_bbox(cls, value: list[float] | None) -> list[float] | None:
        if value is not None:
            if len(value) != 4 or not all(0 <= coordinate <= 1 for coordinate in value):
                raise ValueError("Bounding box requires four coordinates in [0, 1]")
            x_min, y_min, x_max, y_max = value
            if not (x_min < x_max and y_min < y_max):
                raise ValueError("Bounding box must have positive width and height")
        return value


class PageBlocks(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    page_no: int
    page_type: PageType
    printed_page_label: str | None
    continues_from_previous: bool
    blocks: list[Block]
    notes: str | None

    @model_validator(mode="after")
    def check_page_ids(self) -> "PageBlocks":
        if self.page_no < 1:
            raise ValueError("Page number must be positive")
        block_ids = {block.id for block in self.blocks}
        if len(block_ids) != len(self.blocks) or any(
            not block_id.startswith(f"p{self.page_no:04}-") for block_id in block_ids
        ):
            raise ValueError("Block IDs must be unique and belong to the page")
        return self


class KcItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    description: str
    section_anchors: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    common_mistakes: list[str] = Field(default_factory=list)
    example_block_ids: list[str] = Field(default_factory=list)


class Kc(KcItem):
    model_config = ConfigDict(extra="forbid", strict=True)

    section_anchors: list[str] = Field()
    prerequisites: list[str] = Field()
    common_mistakes: list[str] = Field()
    example_block_ids: list[str] = Field()


class GoalCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    goal_index: int
    kc_codes: list[str]


class KcProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    lesson_id: str
    kcs: list[Kc]
    goal_coverage: list[GoalCoverage]


QuestionType = Literal["mcq", "numeric", "short", "essay"]
Grading = Literal["auto", "manual"]
QuestionSourceKind = Literal[
    "example", "practice", "application", "question", "exercise"
]
AnswerSource = Literal[
    "book_solution", "book_answer_key", "ai_generated", "teacher_review", "none"
]


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: str
    text_md: str


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["choice", "numeric", "expression", "text", "none"]
    value: str | None
    tolerance: float | None

    @model_validator(mode="after")
    def check_value(self) -> "Answer":
        value = self.value
        if self.kind == "none":
            if value is not None:
                raise ValueError("An absent answer must have a null value")
        elif not value or not value.strip():
            raise ValueError("An answer requires a value")
        elif self.kind == "numeric" and (
            not re.fullmatch(
                r"[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?",
                value.strip(),
            )
            or not isfinite(float(value.replace(",", ".")))
        ):
            raise ValueError("Numeric answers require a finite number")
        if self.tolerance is not None and (
            self.kind != "numeric" or not isfinite(self.tolerance) or self.tolerance < 0
        ):
            raise ValueError(
                "Tolerance must be a finite nonnegative number for numeric answers"
            )
        return self


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: QuestionSourceKind
    page_no: int
    block_ids: list[str]
    label: str | None
    book_id: BookId | None = None


def check_choices(question_type: QuestionType, choices: list[Choice]) -> None:
    if question_type == "mcq":
        keys = [choice.key for choice in choices]
        if (
            len(keys) < 2
            or len(set(keys)) != len(keys)
            or any(not re.fullmatch(r"[A-Z]", key) for key in keys)
            or any(not choice.text_md.strip() for choice in choices)
        ):
            raise ValueError("MCQ requires at least two distinct, nonempty choices")
    elif choices:
        raise ValueError("Only MCQ can have choices")


def check_question_answer(
    question_type: QuestionType, choices: list[Choice], answer: Answer
) -> None:
    if answer.kind == "none":
        return
    if question_type == "mcq":
        if answer.kind != "choice" or answer.value not in {
            choice.key for choice in choices
        }:
            raise ValueError(
                "MCQ requires exactly one answer key present in its choices"
            )
    elif question_type == "numeric" and answer.kind != "numeric":
        raise ValueError("Numeric questions require a numeric answer")
    elif question_type != "mcq" and answer.kind == "choice":
        raise ValueError("Only MCQ can have a choice answer")


class QuestionItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    question_id: str
    group_id: str | None
    lesson_id: str
    source: Source
    type: QuestionType
    grading: Grading = Field(
        default_factory=lambda fields: (
            "manual" if fields.get("type") == "essay" else "auto"
        )
    )
    stem_md: str
    choices: list[Choice]
    answer: Answer
    solution_md: str | None
    answer_source: AnswerSource
    needs_verification: bool
    kc_codes: list[str]
    difficulty: Difficulty
    figure_assets: list[str]

    @model_validator(mode="after")
    def check_item(self) -> "QuestionItem":
        if (self.type == "essay") != (self.grading == "manual"):
            raise ValueError(
                "Manual grading requires essay, and essay requires manual grading"
            )
        check_choices(self.type, self.choices)
        check_question_answer(self.type, self.choices, self.answer)
        if (self.answer.kind == "none") != (self.answer_source == "none"):
            raise ValueError("Answer and answer source must agree")
        if self.answer_source == "ai_generated" and not self.needs_verification:
            raise ValueError("AI-generated answers require verification")
        return self


class QuestionCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    question_id: str
    agree: bool | None
    second_answer: str | None
    method: Literal["exact", "normalized", "llm"] | None = None


class LessonPackChapter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    no: int
    title: str


class LessonPackSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anchor: str
    title: str
    content_md: str
    kc_codes: list[str] = Field(default_factory=list)
    assets: list[str] = Field(default_factory=list)
    cmid: int | None = None
    page: int | None = None


def best_kc_section(
    sections: Iterable[LessonPackSection], kc_codes: Iterable[str]
) -> LessonPackSection | None:
    """Find the first section with the largest positive KC overlap."""
    codes = set(kc_codes)
    best = None
    best_overlap = 0
    for section in sections:
        overlap = len(codes.intersection(section.kc_codes))
        if overlap > best_overlap:
            best, best_overlap = section, overlap
    return best


class WorkedExample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str
    stem_md: str
    solution_md: str
    kc_codes: list[str] = Field(default_factory=list)
    anchor: str | None = None
    difficulty: Difficulty | None = None
    label: str | None = None


class LessonPack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    lesson_id: str
    book_id: str
    grade: int
    chapter: LessonPackChapter
    title: str
    cmid: int | None = None
    sections: list[LessonPackSection] = Field(default_factory=list)
    kcs: list[KcItem] = Field(default_factory=list)
    worked_examples: list[WorkedExample] = Field(default_factory=list)
    practice_question_ids: list[str] = Field(default_factory=list)
    approved_by: str
    approved_at: datetime
    content_hash: str


class SolutionApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    answer_source: AnswerSource
    answer_checked: bool
    cross_check_agree: bool | None

    @property
    def trusted(self) -> bool:
        match self.answer_source:
            case "book_solution" | "book_answer_key":
                return True
            case "ai_generated":
                return self.cross_check_agree is True
            case "teacher_review":
                return self.answer_checked
            case "none":
                return False


class SolutionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str
    solution_md: str
    kc_codes: list[str] = Field(default_factory=list)
    quiz_cmids: list[int] = Field(default_factory=list)
    lesson_id: str | None = None
    approval: SolutionApproval | None = None
    anchor: str | None = None
    difficulty: Difficulty | None = None


LessonType = Literal["lesson", "practice", "chapter_review", "experiential"]
Strand = Literal["algebra", "geometry", "experiential"]


class Section(BaseModel):
    anchor: str
    title: str
    block_ids: list[str]


class Lesson(BaseModel):
    lesson_id: str
    lesson_no: int
    title: str
    lesson_type: LessonType
    page_start: int
    page_end: int
    sections: list[Section]


class Chapter(BaseModel):
    chapter_no: int
    title: str
    strand: Strand
    lessons: list[Lesson]


class BookTree(BaseModel):
    book_id: str
    grade: int
    title: str
    chapters: list[Chapter]
