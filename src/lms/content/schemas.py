"""Structured schemas for textbook OCR pages and exported lesson packs."""

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


class WorkedExample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str
    stem_md: str
    solution_md: str
    kc_codes: list[str] = Field(default_factory=list)
    anchor: str | None = None
    difficulty: Difficulty | None = None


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


class SolutionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str
    solution_md: str
    kc_codes: list[str] = Field(default_factory=list)
    quiz_cmids: list[int] = Field(default_factory=list)
    lesson_id: str | None = None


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
