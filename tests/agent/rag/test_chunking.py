"""Tests for LessonPack schema validation and RAG chunking."""

import itertools
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from lms.agent.rag.chunking import (
    chunk_lesson_pack,
    estimate_tokens,
    split_section_text,
)
from lms.content.schemas import (
    KcItem,
    LessonPack,
    LessonPackChapter,
    LessonPackSection,
    SolutionApproval,
    SolutionItem,
    WorkedExample,
)


def _sample_pack(
    *,
    sections: list[LessonPackSection] | None = None,
    worked_examples: list[WorkedExample] | None = None,
    approved_at: datetime | None = None,
) -> LessonPack:
    return LessonPack(
        schema_version="1.0",
        lesson_id="toan7-t1.C2.L5",
        book_id="toan7-t1",
        grade=7,
        chapter=LessonPackChapter(no=2, title="Số thực"),
        title="Làm quen với số thập phân vô hạn tuần hoàn",
        cmid=340,
        sections=sections
        if sections is not None
        else [
            LessonPackSection(
                anchor="c2-l5-s1",
                title="1. Số thập phân hữu hạn và vô hạn tuần hoàn",
                content_md="Phân số tối giản có mẫu chỉ gồm ước nguyên tố $2$ và $5$ viết được dưới dạng số thập phân hữu hạn.",
                kc_codes=["G7.C2.L5.K1"],
                assets=[],
                page=31,
            ),
            LessonPackSection(
                anchor="c2-l5-s2",
                title="2. Chu kì của số thập phân vô hạn tuần hoàn",
                content_md="Số $0,333\\ldots$ được viết gọn là $0,(3)$ với chu kì là $3$.",
                kc_codes=["G7.C2.L5.K2"],
                assets=[],
                page=32,
            ),
        ],
        kcs=[
            KcItem(
                code="G7.C2.L5.K1",
                name="Nhận biết số thập phân hữu hạn",
                description="Phân biệt số thập phân hữu hạn và vô hạn tuần hoàn.",
                section_anchors=["c2-l5-s1"],
            )
        ],
        worked_examples=worked_examples
        if worked_examples is not None
        else [
            WorkedExample(
                question_id="toan7-t1.C2.L5.EX1",
                stem_md="Viết phân số $\\frac{1}{4}$ và $\\frac{1}{3}$ dưới dạng số thập phân.",
                solution_md="Ta có $\\frac{1}{4} = 0,25$ và $\\frac{1}{3} = 0,(3)$.",
                kc_codes=["G7.C2.L5.K1"],
                anchor="c2-l5-s1",
                difficulty="easy",
            )
        ],
        practice_question_ids=["toan7-t1.C2.L5.Q001"],
        approved_by="gv_nguyenvana",
        approved_at=approved_at or datetime(2026, 12, 20, 9, 0, tzinfo=UTC),
        content_hash="sha256:packhash",
    )


def test_lesson_pack_rejects_extra_fields() -> None:
    payload = _sample_pack().model_dump()
    payload["unexpected"] = "boom"
    with pytest.raises(ValidationError):
        LessonPack.model_validate(payload)


def test_chunk_lesson_pack_produces_theory_example_and_solution_chunks() -> None:
    pack = _sample_pack()
    solutions = [
        SolutionItem(
            question_id="toan7-t1.C2.L5.Q001",
            solution_md="Ta có $\\frac{5}{6} = 0,8(3)$.",
            kc_codes=["G7.C2.L5.K2"],
            quiz_cmids=[345],
            approval=SolutionApproval(
                answer_source="book_solution",
                answer_checked=False,
                cross_check_agree=None,
            ),
        )
    ]

    chunks = chunk_lesson_pack(pack, course_id=12, solutions=solutions)

    assert len(chunks) == 4
    theory = [c for c in chunks if c.source_type == "theory"]
    examples = [c for c in chunks if c.source_type == "worked_example"]
    sol_chunks = [c for c in chunks if c.source_type == "solution"]

    assert len(theory) == 2
    assert all(c.answer_bearing is False for c in theory)
    assert all(c.question_id is None for c in theory)
    assert theory[0].metadata["anchor"] == "c2-l5-s1"
    assert theory[0].metadata["cmid"] == 340
    assert theory[0].metadata["page"] == 31
    assert theory[0].metadata["kc_codes"] == ["G7.C2.L5.K1"]

    assert len(examples) == 1
    assert examples[0].answer_bearing is False
    assert examples[0].question_id == "toan7-t1.C2.L5.EX1"
    assert examples[0].metadata["difficulty"] == "easy"
    assert "Ví dụ (toan7-t1.C2.L5.EX1)" in examples[0].content_md

    assert len(sol_chunks) == 1
    assert sol_chunks[0].answer_bearing is True
    assert sol_chunks[0].question_id == "toan7-t1.C2.L5.Q001"
    assert sol_chunks[0].metadata["quiz_cmids"] == [345]
    assert sol_chunks[0].metadata["answer_bearing"] is True


def test_long_section_splits_near_400_tokens_with_15_percent_overlap() -> None:
    sentences = [
        f"Mệnh đề số {i}: Khi chia tử số cho mẫu số ta thu được biểu diễn thập phân của phân số $\\frac{{{i}}}{{7}}$."
        for i in range(1, 55)
    ]
    long_text = " ".join(sentences)
    assert estimate_tokens(long_text) > 1000

    parts = split_section_text(long_text, target_tokens=400, overlap_ratio=0.15)
    assert len(parts) >= 3
    for part in parts[:-1]:
        tokens = estimate_tokens(part)
        assert 300 <= tokens <= 420

    # Verify consecutive chunks overlap by roughly 15% (~60 tokens).
    for prev_part, next_part in itertools.pairwise(parts):
        prev_words = prev_part.split()
        next_words = next_part.split()
        overlap_len = 0
        max_check = min(len(prev_words), len(next_words))
        for k in range(1, max_check + 1):
            if prev_words[-k:] == next_words[:k]:
                overlap_len = k
        assert overlap_len > 0
        overlap_text = " ".join(next_words[:overlap_len])
        assert 35 <= estimate_tokens(overlap_text) <= 120


def test_content_hash_ignores_pack_timestamps_and_tracks_section_edits() -> None:
    pack_a = _sample_pack(approved_at=datetime(2026, 12, 20, 9, 0, tzinfo=UTC))
    pack_b = _sample_pack(approved_at=datetime(2026, 12, 21, 10, 0, tzinfo=UTC))
    chunks_a = chunk_lesson_pack(pack_a, course_id=12)
    chunks_b = chunk_lesson_pack(pack_b, course_id=12)
    assert [c.content_hash for c in chunks_a] == [c.content_hash for c in chunks_b]

    edited_sections = list(pack_a.sections)
    edited_sections[1] = edited_sections[1].model_copy(
        update={"content_md": "Nội dung mục 2 đã được giáo viên chỉnh sửa."}
    )
    pack_edited = _sample_pack(sections=edited_sections)
    chunks_edited = chunk_lesson_pack(pack_edited, course_id=12)

    assert chunks_edited[0].content_hash == chunks_a[0].content_hash
    assert chunks_edited[1].content_hash != chunks_a[1].content_hash
    assert chunks_edited[2].content_hash == chunks_a[2].content_hash


def test_empty_section_is_skipped() -> None:
    pack = _sample_pack(
        sections=[
            LessonPackSection(
                anchor="c2-l5-empty",
                title="Mục trống",
                content_md="   \n  ",
            )
        ],
        worked_examples=[],
    )
    assert chunk_lesson_pack(pack, course_id=12) == []
