"""Unit tests for lesson pack discovery, solution matching, and ingest errors."""

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from lms.agent.rag import ingest
from lms.agent.rag.chunking import ChunkSpec
from lms.agent.rag.embed import FakeEmbedder
from lms.agent.rag.ingest import (
    IngestError,
    _resolve_solutions_for_file,
    ingest_chunks,
    ingest_path,
    load_lesson_pack,
    load_solutions,
)
from lms.content.schemas import (
    LessonPack,
    LessonPackChapter,
    LessonPackSection,
    SolutionApproval,
    SolutionItem,
)


def _pack(lesson_id: str, practice_ids: list[str] | None = None) -> LessonPack:
    return LessonPack(
        schema_version="1.0",
        lesson_id=lesson_id,
        book_id="toan7-t1",
        grade=7,
        chapter=LessonPackChapter(no=2, title="Số thực"),
        title="Bài học mẫu",
        sections=[
            LessonPackSection(
                anchor="s1",
                title="1. Mở đầu",
                content_md="Nội dung lý thuyết mẫu.",
            )
        ],
        practice_question_ids=practice_ids or [],
        approved_by="gv_test",
        approved_at=datetime(2026, 12, 20, 9, 0, tzinfo=UTC),
        content_hash="sha256:test",
    )


def test_load_lesson_pack_and_solutions_errors(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="Không thể đọc lesson pack"):
        load_lesson_pack(tmp_path / "missing.json")

    bad_pack = tmp_path / "bad_pack.json"
    bad_pack.write_text('{"invalid": true}', encoding="utf-8")
    with pytest.raises(IngestError, match="Lesson pack không hợp lệ"):
        load_lesson_pack(bad_pack)

    with pytest.raises(IngestError, match="Không thể đọc tệp lời giải"):
        load_solutions(tmp_path / "missing_sol.json")

    bad_sol = tmp_path / "bad_sol.json"
    bad_sol.write_text('[{"question_id": 123}]', encoding="utf-8")
    with pytest.raises(IngestError, match="Tệp lời giải không hợp lệ"):
        load_solutions(bad_sol)


def test_resolve_solutions_for_file_filters_by_lesson_and_practice_ids(
    tmp_path: Path,
) -> None:
    packs_dir = tmp_path / "lesson_packs"
    packs_dir.mkdir()
    pack_a = _pack("toan7-t1.C2.L5", ["toan7-t1.C2.L5.Q001"])
    pack_b = _pack("toan7-t1.C2.L6", ["toan7-t1.C2.L6.Q001"])
    p_a = packs_dir / "toan7-t1.C2.L5.json"
    p_b = packs_dir / "toan7-t1.C2.L6.json"
    p_a.write_text(pack_a.model_dump_json(), encoding="utf-8")
    p_b.write_text(pack_b.model_dump_json(), encoding="utf-8")

    sols = [
        SolutionItem(question_id="toan7-t1.C2.L5.Q001", solution_md="Giải 1"),
        SolutionItem(
            question_id="EXT-1",
            solution_md="Giải ext",
            lesson_id="toan7-t1.C2.L5",
        ),
        SolutionItem(question_id="toan7-t1.C2.L6.Q001", solution_md="Giải 2"),
    ]
    (tmp_path / "solutions.json").write_text(
        json.dumps([s.model_dump() for s in sols], ensure_ascii=False),
        encoding="utf-8",
    )

    matched = _resolve_solutions_for_file(p_a, pack_a, None)
    assert [s.question_id for s in matched] == ["toan7-t1.C2.L5.Q001", "EXT-1"]


@pytest.mark.parametrize("directory", [False, True])
def test_ingest_skips_legacy_and_untrusted_solutions(tmp_path, monkeypatch, directory):
    lesson_id = "toan7-t1.C2.L5"
    pack_path = tmp_path / f"{lesson_id}.json"
    pack_path.write_text(_pack(lesson_id).model_dump_json(), encoding="utf-8")
    approvals = [
        None,
        SolutionApproval(
            answer_source="ai_generated", answer_checked=True, cross_check_agree=False
        ),
        SolutionApproval(
            answer_source="ai_generated", answer_checked=True, cross_check_agree=None
        ),
        SolutionApproval(
            answer_source="teacher_review", answer_checked=False, cross_check_agree=None
        ),
        SolutionApproval(
            answer_source="ai_generated", answer_checked=False, cross_check_agree=True
        ),
        SolutionApproval(
            answer_source="teacher_review", answer_checked=True, cross_check_agree=False
        ),
    ]
    solutions = [
        SolutionItem(
            question_id=f"{lesson_id}.Q{number:03}",
            lesson_id=lesson_id,
            solution_md=f"Lời giải {number}.",
            approval=approval,
        ).model_dump(exclude={"approval"} if approval is None else None)
        for number, approval in enumerate(approvals, start=1)
    ]
    (tmp_path / "solutions.json").write_text(json.dumps(solutions), encoding="utf-8")
    persist = Mock()
    monkeypatch.setattr(ingest, "ingest_chunks", persist)
    ingest_path(
        None,
        FakeEmbedder(),
        course_id=1,
        pack_path=tmp_path if directory else pack_path,
    )
    assert [
        chunk.question_id
        for chunk in persist.call_args.kwargs["chunks"]
        if chunk.answer_bearing
    ] == [f"{lesson_id}.Q005", f"{lesson_id}.Q006"]


def test_ingest_old_solution_infers_anchor_and_is_idempotent(tmp_path: Path) -> None:
    lesson_id = "toan7-t1.C2.L5"
    pack = _pack(lesson_id)
    pack.sections[0].kc_codes = ["G7.C2.L5.K1"]
    (tmp_path / f"{lesson_id}.json").write_text(
        pack.model_dump_json(), encoding="utf-8"
    )
    solution = SolutionItem(
        question_id=f"{lesson_id}.Q001",
        lesson_id=lesson_id,
        solution_md="Lời giải.",
        kc_codes=pack.sections[0].kc_codes,
        approval=SolutionApproval(
            answer_source="book_solution", answer_checked=False, cross_check_agree=None
        ),
    )
    (tmp_path / "solutions.json").write_text(
        json.dumps([solution.model_dump(exclude={"anchor", "difficulty"})]),
        encoding="utf-8",
    )
    session = Mock()
    persisted_hashes = set()
    session.scalars.return_value.all.side_effect = lambda: list(persisted_hashes)
    session.add.side_effect = lambda row: persisted_hashes.add(row.content_hash)
    embedder = FakeEmbedder()

    first = ingest_path(session, embedder, course_id=1, pack_path=tmp_path)
    assert first.inserted == 2
    (stored,) = [
        call.args[0]
        for call in session.add.call_args_list
        if call.args[0].answer_bearing
    ]
    assert stored.meta["anchor"] == "s1"
    assert stored.meta["section_title"] == "1. Mở đầu"
    assert stored.meta["difficulty"] is None

    second = ingest_path(session, embedder, course_id=1, pack_path=tmp_path)
    assert (second.inserted, second.deleted, second.unchanged) == (0, 0, 2)
    assert session.add.call_count == 2
    session.execute.assert_not_called()
    assert embedder.call_count == 1


def test_ingest_path_and_chunks_validation_errors(tmp_path: Path) -> None:
    embedder = FakeEmbedder()
    with pytest.raises(IngestError, match="Không tìm thấy đường dẫn"):
        ingest_path(
            None,  # type: ignore[arg-type]
            embedder,
            course_id=1,
            pack_path=tmp_path / "nope",
        )

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(IngestError, match="Không tìm thấy tệp lesson pack JSON"):
        ingest_path(
            None,  # type: ignore[arg-type]
            embedder,
            course_id=1,
            pack_path=empty_dir,
        )

    with pytest.raises(IngestError, match="course_id phải là số nguyên dương"):
        ingest_chunks(
            None,  # type: ignore[arg-type]
            embedder,
            course_id=0,
            chunks=[
                ChunkSpec(
                    lesson_id="L1",
                    source_type="theory",
                    content_md="abc",
                    metadata={},
                    answer_bearing=False,
                    question_id=None,
                    content_hash="sha256:x",
                )
            ],
        )
