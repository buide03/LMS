"""Chunking logic for LessonPack theory sections, worked examples, and solutions."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from lms.content.schemas import (
    LessonPack,
    LessonPackSection,
    SolutionItem,
    WorkedExample,
    best_kc_section,
)

SourceType = Literal["theory", "worked_example", "solution"]

DEFAULT_TARGET_TOKENS = 400
DEFAULT_OVERLAP_RATIO = 0.15

_TOKEN_RE = re.compile(r"\\[A-Za-z]+|\d+|[^\W\d_]+|[^\s\w]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n")
_TABLE_RE = re.compile(r"(^\|[^\n]*(?:\n\|[^\n]*)*)", re.MULTILINE)
_PAGE_REFERENCE_RE = re.compile(
    r"\s*\((?:trang|tr\.)\s*\d+(?:\s*[–-]\s*\d+)?\)", re.IGNORECASE
)
_EXAMPLE_LABEL_RE = re.compile(r"^Ví dụ\s*\d+")


@dataclass(frozen=True, slots=True)
class ChunkSpec:
    """Normalized chunk ready for deduplication, embedding, and DB insertion."""

    lesson_id: str
    source_type: SourceType
    content_md: str
    metadata: dict[str, Any]
    answer_bearing: bool
    question_id: str | None
    content_hash: str


def estimate_tokens(text: str) -> int:
    """Estimate XLM-RoBERTa/bge-m3 token count for Vietnamese Markdown + LaTeX."""
    stripped = text.strip()
    if not stripped:
        return 0
    pieces = _TOKEN_RE.findall(stripped)
    if not pieces:
        return 0
    return max(1, math.ceil(len(pieces) * 1.15))


def strip_page_references(text: str) -> str:
    """Remove parenthesized printed-page references from RAG text."""
    return _PAGE_REFERENCE_RE.sub("", text).strip()


def _split_into_units(text: str, max_tokens: int) -> list[tuple[str, str]]:
    """Split into text units, keeping each Markdown table together."""
    units: list[tuple[str, str]] = []
    # Captured groups are tables, with prose between them.
    for index, block in enumerate(_TABLE_RE.split(text)):
        if index % 2:
            units.append((block, "\n\n" if units else ""))
            continue
        for paragraph in re.split(r"\n\s*\n", block):
            if paragraph := paragraph.strip():
                _append_paragraph(units, paragraph, max_tokens)
    return units


def _append_paragraph(
    units: list[tuple[str, str]], paragraph: str, max_tokens: int
) -> None:
    para_sep = "" if not units else "\n\n"
    if estimate_tokens(paragraph) <= max_tokens:
        units.append((paragraph, para_sep))
        return

    sentences = [
        s.strip() for s in _SENTENCE_SPLIT_RE.split(paragraph) if s and s.strip()
    ]
    for s_idx, sentence in enumerate(sentences):
        sent_sep = para_sep if s_idx == 0 else " "
        if estimate_tokens(sentence) <= max_tokens:
            units.append((sentence, sent_sep))
            continue

        words = sentence.split()
        for w_idx, word in enumerate(words):
            word_sep = sent_sep if w_idx == 0 else " "
            units.append((word, word_sep))


def split_section_text(
    text: str,
    *,
    target_tokens: int = DEFAULT_TARGET_TOKENS,
    overlap_ratio: float = DEFAULT_OVERLAP_RATIO,
) -> list[str]:
    """Split Markdown text into ~target_tokens chunks with fractional overlap."""
    if target_tokens <= 0:
        raise ValueError("target_tokens must be positive")
    if not (0.0 <= overlap_ratio < 1.0):
        raise ValueError("overlap_ratio must be in [0.0, 1.0)")

    stripped = text.strip()
    if not stripped:
        return []

    if estimate_tokens(stripped) <= target_tokens:
        return [stripped]

    units = _split_into_units(stripped, target_tokens)
    if not units:
        return []

    unit_tokens = [estimate_tokens(unit) for unit, _ in units]
    overlap_tokens = round(target_tokens * overlap_ratio)

    chunks: list[str] = []
    start = 0
    n = len(units)
    while start < n:
        total = 0
        end = start
        while end < n:
            next_tokens = unit_tokens[end]
            if end > start and total + next_tokens > target_tokens:
                break
            total += next_tokens
            end += 1

        chunk_parts = [units[start][0]]
        for idx in range(start + 1, end):
            unit_text, sep = units[idx]
            chunk_parts.append((sep or " ") + unit_text)
        chunks.append("".join(chunk_parts).strip())

        if end >= n:
            break

        if overlap_tokens <= 0 or unit_tokens[end] > target_tokens:
            start = end
            continue

        overlap_acc = 0
        next_start = end
        while next_start > start + 1 and overlap_acc < overlap_tokens:
            next_start -= 1
            overlap_acc += unit_tokens[next_start]
        if next_start <= start:
            next_start = start + 1
        start = next_start

    return chunks


def compute_content_hash(
    *,
    course_id: int,
    lesson_id: str,
    source_type: SourceType,
    content_md: str,
    metadata: dict[str, Any],
    answer_bearing: bool,
    question_id: str | None,
) -> str:
    """Compute deterministic sha256 digest of a chunk's content and metadata."""
    payload = {
        "courseid": course_id,
        "lesson_id": lesson_id,
        "source_type": source_type,
        "content_md": content_md,
        "metadata": metadata,
        "answer_bearing": answer_bearing,
        "question_id": question_id,
    }
    canonical = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _format_worked_example(example: WorkedExample, number: int) -> str:
    stem = example.stem_md.strip()
    solution = example.solution_md.strip()
    label = strip_page_references(example.label or "")
    if not _EXAMPLE_LABEL_RE.match(label):
        label = f"Ví dụ {number}"
    parts = [f"**{label}**"]
    if stem:
        parts.append(stem)
    if solution:
        parts.append(f"**Lời giải:**\n\n{solution}")
    return strip_page_references("\n\n".join(parts).replace(example.question_id, ""))


def chunk_solution(
    solution: SolutionItem,
    *,
    course_id: int,
    lesson_id: str,
    sections: Sequence[LessonPackSection] = (),
) -> ChunkSpec | None:
    """Build a single answer-bearing chunk for an exercise solution."""
    content_md = strip_page_references(solution.solution_md)
    if not content_md or solution.approval is None or not solution.approval.trusted:
        return None
    anchor = solution.anchor
    if anchor is None:
        section = best_kc_section(sections, solution.kc_codes)
        anchor = section.anchor if section is not None else None
    else:
        section = next((item for item in sections if item.anchor == anchor), None)
    metadata: dict[str, Any] = {
        "courseid": course_id,
        "lesson_id": lesson_id,
        "question_id": solution.question_id,
        "quiz_cmids": list(solution.quiz_cmids),
        "kc_codes": list(solution.kc_codes),
        "anchor": anchor,
        "section_title": strip_page_references(section.title) if section else None,
        "difficulty": solution.difficulty,
        "answer_bearing": True,
        "solution_approved": True,
    }
    content_hash = compute_content_hash(
        course_id=course_id,
        lesson_id=lesson_id,
        source_type="solution",
        content_md=content_md,
        metadata=metadata,
        answer_bearing=True,
        question_id=solution.question_id,
    )
    return ChunkSpec(
        lesson_id=lesson_id,
        source_type="solution",
        content_md=content_md,
        metadata=metadata,
        answer_bearing=True,
        question_id=solution.question_id,
        content_hash=content_hash,
    )


def chunk_lesson_pack(
    pack: LessonPack,
    *,
    course_id: int,
    solutions: Sequence[SolutionItem] = (),
    target_tokens: int = DEFAULT_TARGET_TOKENS,
    overlap_ratio: float = DEFAULT_OVERLAP_RATIO,
) -> list[ChunkSpec]:
    """Split a LessonPack and its associated exercise solutions into RAG chunks."""
    chunks: list[ChunkSpec] = []
    section_titles = {
        section.anchor: strip_page_references(section.title)
        for section in pack.sections
    }
    lesson_title = strip_page_references(pack.title)

    for section in pack.sections:
        body = strip_page_references(section.content_md)
        if not body:
            continue
        title = section_titles[section.anchor]
        heading_prefix = ""
        if title and not body.lstrip().startswith("#"):
            heading_prefix = f"### {title}\n\n"
        heading_tokens = estimate_tokens(heading_prefix)
        body_budget = max(max(50, target_tokens // 2), target_tokens - heading_tokens)
        parts = split_section_text(
            body, target_tokens=body_budget, overlap_ratio=overlap_ratio
        )
        total_parts = len(parts)
        cmid = section.cmid if section.cmid is not None else pack.cmid
        for idx, part in enumerate(parts):
            content_md = f"{heading_prefix}{part}" if heading_prefix else part
            metadata: dict[str, Any] = {
                "courseid": course_id,
                "lesson_id": pack.lesson_id,
                "book_id": pack.book_id,
                "chapter_no": pack.chapter.no,
                "lesson_title": lesson_title,
                "cmid": cmid,
                "anchor": section.anchor,
                "section_title": title,
                "kc_codes": list(section.kc_codes),
                "page": section.page,
                "chunk_index": idx,
                "chunk_count": total_parts,
            }
            content_hash = compute_content_hash(
                course_id=course_id,
                lesson_id=pack.lesson_id,
                source_type="theory",
                content_md=content_md,
                metadata=metadata,
                answer_bearing=False,
                question_id=None,
            )
            chunks.append(
                ChunkSpec(
                    lesson_id=pack.lesson_id,
                    source_type="theory",
                    content_md=content_md,
                    metadata=metadata,
                    answer_bearing=False,
                    question_id=None,
                    content_hash=content_hash,
                )
            )

    for number, example in enumerate(pack.worked_examples, start=1):
        content_md = _format_worked_example(example, number)
        metadata = {
            "courseid": course_id,
            "lesson_id": pack.lesson_id,
            "book_id": pack.book_id,
            "cmid": pack.cmid,
            "anchor": example.anchor,
            "section_title": section_titles.get(example.anchor)
            if example.anchor
            else None,
            "question_id": example.question_id,
            "kc_codes": list(example.kc_codes),
            "difficulty": example.difficulty,
        }
        content_hash = compute_content_hash(
            course_id=course_id,
            lesson_id=pack.lesson_id,
            source_type="worked_example",
            content_md=content_md,
            metadata=metadata,
            answer_bearing=False,
            question_id=example.question_id,
        )
        chunks.append(
            ChunkSpec(
                lesson_id=pack.lesson_id,
                source_type="worked_example",
                content_md=content_md,
                metadata=metadata,
                answer_bearing=False,
                question_id=example.question_id,
                content_hash=content_hash,
            )
        )

    for solution in solutions:
        lesson_id = solution.lesson_id or pack.lesson_id
        chunk = chunk_solution(
            solution, course_id=course_id, lesson_id=lesson_id, sections=pack.sections
        )
        if chunk is not None:
            chunks.append(chunk)

    return chunks
