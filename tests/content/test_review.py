import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from lms.content import cli
from lms.content.export.lesson_pack import run_export
from lms.content.review.editing import (
    SectionEdit,
    edit_kcs,
    edit_page,
    edit_question,
    edit_structure,
)
from lms.content.review.loader import (
    ReviewInputError,
    ReviewSources,
    book_ids,
    filter_questions,
    lessons,
    page_id,
)
from lms.content.review.readiness import effective_tree, evaluate_readiness
from lms.content.review.store import ReviewError, ReviewStore
from lms.content.schemas import BookTree, KcProposal, QuestionItem
from tests.fixtures.review_demo import (
    BOOK_ID,
    CASES,
    CHAPTER_REVIEW_ID,
    EXPERIENTIAL_ID,
    KC_CODE,
    LESSON_ID,
    PRACTICE_ID,
    SECTION,
    create_review_demo,
)

REVIEWER = "Giáo viên thử nghiệm"


@pytest.fixture
def review_store(tmp_path: Path) -> ReviewStore:
    work = create_review_demo(tmp_path)
    return ReviewStore(tmp_path / "review" / "review.sqlite", ReviewSources(work))


def test_review_loads_artifacts_and_orders_pages(review_store, tmp_path):
    sources = review_store.sources
    assert book_ids(tmp_path) == [BOOK_ID]
    assert sources.ordered_pages() == [2, 1, 3, 4, 5]
    assert sources.qa_scores == {1: 2, 2: 3, 3: 2}
    assert "Trích đoạn" in sources.findings[2][0].message
    assert sources.page_image(2) == sources.work / "pages" / "p0002.png"
    assert CASES in sources.pages[2].blocks[0].text_md
    assert review_store.effective("lesson_tree", LESSON_ID) == sources.tree
    assert review_store.effective("kc_set", LESSON_ID) == sources.kcs[LESSON_ID]
    question = sources.questions[LESSON_ID][0]
    assert review_store.effective("question", question.question_id) == question
    assert review_store.effective("kc_set", PRACTICE_ID) is None


def test_partial_book_without_tree_or_optional_artifacts(tmp_path):
    work = create_review_demo(tmp_path)
    (work / "questions" / f"{LESSON_ID}.json").unlink()
    (work / "qa" / "report.json").unlink()
    (work / "ocr" / "p0001.assets.json").write_text("not OCR", encoding="utf-8")
    sources = ReviewSources(work)
    assert sources.questions[LESSON_ID] == []
    assert sources.findings == {}
    assert sources.ordered_pages() == [1, 2, 3, 4, 5]
    (work / "structure" / "tree.json").unlink()
    partial = ReviewSources(work)
    assert partial.tree is None
    assert len(partial.pages) == 5
    assert evaluate_readiness(partial, {}) == {}


@pytest.mark.parametrize(
    "artifact",
    [
        "ocr/p0001.json",
        "structure/tree.json",
        f"kc/{LESSON_ID}.json",
        f"questions/{LESSON_ID}.json",
    ],
)
def test_loader_reports_invalid_artifacts(tmp_path, artifact):
    work = create_review_demo(tmp_path)
    (work / artifact).write_text("invalid JSON", encoding="utf-8")
    with pytest.raises(ReviewInputError, match=Path(artifact).name):
        ReviewSources(work)


def test_loader_keeps_subitem_ids_and_cross_checks(tmp_path):
    work = create_review_demo(tmp_path)
    path = work / "questions" / f"{LESSON_ID}.json"
    first, second, standalone = json.loads(path.read_bytes())
    subitem_ids = [f"{LESSON_ID}.Q001a", f"{LESSON_ID}.Q001b"]
    group_id = f"{LESSON_ID}.G001"
    for row, question_id in zip((first, second), subitem_ids, strict=True):
        row.update(question_id=question_id, group_id=group_id)
    path.write_text(json.dumps([first, second, standalone]), encoding="utf-8")
    path.with_suffix(".check.json").write_text(
        json.dumps(
            [
                {"question_id": qid, "agree": True, "second_answer": "3"}
                for qid in subitem_ids
            ]
        ),
        encoding="utf-8",
    )

    sources = ReviewSources(work)

    assert [item.question_id for item in sources.questions[LESSON_ID]] == [
        *subitem_ids,
        standalone["question_id"],
    ]
    assert [sources.generated["question", qid].group_id for qid in subitem_ids] == [
        group_id,
        group_id,
    ]
    assert list(sources.question_checks) == subitem_ids


@pytest.mark.parametrize("suffix", ["Q01a", "Q0001", "Q001A", "Q001ab"])
def test_loader_rejects_malformed_question_ids(tmp_path, suffix):
    work = create_review_demo(tmp_path)
    path = work / "questions" / f"{LESSON_ID}.json"
    items = json.loads(path.read_bytes())
    items[0]["question_id"] = f"{LESSON_ID}.{suffix}"
    path.write_text(json.dumps(items), encoding="utf-8")

    with pytest.raises(ReviewInputError, match="Mã câu hỏi không hợp lệ"):
        ReviewSources(work)


def test_review_state_history_and_effective_content(review_store):
    store = review_store
    path = store.sources.work / "ocr" / "p0001.json"
    original_bytes = path.read_bytes()
    original = store.sources.pages[1]
    ref = page_id(BOOK_ID, 1)
    assert store.get("page", ref) is None
    assert store.effective("page", ref) == original
    edited = edit_page(
        original,
        [
            ("Tiêu đề đã sửa", "heading"),
            ("Giải thích đã sửa", "paragraph"),
            ("Bài tập đã sửa", "exercise"),
        ],
    )
    draft = store.save("page", ref, "draft", reviewer=REVIEWER, payload=edited)
    approved = store.approve(
        "page", ref, reviewer=f"  {REVIEWER} ", note="Đã đối chiếu ảnh"
    )
    assert approved.reviewer == REVIEWER
    assert approved.note == "Đã đối chiếu ảnh"
    assert datetime.fromisoformat(approved.updated_at).utcoffset().total_seconds() == 0
    assert store.approve("page", ref, reviewer=REVIEWER, note=approved.note) == approved
    rejected = store.save("page", ref, "rejected", reviewer=REVIEWER, note="Xem lại")
    reopened = store.save("page", ref, "draft", reviewer=REVIEWER)

    reopened_store = ReviewStore(store.path, ReviewSources(store.sources.work))
    assert reopened_store.get("page", ref) == reopened
    assert reopened_store.history("page", ref) == [draft, approved, rejected, reopened]
    assert reopened_store.effective("page", ref) == edited
    assert edited.blocks[0].heading_level == 3
    assert path.read_bytes() == original_bytes


def test_atomic_history_and_current_decision(review_store):
    store = review_store
    ref = page_id(BOOK_ID, 1)
    draft = store.save("page", ref, "draft", reviewer=REVIEWER)
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute(
            "CREATE TRIGGER block_history BEFORE INSERT ON review_history"
            " BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
        store.approve("page", ref, reviewer=REVIEWER)
    assert store.get("page", ref) == draft
    assert store.history("page", ref) == [draft]


def test_legacy_approval_is_stale_after_sqlite_migration(review_store):
    store = review_store
    question = store.sources.questions[LESSON_ID][0]
    ref = question.question_id
    edited = question.model_copy(update={"stem_md": "Đề đã sửa trước migration."})
    store.approve(
        "question", ref, reviewer=REVIEWER, payload=edited, answer_checked=True
    )
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("ALTER TABLE review_item DROP COLUMN source_hash")
        db.execute("ALTER TABLE review_history DROP COLUMN source_hash")

    migrated = ReviewStore(store.path, store.sources)
    stale = migrated.items()["question", ref]
    assert stale.status == "stale"
    assert not stale.answer_checked
    assert migrated.effective("question", ref) == question
    with pytest.raises(ReviewError, match="Đã kiểm đáp án"):
        migrated.approve("question", ref, reviewer=REVIEWER)
    approved = migrated.approve("question", ref, reviewer=REVIEWER, answer_checked=True)
    assert approved.payload == question
    assert approved.source_hash == migrated.source_hash("question", ref)
    legacy, current = ReviewStore(store.path, store.sources).history("question", ref)
    assert legacy.status == "approved" and legacy.answer_checked
    assert legacy.source_hash is None
    assert legacy.payload == edited
    assert current == approved


@pytest.fixture
def backfill_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cli, "get_settings", lambda: SimpleNamespace(lms_data_dir=tmp_path)
    )

    def invoke(*options):
        return CliRunner().invoke(
            cli.app, ["review-backfill", "--book", BOOK_ID, *options]
        )

    return invoke


def test_backfill_restores_legacy_review_and_export(
    review_store, tmp_path, backfill_cli
):
    store = review_store
    for page in (1, 2):
        store.approve("page", page_id(BOOK_ID, page), reviewer=REVIEWER)
    store.approve("lesson_tree", LESSON_ID, reviewer=REVIEWER)
    store.approve("kc_set", LESSON_ID, reviewer=REVIEWER)
    question = store.sources.questions[LESSON_ID][0]
    ref = question.question_id
    edited = question.model_copy(update={"stem_md": "Đề bài đã được giáo viên sửa."})
    approved = store.approve(
        "question",
        ref,
        reviewer=REVIEWER,
        payload=edited,
        answer_checked=True,
        note="Đã đối chiếu",
    )
    markdown = store.sources.work / "lessons" / LESSON_ID / "lesson.md"
    markdown.parent.mkdir(parents=True)
    markdown.write_text(
        f"# Bài 1\n\n## Hệ phương trình {{#{SECTION}}}\n\nNội dung.", encoding="utf-8"
    )
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("UPDATE review_item SET source_hash = NULL")
        db.execute("UPDATE review_history SET source_hash = NULL")

    assert store.get("question", ref).status == "stale"
    assert store.effective("question", ref) == question
    assert LESSON_ID in run_export(tmp_path, BOOK_ID, lesson_id=LESSON_ID).skipped

    result = backfill_cli()
    assert result.exit_code == 0, result.output
    assert (
        "Đã gắn hash cho 5 dòng (page=2, lesson_tree=1, kc_set=1, question=1)"
        in result.output
    )
    assert store.get("question", ref) == approved
    assert store.effective("question", ref) == edited
    legacy, audit = store.history("question", ref)
    assert legacy == replace(approved, source_hash=None)
    assert audit == replace(
        approved,
        reviewer="system:backfill",
        updated_at=audit.updated_at,
        note="Gắn hash nguồn cho bản duyệt trước #56",
    )
    assert run_export(tmp_path, BOOK_ID, lesson_id=LESSON_ID).exported == [LESSON_ID]
    xml_path = tmp_path / "export" / BOOK_ID / "moodle" / f"{LESSON_ID}.xml"
    assert edited.stem_md in xml_path.read_text(encoding="utf-8")

    before = store.path.read_bytes()
    rerun = backfill_cli()
    assert rerun.exit_code == 0, rerun.output
    assert "Đã gắn hash cho 0 dòng" in rerun.output
    assert "Bỏ qua 5 dòng đã có hash" in rerun.output
    assert store.path.read_bytes() == before


def test_backfill_limits_changes_to_legacy_rows_with_sources(
    review_store, tmp_path, backfill_cli
):
    store = review_store
    recovered = store.save("page", page_id(BOOK_ID, 1), "rejected", reviewer=REVIEWER)
    missing = store.approve("page", page_id(BOOK_ID, 2), reviewer=REVIEWER)
    hashed = store.approve("page", page_id(BOOK_ID, 3), reviewer=REVIEWER)
    other_book = f"{BOOK_ID}-extra"
    other_work = tmp_path / "work" / other_book
    (other_work / "ocr").mkdir(parents=True)
    (other_work / "ocr" / "p0001.json").write_bytes(
        (store.sources.work / "ocr" / "p0001.json").read_bytes()
    )
    other_store = ReviewStore(store.path, ReviewSources(other_work))
    other = other_store.approve("page", page_id(other_book, 1), reviewer=REVIEWER)
    (store.sources.work / "ocr" / "p0002.json").unlink()
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute(
            "UPDATE review_item SET source_hash = NULL WHERE item_id != ?",
            (hashed.item_id,),
        )

    result = backfill_cli()
    assert result.exit_code == 0, result.output
    assert "Đã gắn hash cho 1 dòng" in result.output
    assert "Thiếu nguồn 1 dòng. Bỏ qua 1 dòng đã có hash" in result.output
    assert store.get("page", recovered.item_id) == recovered
    assert store.get("page", hashed.item_id) == hashed
    assert store.history("page", hashed.item_id) == [hashed]
    for untouched in (missing, other):
        assert store.get("page", untouched.item_id) == replace(
            untouched, status="stale", source_hash=None
        )
        assert store.history("page", untouched.item_id) == [untouched]


@pytest.mark.parametrize("dry_run", [False, True])
def test_backfill_against_unmigrated_db(review_store, backfill_cli, dry_run):
    store = review_store
    ref = page_id(BOOK_ID, 1)
    approved = store.approve("page", ref, reviewer=REVIEWER)
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("ALTER TABLE review_item DROP COLUMN source_hash")
        db.execute("ALTER TABLE review_history DROP COLUMN source_hash")
    before = store.path.read_bytes()

    result = backfill_cli(*(["--dry-run"] if dry_run else []))
    assert result.exit_code == 0, result.output
    if dry_run:
        assert "Chạy thử, sẽ gắn hash cho 1 dòng" in result.output
        assert store.path.read_bytes() == before
    else:
        assert "Đã gắn hash cho 1 dòng" in result.output
        assert store.get("page", ref) == approved
        assert len(store.history("page", ref)) == 2


def test_backfill_rolls_back_updates_and_history_on_write_failure(
    review_store, backfill_cli
):
    store = review_store
    for page in (1, 2):
        store.approve("page", page_id(BOOK_ID, page), reviewer=REVIEWER)
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("ALTER TABLE review_item DROP COLUMN source_hash")
        db.execute("ALTER TABLE review_history DROP COLUMN source_hash")
        db.execute(
            "CREATE TRIGGER block_second_history BEFORE INSERT ON review_history"
            " WHEN EXISTS (SELECT 1 FROM review_history WHERE reviewer = 'system:backfill')"
            " BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
        )
    before = store.path.read_bytes()

    result = backfill_cli()

    assert result.exit_code == 1
    assert "Không thể đọc hoặc ghi cơ sở dữ liệu duyệt" in result.stderr
    assert store.path.read_bytes() == before


def test_store_rejects_bad_status_identity_and_payload(review_store):
    store = review_store
    ref = page_id(BOOK_ID, 1)
    with pytest.raises(ReviewError, match="trạng thái"):
        store.save("page", ref, "made_up", reviewer=REVIEWER)
    with pytest.raises(ReviewError, match="trạng thái"):
        store.save("page", ref, "stale", reviewer=REVIEWER)
    with pytest.raises(ReviewError, match="Không tìm thấy"):
        store.approve("page", page_id(BOOK_ID, 10), reviewer=REVIEWER)
    with pytest.raises(ReviewError, match="không hợp lệ"):
        store.approve("page", ref, reviewer=REVIEWER, payload=store.sources.pages[2])
    with pytest.raises(ValidationError):
        store.approve(
            "lesson_tree", LESSON_ID, reviewer=REVIEWER, payload={"chapters": []}
        )
    with pytest.raises(ReviewError, match="tên người duyệt"):
        store.approve("page", ref, reviewer=" \t ")
    assert store.items() == {}


@pytest.mark.parametrize("index", [0, 1], ids=["ai-generated", "flagged-book-answer"])
def test_answer_requires_explicit_check_each_time(review_store, index):
    store = review_store
    question = store.sources.questions[LESSON_ID][index]
    ref = question.question_id
    with pytest.raises(ReviewError, match="Đã kiểm đáp án"):
        store.approve("question", ref, reviewer=REVIEWER)
    assert store.history("question", ref) == []
    approved = store.approve("question", ref, reviewer=REVIEWER, answer_checked=True)
    assert approved.answer_checked
    assert approved.reviewer == REVIEWER
    assert approved.updated_at
    assert store.get("question", ref) == approved
    assert store.history("question", ref) == [approved]

    altered = question.model_copy(update={"solution_md": "Lời giải đã sửa"})
    with pytest.raises(ReviewError, match="Đã kiểm đáp án"):
        store.save("question", ref, "approved", reviewer=REVIEWER, payload=altered)
    assert store.get("question", ref) == approved
    draft = store.save(
        "question",
        ref,
        "draft",
        reviewer=REVIEWER,
        payload=altered,
        answer_checked=True,
    )
    assert not draft.answer_checked
    assert store.effective("question", ref) == altered


def test_answer_provenance_cannot_be_changed_to_bypass_check(review_store):
    store = review_store
    question = store.sources.questions[LESSON_ID][0]
    altered = question.model_copy(
        update={"answer_source": "book_solution", "needs_verification": False}
    )
    with pytest.raises(ReviewError, match="dữ liệu nguồn"):
        store.approve(
            "question", question.question_id, reviewer=REVIEWER, payload=altered
        )
    preview = cast(QuestionItem, store.effective("question", question.question_id))
    preview.answer_source = "book_solution"
    preview.needs_verification = False
    with pytest.raises(ReviewError, match="Đã kiểm đáp án"):
        store.approve("question", question.question_id, reviewer=REVIEWER)


@pytest.mark.parametrize(
    ("question_type", "answer_kind", "answer_value"),
    [("mcq", "choice", "A"), ("numeric", "numeric", "5"), ("short", "text", "(3; 2)")],
)
def test_edit_missing_answer(review_store, question_type, answer_kind, answer_value):
    store = review_store
    original = store.sources.questions[LESSON_ID][0]
    fields = original.model_dump()
    fields.update(
        {
            "type": question_type,
            "answer_source": "none",
            "answer": {"kind": "none", "value": None, "tolerance": None},
        }
    )
    if question_type == "mcq":
        fields["choices"] = [
            {"key": "A", "text_md": "Một"},
            {"key": "B", "text_md": "Hai"},
        ]
    original = QuestionItem.model_validate(fields)
    store.sources.generated["question", original.question_id] = original
    edited = edit_question(
        original,
        stem="Đề bài đã sửa",
        value=answer_value,
        tolerance=None,
        solution="Lời giải đã sửa",
        codes=["KC mới"],
        difficulty="medium",
    )
    assert edited.answer.kind == answer_kind
    assert edited.answer.value == answer_value
    assert edited.stem_md == "Đề bài đã sửa"
    assert edited.solution_md == "Lời giải đã sửa"
    assert edited.kc_codes == ["KC mới"]
    assert edited.difficulty == "medium"
    assert edited.answer_source == "teacher_review"
    assert filter_questions([original, edited], "teacher_review", True) == {
        original.question_id: edited
    }
    assert filter_questions([edited], "teacher_review", False) == {}
    with pytest.raises(ReviewError, match="Đã kiểm đáp án"):
        store.approve(
            "question", original.question_id, reviewer=REVIEWER, payload=edited
        )
    row = store.approve(
        "question",
        original.question_id,
        reviewer=REVIEWER,
        payload=edited,
        answer_checked=True,
    )
    assert row.payload == edited


def test_review_can_reclassify_legacy_question_and_filter_effective_grading(
    review_store,
):
    source = review_store.sources.questions[LESSON_ID][0]
    edits = {
        "stem": "Giải thích kết quả.",
        "value": "5",
        "tolerance": None,
        "solution": "Lời giải tổng hợp.",
        "codes": source.kc_codes,
        "difficulty": source.difficulty,
    }
    assert source.grading == "auto"
    manual = edit_question(source, **edits, grading="manual", question_type="essay")
    assert manual.type == "essay" and manual.grading == "manual"
    row = review_store.save(
        "question", source.question_id, "draft", reviewer=REVIEWER, payload=manual
    )
    assert filter_questions([row.payload], None, None, grading="manual") == {
        source.question_id: manual
    }
    assert filter_questions([row.payload], None, None, grading="auto") == {}
    restored = edit_question(manual, **edits, grading="auto", question_type="numeric")
    assert restored.type == "numeric" and restored.answer.kind == "numeric"
    legacy = manual.model_dump(exclude={"grading"})
    assert QuestionItem.model_validate(legacy).grading == "manual"
    with pytest.raises(ReviewError, match="Chấm tay"):
        edit_question(source, **edits, grading="manual", question_type="short")
    with pytest.raises(ReviewError, match="có thể so khớp"):
        edit_question(manual, **(edits | {"value": "1 hoặc 2"}), question_type="short")
    created = edit_question(
        manual, **(edits | {"value": "b"}), question_type="mcq", choices_text="4\n5"
    )
    assert [choice.key for choice in created.choices] == ["A", "B"]
    assert created.answer.value == "B"


def test_readiness_requires_all_conditions_and_consumes_current_status(review_store):
    store = review_store
    sources = store.sources

    def result():
        return evaluate_readiness(sources, store.items())[LESSON_ID]

    assert not result().ready
    assert result().reasons == [
        "Trang chưa duyệt: 1, 2.",
        "Cấu trúc bài chưa được duyệt.",
        "Bộ KC chưa được duyệt.",
        "Chưa có câu hỏi được duyệt.",
    ]
    store.approve("page", page_id(BOOK_ID, 1), reviewer=REVIEWER)
    store.approve("lesson_tree", LESSON_ID, reviewer=REVIEWER)
    store.approve("kc_set", LESSON_ID, reviewer=REVIEWER)
    question_ref = sources.questions[LESSON_ID][-1].question_id
    store.approve("question", question_ref, reviewer=REVIEWER)
    assert result().reasons == ["Trang chưa duyệt: 2."]
    store.approve("page", page_id(BOOK_ID, 2), reviewer=REVIEWER)
    assert result().ready
    assert (result().approved_pages, result().total_pages) == (2, 2)
    assert (result().approved_questions, result().total_questions) == (1, 3)

    ai_ref = sources.questions[LESSON_ID][0].question_id
    store.approve("question", ai_ref, reviewer=REVIEWER, answer_checked=True)
    assert result().ready
    # Model an unchecked approval present in an imported or manually edited database.
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute(
            "UPDATE review_item SET answer_checked = 0 WHERE item_id = ?", (ai_ref,)
        )
    assert result().ready
    store.save("question", ai_ref, "rejected", reviewer=REVIEWER)
    assert result().ready
    store.save("question", question_ref, "rejected", reviewer=REVIEWER)
    assert result().reasons == ["Chưa có câu hỏi được duyệt."]


@pytest.mark.parametrize(
    ("ref", "number", "kc_required"),
    [
        (PRACTICE_ID, 3, False),
        (CHAPTER_REVIEW_ID, 4, False),
        (EXPERIENTIAL_ID, 5, True),
    ],
)
def test_kc_exemptions(review_store, ref, number, kc_required):
    store = review_store
    question = store.sources.questions[ref][0]
    store.approve("page", page_id(BOOK_ID, number), reviewer=REVIEWER)
    store.approve("lesson_tree", ref, reviewer=REVIEWER)
    store.approve("question", question.question_id, reviewer=REVIEWER)
    result = evaluate_readiness(store.sources, store.items())[ref]
    assert result.ready is not kc_required
    if kc_required:
        assert result.reasons == ["Bộ KC chưa được duyệt."]
        with pytest.raises(ReviewError, match="nhập nội dung"):
            store.approve("kc_set", ref, reviewer=REVIEWER)
        kc = store.sources.kcs[LESSON_ID].model_copy(update={"lesson_id": ref})
        store.approve("kc_set", ref, reviewer=REVIEWER, payload=kc)
        assert evaluate_readiness(store.sources, store.items())[ref].ready


def test_structure_snapshots_merge_by_lesson_and_use_edited_boundaries(review_store):
    store = review_store
    tree = store.sources.tree
    first, practice, *_ = lessons(tree)
    split = edit_structure(
        store.sources,
        tree,
        first,
        title="Đổi tiêu đề bài",
        section_titles=["Đổi tên mục"],
        page_start=2,
        page_end=3,
        section_edit=SectionEdit("split", 0, "p0002-b01", "Mục mới"),
    )
    saved = store.approve("lesson_tree", LESSON_ID, reviewer=REVIEWER, payload=split)
    assert BookTree.model_validate_json(saved.payload_json) == split
    assert lessons(split)[0].sections[1].block_ids == [
        f"p{page:04}-b{block:02}" for page in (2, 3) for block in range(1, 4)
    ]
    edited_practice = edit_structure(
        store.sources,
        tree,
        practice,
        title="Luyện tập đã sửa",
        section_titles=["Thực hành"],
        page_start=3,
        page_end=3,
    )
    store.approve(
        "lesson_tree", PRACTICE_ID, reviewer=REVIEWER, payload=edited_practice
    )
    revised, revised_practice, *_ = lessons(effective_tree(tree, store.items()))
    assert revised.title == "Đổi tiêu đề bài"
    assert revised_practice.title == "Luyện tập đã sửa"
    assert (
        evaluate_readiness(store.sources, store.items())[LESSON_ID].reasons[0]
        == "Trang chưa duyệt: 2, 3."
    )
    merged = edit_structure(
        store.sources,
        split,
        revised,
        title=revised.title,
        section_titles=["Một", "Hai"],
        page_start=2,
        page_end=3,
        section_edit=SectionEdit("merge", 0),
    )
    [merged_section] = lessons(merged)[0].sections
    assert merged_section.anchor == SECTION
    assert merged_section.block_ids == revised.sections[1].block_ids


def test_structure_and_kc_edit_validation(review_store):
    store = review_store
    tree = store.sources.tree
    lesson = lessons(tree)[0]
    with pytest.raises(ReviewError, match="Trang đầu"):
        edit_structure(
            store.sources,
            tree,
            lesson,
            title=lesson.title,
            section_titles=["Mục"],
            page_start=3,
            page_end=2,
        )
    with pytest.raises(ReviewError, match="vị trí tách"):
        edit_structure(
            store.sources,
            tree,
            lesson,
            title=lesson.title,
            section_titles=["Mục"],
            page_start=1,
            page_end=2,
            section_edit=SectionEdit("split", 0, "p0001-b01", "Mục"),
        )
    proposal = store.sources.kcs[LESSON_ID]
    extra = proposal.kcs[0].model_copy(
        update={
            "code": "G9.C1.L1.K2",
            "name": "Thử nghiệm",
            "prerequisites": [KC_CODE],
        }
    )
    added = edit_kcs(proposal, None, extra)
    with pytest.raises(ReviewError, match="không hợp lệ"):
        store.approve(
            "kc_set", LESSON_ID, reviewer=REVIEWER, payload=edit_kcs(added, None, extra)
        )
    edited = edit_kcs(
        added, extra.code, extra.model_copy(update={"description": "Đã sửa"})
    )
    removed = edit_kcs(edited, KC_CODE, None)
    row = store.approve("kc_set", LESSON_ID, reviewer=REVIEWER, payload=removed)
    [remaining] = cast(KcProposal, row.payload).kcs
    assert remaining.code == extra.code
    assert remaining.description == "Đã sửa"
    assert remaining.prerequisites == []
    assert removed.goal_coverage[0].kc_codes == []


def test_cli_review_prompts_for_optional_group(monkeypatch):
    monkeypatch.setattr(cli, "find_spec", lambda _: None)
    result = CliRunner().invoke(cli.app, ["review"])
    assert result.exit_code != 0
    assert "uv sync --group review" in result.stderr


@pytest.mark.parametrize("code", [0, 9])
def test_cli_review_launches_local_streamlit(monkeypatch, code):
    monkeypatch.setattr(cli, "find_spec", lambda _: object())

    def run(arguments, *, check):
        assert arguments[:4] == [sys.executable, "-m", "streamlit", "run"]
        assert Path(arguments[4]).is_file()
        assert arguments[5:9] == [
            "--server.address",
            "127.0.0.1",
            "--server.headless",
            "true",
        ]
        assert not check
        return subprocess.CompletedProcess(arguments, code)

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert CliRunner().invoke(cli.app, ["review"]).exit_code == code
