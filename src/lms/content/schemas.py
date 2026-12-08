"""Structured OCR output for a single textbook page."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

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
