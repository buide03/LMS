import json
import os
import sqlite3
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from lms.agent.rag.chunking import chunk_lesson_pack
from lms.agent.rag.ingest import _resolve_solutions_for_dir, load_lesson_pack
from lms.content.export.assets import ExportError, LessonAssets
from lms.content.export.lesson_pack import run_export
from lms.content.export.moodle_xml import moodle_xml, to_mathjax
from lms.content.grading import short_answer_variants
from lms.content.review.editing import SectionEdit, edit_question, edit_structure
from lms.content.review.loader import ReviewSources, page_id
from lms.content.review.readiness import evaluate_readiness
from lms.content.review.store import ReviewStore
from lms.content.schemas import Answer
from tests.fixtures.review_demo import (
    BOOK_ID,
    KC_CODE,
    LESSON_ID,
    PRACTICE_ID,
    SECTION,
    create_review_demo,
)

FIGURE = b"synthetic image bytes"
EXERCISE_SOLUTION = "Lời giải riêng: $1{,}5x$."


def export_dir(data_dir: Path) -> Path:
    return data_dir / "export" / BOOK_ID


def pack_file(data_dir: Path, lesson: str = LESSON_ID) -> Path:
    return export_dir(data_dir) / "lesson_packs" / f"{lesson}.json"


@pytest.fixture
def store(tmp_path: Path) -> ReviewStore:
    work = create_review_demo(tmp_path)
    lesson_dir = work / "lessons" / LESSON_ID
    (lesson_dir / "assets").mkdir(parents=True)
    (lesson_dir / "assets" / "p0001-b02.png").write_bytes(FIGURE)
    (lesson_dir / "lesson.md").write_text(
        f"# Bài 1\n\nMở đầu.\n\n## Hệ phương trình {{#{SECTION}}}\n\n"
        "Nội dung theo Markdown.\n\n![Đồ thị](assets/p0001-b02.png)\n",
        encoding="utf-8",
    )
    practice_dir = work / "lessons" / PRACTICE_ID
    practice_dir.mkdir()
    (practice_dir / "lesson.md").write_text(
        "# Luyện tập\n\n## Bài tập {#c1-p1-s1}\n\nThay nghiệm vào hệ.\n",
        encoding="utf-8",
    )
    (work / "figures").mkdir()
    (work / "figures" / "p0001-b02.png").write_bytes(FIGURE)

    path = work / "questions" / f"{LESSON_ID}.json"
    mcq, numeric, short = json.loads(path.read_bytes())
    mcq["source"]["kind"] = "example"
    mcq["source"]["label"] = "Ví dụ 2"
    mcq.update(
        type="mcq",
        choices=[{"key": "A", "text_md": "$1{,}5x$"}, {"key": "B", "text_md": "$2x$"}],
        answer={"kind": "choice", "value": "A", "tolerance": None},
        stem_md=r"$\begin{cases}x-3y=2\-2x+5y=1\end{cases}$",
        solution_md="Lời giải ví dụ: $x=3$.",
        figure_assets=["figures/p0001-b02.png"],
    )
    numeric.update(
        type="numeric",
        answer={"kind": "numeric", "value": "0,5", "tolerance": None},
        stem_md="Tính giá trị:\n$$\n0{,}2+0{,}3\n$$",
        solution_md=EXERCISE_SOLUTION,
    )
    short.update(
        stem_md=r"Giải $1{,}5x=3$. Ký hiệu \$ giữ nguyên.",
        answer={
            "kind": "expression",
            "value": r"  $\dfrac{6}{3}$  ",
            "tolerance": None,
        },
        solution_md=r"$x=\dfrac{6}{3}$.",
    )
    essay = {
        **short,
        "question_id": f"{LESSON_ID}.Q004",
        "type": "essay",
        "stem_md": "Trình bày lời giải.",
        "solution_md": "Mẫu trình bày.",
    }
    draft = {**short, "question_id": f"{LESSON_ID}.Q005", "solution_md": "Bản nháp."}
    path.write_text(json.dumps([mcq, numeric, short, essay, draft]), encoding="utf-8")
    path.with_suffix(".check.json").write_text(
        json.dumps(
            [{"question_id": mcq["question_id"], "agree": True, "second_answer": "A"}]
        ),
        encoding="utf-8",
    )
    sources = ReviewSources(work)
    return ReviewStore(tmp_path / "review" / "review.sqlite", sources)


def approve(store: ReviewStore, lesson_id: str = LESSON_ID) -> None:
    pages = (1, 2) if lesson_id == LESSON_ID else (3,)
    for page in pages:
        store.approve("page", page_id(BOOK_ID, page), reviewer="Duyệt trang")
    store.approve("lesson_tree", lesson_id, reviewer="Duyệt bài")
    if lesson_id == LESSON_ID:
        store.approve("kc_set", lesson_id, reviewer="Duyệt KC")
    for question in store.sources.questions[lesson_id][:4]:
        store.approve(
            "question",
            question.question_id,
            reviewer="Duyệt câu hỏi",
            answer_checked=question.needs_verification,
        )


def test_cli_exports_only_ready_lessons(tmp_path: Path, store: ReviewStore) -> None:
    approve(store)
    executable = Path(sys.executable).with_name(
        "lms-content.exe" if os.name == "nt" else "lms-content"
    )
    result = subprocess.run(
        [str(executable), "export", "--book", BOOK_ID],
        cwd=tmp_path,
        env={**os.environ, "LMS_DATA_DIR": str(tmp_path)},
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "đã xuất 1 bài, bỏ qua 3 bài" in result.stdout
    assert f"Bỏ qua {PRACTICE_ID} – Trang chưa duyệt: 3." in result.stdout
    assert "Chưa có câu hỏi được duyệt." in result.stdout
    assert pack_file(tmp_path).is_file()
    assert not pack_file(tmp_path, PRACTICE_ID).exists()
    assert not (export_dir(tmp_path) / "moodle" / f"{PRACTICE_ID}.xml").exists()


def test_changed_question_requires_review_before_export(
    tmp_path: Path, store: ReviewStore
) -> None:
    approve(store)
    run_export(tmp_path, BOOK_ID)
    xml = export_dir(tmp_path) / "moodle" / f"{LESSON_ID}.xml"
    path = store.sources.work / "questions" / f"{LESSON_ID}.json"
    items = json.loads(path.read_bytes())
    ref = items[1]["question_id"]
    old = store.get("question", ref)
    assert old.status == "approved" and old.answer_checked
    assert f"<idnumber>{ref}</idnumber>" in xml.read_text(encoding="utf-8")

    items[1].update(stem_md="Tính 2 + 2.", solution_md="Kết quả là 4.")
    items[1]["answer"]["value"] = "4"
    items[-1]["question_id"] += "a"
    path.write_text(json.dumps(items), encoding="utf-8")
    reopened = ReviewStore(store.path, ReviewSources(store.sources.work))
    with reopened.locked_snapshot() as snapshot:
        stale = snapshot["question", ref]
        assert stale.status == "stale" and not stale.answer_checked
        assert (
            reopened.effective("question", ref, snapshot=snapshot).stem_md
            == "Tính 2 + 2."
        )
        readiness = evaluate_readiness(reopened.sources, snapshot)[LESSON_ID]
        assert readiness.ready and readiness.approved_questions == 3
    assert reopened.history("question", ref) == [old]

    run_export(tmp_path, BOOK_ID)
    assert ref not in load_lesson_pack(pack_file(tmp_path)).practice_question_ids
    assert f"<idnumber>{ref}</idnumber>" not in xml.read_text(encoding="utf-8")
    assert ref not in {
        item.question_id
        for item in _resolve_solutions_for_dir(export_dir(tmp_path), None)
    }

    reopened.approve("question", ref, reviewer="Duyệt lại", answer_checked=True)
    run_export(tmp_path, BOOK_ID)
    question = ET.parse(xml).find(f".//question[idnumber='{ref}']")
    assert "Tính 2 + 2." in question.findtext("questiontext/text")
    assert question.findtext("answer/text") == "4"


def test_pack_keeps_exercise_solutions_for_rag_only(
    tmp_path: Path, store: ReviewStore
) -> None:
    approve(store)
    run_export(tmp_path, BOOK_ID)
    pack = load_lesson_pack(pack_file(tmp_path))
    assert pack.schema_version == "1.0"
    assert pack.grade == 9 and pack.chapter.no == 1
    assert pack.sections[0].content_md == (
        "Mở đầu.\n\nNội dung theo Markdown.\n\n![Đồ thị](assets/p0001-b02.png)"
    )
    assert pack.sections[0].kc_codes == [KC_CODE]
    assert pack.sections[0].assets == ["assets/p0001-b02.png"]
    assert (export_dir(tmp_path) / "assets" / "p0001-b02.png").read_bytes() == FIGURE
    assert [item.question_id for item in pack.worked_examples] == [f"{LESSON_ID}.Q001"]
    assert pack.worked_examples[0].anchor == SECTION
    assert pack.worked_examples[0].label == "Ví dụ 2"
    assert pack.worked_examples[0].solution_md == "Lời giải ví dụ: $x=3$."
    assert pack.practice_question_ids == [
        f"{LESSON_ID}.Q{number:03}" for number in (2, 3, 4)
    ]
    assert EXERCISE_SOLUTION not in pack_file(tmp_path).read_text(encoding="utf-8")

    solutions = _resolve_solutions_for_dir(export_dir(tmp_path), None)
    assert [item.question_id for item in solutions] == pack.practice_question_ids
    assert solutions[0].solution_md == EXERCISE_SOLUTION
    assert solutions[0].anchor == SECTION
    assert solutions[0].difficulty == store.sources.questions[LESSON_ID][1].difficulty
    assert all(
        item.lesson_id == LESSON_ID and item.quiz_cmids == [] for item in solutions
    )
    chunks = chunk_lesson_pack(pack, course_id=1, solutions=solutions)
    assert [chunk.content_md for chunk in chunks if chunk.answer_bearing] == [
        item.solution_md for item in solutions
    ]


@pytest.mark.parametrize(
    ("book_id", "block_ids", "codes", "anchor"),
    [
        (BOOK_ID, ["p0001-b01"], [], SECTION),
        (BOOK_ID, ["p0099-b01"], [KC_CODE], SECTION),
        (BOOK_ID, ["p0099-b01"], [], None),
        ("ontap-bt", ["p0001-b01"], [], None),
    ],
)
def test_export_solution_anchor_prefers_same_book_blocks_then_kcs(
    tmp_path: Path, store: ReviewStore, book_id, block_ids, codes, anchor
) -> None:
    path = store.sources.work / "questions" / f"{LESSON_ID}.json"
    items = json.loads(path.read_bytes())
    question = items[1]
    question["source"].update(book_id=book_id, block_ids=block_ids)
    question.update(kc_codes=codes, difficulty="hard")
    path.write_text(json.dumps(items), encoding="utf-8")
    reopened = ReviewStore(store.path, ReviewSources(store.sources.work))
    approve(reopened)

    run_export(tmp_path, BOOK_ID)
    solution = next(
        item
        for item in _resolve_solutions_for_dir(export_dir(tmp_path), None)
        if item.question_id == question["question_id"]
    )
    assert solution.anchor == anchor
    assert solution.difficulty == "hard"


def test_export_preserves_subitem_ids(tmp_path: Path, store: ReviewStore) -> None:
    work = store.sources.work
    path = work / "questions" / f"{PRACTICE_ID}.json"
    (question,) = json.loads(path.read_bytes())
    question_ids = [f"{PRACTICE_ID}.Q001a", f"{PRACTICE_ID}.Q001b"]
    path.write_text(
        json.dumps(
            [
                {**question, "question_id": qid, "group_id": f"{PRACTICE_ID}.G001"}
                for qid in question_ids
            ]
        ),
        encoding="utf-8",
    )
    approve(ReviewStore(store.path, ReviewSources(work)), PRACTICE_ID)

    result = run_export(tmp_path, BOOK_ID, lesson_id=PRACTICE_ID)

    assert result.exported == [PRACTICE_ID]
    output = export_dir(tmp_path)
    pack = load_lesson_pack(pack_file(tmp_path, PRACTICE_ID))
    assert pack.practice_question_ids == question_ids
    solutions = _resolve_solutions_for_dir(output, None)
    assert [item.question_id for item in solutions] == question_ids
    xml = ET.parse(output / "moodle" / f"{PRACTICE_ID}.xml")
    questions = [
        node for node in xml.findall("question") if node.get("type") != "category"
    ]
    assert [node.findtext("idnumber") for node in questions] == question_ids
    for node, qid in zip(questions, question_ids, strict=True):
        assert f"lms_qid:{qid}" in [tag.text for tag in node.findall("tags/tag/text")]
    assert run_export(tmp_path, BOOK_ID, lesson_id=PRACTICE_ID) == result
    assert [
        item.question_id for item in _resolve_solutions_for_dir(output, None)
    ] == question_ids


def test_pack_applies_approved_page_structure_and_kc_edits(
    tmp_path: Path, store: ReviewStore
) -> None:
    approve(store)
    sources = store.sources
    page = sources.pages[1].model_copy(deep=True)
    page.blocks[1].text_md = "Nội dung đã sửa trong OCR."
    store.approve("page", page_id(BOOK_ID, 1), reviewer="Sửa OCR", payload=page)
    tree = sources.tree
    assert tree is not None
    edited = edit_structure(
        sources,
        tree,
        tree.chapters[0].lessons[0],
        title="Hệ phương trình đã sửa",
        section_titles=["Phương pháp cộng"],
        page_start=1,
        page_end=2,
        section_edit=SectionEdit(
            "split", 0, split_before="p0001-b02", new_title="Thực hành"
        ),
    )
    store.approve("lesson_tree", LESSON_ID, reviewer="Sửa bài", payload=edited)
    kc_set = sources.kcs[LESSON_ID].model_copy(deep=True)
    split = f"{SECTION}-split-1"
    kc_set.kcs[0].section_anchors = [split]
    question = sources.questions[LESSON_ID][0]
    store.approve(
        "question",
        question.question_id,
        reviewer="Giáo viên duyệt ví dụ",
        payload=question.model_copy(
            update={
                "answer_source": "teacher_review",
                "solution_md": "Ví dụ đã duyệt lại.",
            }
        ),
        answer_checked=True,
    )
    final = store.approve(
        "kc_set", LESSON_ID, reviewer="Giáo viên duyệt cuối", payload=kc_set
    )
    store.approve(
        "page", page_id(BOOK_ID, 1), reviewer="Duyệt trang cuối", payload=page
    )

    run_export(tmp_path, BOOK_ID, lesson_id=LESSON_ID)
    pack = load_lesson_pack(pack_file(tmp_path))
    assert pack.title == "Hệ phương trình đã sửa"
    assert [(part.anchor, part.title, part.kc_codes) for part in pack.sections] == [
        (SECTION, "Phương pháp cộng", []),
        (split, "Thực hành", [KC_CODE]),
    ]
    assert pack.sections[1].content_md.startswith("Nội dung đã sửa trong OCR.")
    assert pack.worked_examples[0].solution_md == "Ví dụ đã duyệt lại."
    assert pack.approved_by == final.reviewer
    assert pack.approved_at.isoformat() == final.updated_at


def test_unchecked_ai_answer_exports_as_essay(
    tmp_path: Path, store: ReviewStore
) -> None:
    approve(store)
    (store.sources.work / "questions" / f"{LESSON_ID}.check.json").unlink()
    with sqlite3.connect(store.path) as db:
        db.execute(
            "UPDATE review_item SET answer_checked = 0 WHERE item_type = ? AND item_id = ?",
            ("question", f"{LESSON_ID}.Q001"),
        )
    result = run_export(tmp_path, BOOK_ID, lesson_id=LESSON_ID)
    assert result.exported == [LESSON_ID]
    node = ET.parse(export_dir(tmp_path) / "moodle" / f"{LESSON_ID}.xml").findall(
        "question"
    )[1]
    assert node.get("type") == "essay"
    assert node.find("answer") is None
    assert not node.findtext("generalfeedback/text")
    assert not node.findtext("graderinfo/text")
    assert "lms_solution_approved" not in [
        tag.text for tag in node.findall("tags/tag/text")
    ]
    assert "A. " in node.findtext("questiontext/text")
    assert not load_lesson_pack(pack_file(tmp_path)).worked_examples[0].solution_md


@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("question_type", ["mcq", "essay"])
def test_teacher_can_publish_an_ai_solution_after_review(
    tmp_path, store, edited, question_type
):
    approve(store)
    (store.sources.work / "questions" / f"{LESSON_ID}.check.json").unlink()
    question = store.sources.questions[LESSON_ID][0]
    reviewed = edit_question(
        question,
        stem=question.stem_md,
        value=question.answer.value,
        tolerance=question.answer.tolerance,
        solution="Lời giải đã sửa." if edited else question.solution_md,
        codes=question.kc_codes,
        difficulty=question.difficulty,
        question_type=question_type,
        confirm_solution=not edited,
    )
    assert reviewed.answer_source == "teacher_review"
    store.approve(
        "question",
        question.question_id,
        reviewer="Giáo viên",
        answer_checked=True,
        payload=reviewed,
    )
    run_export(tmp_path, BOOK_ID)
    assert (
        load_lesson_pack(pack_file(tmp_path)).worked_examples[0].solution_md
        == reviewed.solution_md
    )
    if question_type == "essay":
        node = ET.parse(export_dir(tmp_path) / "moodle" / f"{LESSON_ID}.xml").findall(
            "question"
        )[1]
        assert reviewed.grading == "manual"
        assert node.get("type") == "essay"
        assert node.findtext("graderinfo/text") == to_mathjax(reviewed.solution_md)
        assert node.find("generalfeedback") is None


def test_export_hash_is_stable_and_unchanged_files_are_not_rewritten(
    tmp_path: Path, store: ReviewStore
) -> None:
    approve(store)
    run_export(tmp_path, BOOK_ID)
    path = pack_file(tmp_path)
    raw = json.loads(path.read_bytes())
    digest = raw.pop("content_hash")
    canonical = json.dumps(
        raw, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    assert digest == f"sha256:{sha256(canonical.encode()).hexdigest()}"
    outputs = [file for file in export_dir(tmp_path).rglob("*") if file.is_file()]
    for file in outputs:
        os.utime(file, (1_700_000_000, 1_700_000_000))
    mtimes = {file: file.stat().st_mtime_ns for file in outputs}

    run_export(tmp_path, BOOK_ID)
    assert {file: file.stat().st_mtime_ns for file in outputs} == mtimes
    assert load_lesson_pack(path).content_hash == digest


def test_targeted_export_preserves_other_lessons_and_drops_stale_outputs(
    tmp_path: Path, store: ReviewStore
) -> None:
    approve(store)
    first = run_export(tmp_path, BOOK_ID, lesson_id=LESSON_ID)
    assert first.exported == [LESSON_ID] and not first.skipped
    approve(store, PRACTICE_ID)
    second = run_export(tmp_path, BOOK_ID, lesson_id=PRACTICE_ID)
    assert second.exported == [PRACTICE_ID] and not second.skipped
    assert load_lesson_pack(pack_file(tmp_path, PRACTICE_ID)).kcs == []
    assert {
        item.lesson_id
        for item in _resolve_solutions_for_dir(export_dir(tmp_path), None)
    } == {LESSON_ID, PRACTICE_ID}

    store.save("page", page_id(BOOK_ID, 1), "rejected", reviewer="Xem lại trang")
    third = run_export(tmp_path, BOOK_ID, lesson_id=LESSON_ID)
    assert third.skipped == {LESSON_ID: ["Trang chưa duyệt: 1."]}
    assert not pack_file(tmp_path).exists()
    assert not (export_dir(tmp_path) / "moodle" / f"{LESSON_ID}.xml").exists()
    assert pack_file(tmp_path, PRACTICE_ID).is_file()
    assert [
        item.lesson_id
        for item in _resolve_solutions_for_dir(export_dir(tmp_path), None)
    ] == [PRACTICE_ID]


def test_export_missing_asset_reports_error_before_writing(
    tmp_path: Path, store: ReviewStore
) -> None:
    approve(store)
    (store.sources.work / "figures" / "p0001-b02.png").unlink()
    with pytest.raises(ExportError, match="Không tìm thấy hình figures/p0001-b02.png"):
        run_export(tmp_path, BOOK_ID)
    assert not export_dir(tmp_path).exists()


@pytest.mark.parametrize(
    ("book_id", "lesson_id", "error"),
    [
        ("../demo", None, "Mã sách không hợp lệ"),
        ("missing", None, "Chưa có cấu trúc"),
        (BOOK_ID, "missing", "Không tìm thấy bài"),
    ],
)
def test_export_rejects_unknown_selection(
    tmp_path: Path, store: ReviewStore, book_id: str, lesson_id: str | None, error: str
) -> None:
    with pytest.raises(ExportError, match=error):
        run_export(tmp_path, book_id, lesson_id=lesson_id)


def test_moodle_xml_matches_four_question_types(
    tmp_path: Path, store: ReviewStore
) -> None:
    approve(store)
    run_export(tmp_path, BOOK_ID)
    template = r"""
<quiz>
  <question type="category"><category><text>$course$/{book}/{lesson}</text></category></question>
  <question type="multichoice">
    <name><text>{lesson}.Q001</text></name>
    <questiontext format="html">
      <text>\(\begin{{cases}}x-3y=2\-2x+5y=1\end{{cases}}\)&lt;br /&gt;
&lt;img src="@@PLUGINFILE@@/p0001-b02.png" alt="Hình minh họa" /&gt;</text>
      <file name="p0001-b02.png" path="/" encoding="base64">c3ludGhldGljIGltYWdlIGJ5dGVz</file>
    </questiontext>
    <generalfeedback format="html"><text>Lời giải ví dụ: \(x=3\).</text></generalfeedback>
    <idnumber>{lesson}.Q001</idnumber>
    <single>true</single><shuffleanswers>false</shuffleanswers><answernumbering>ABCD</answernumbering>
    <answer format="html" fraction="100"><text>\(1{{,}}5x\)</text></answer>
    <answer format="html" fraction="0"><text>\(2x\)</text></answer>
    <tags><tag><text>kc:{kc}</text></tag><tag><text>lms_qid:{lesson}.Q001</text></tag>
      <tag><text>lms_difficulty:easy</text></tag><tag><text>lms_solution_approved</text></tag></tags>
  </question>
  <question type="numerical">
    <name><text>{lesson}.Q002</text></name>
    <questiontext format="html"><text>Tính giá trị:&lt;br /&gt;
\[
0{{,}}2+0{{,}}3
\]</text></questiontext>
    <generalfeedback format="html"><text>Lời giải riêng: \(1{{,}}5x\).</text></generalfeedback>
    <idnumber>{lesson}.Q002</idnumber>
    <answer format="moodle_auto_format" fraction="100"><text>0.5</text><tolerance>0</tolerance></answer>
    <tags><tag><text>kc:{kc}</text></tag><tag><text>lms_qid:{lesson}.Q002</text></tag>
      <tag><text>lms_difficulty:easy</text></tag><tag><text>lms_solution_approved</text></tag></tags>
  </question>
  <question type="shortanswer">
    <name><text>{lesson}.Q003</text></name>
    <questiontext format="html"><text>Giải \(1{{,}}5x=3\). Ký hiệu \$ giữ nguyên.</text></questiontext>
    <generalfeedback format="html"><text>\(x=\dfrac{{6}}{{3}}\).</text></generalfeedback>
    <idnumber>{lesson}.Q003</idnumber>
    <usecase>0</usecase>
    <answer format="plain_text" fraction="100"><text>\dfrac{{6}}{{3}}</text></answer>
    <answer format="plain_text" fraction="100"><text>\frac{{6}}{{3}}</text></answer>
    <tags><tag><text>kc:{kc}</text></tag><tag><text>lms_qid:{lesson}.Q003</text></tag>
      <tag><text>lms_difficulty:easy</text></tag><tag><text>lms_solution_approved</text></tag></tags>
  </question>
  <question type="essay">
    <name><text>{lesson}.Q004</text></name>
    <questiontext format="html"><text>Trình bày lời giải.</text></questiontext>
    <idnumber>{lesson}.Q004</idnumber>
    <responseformat>editor</responseformat><attachments>1</attachments>
    <graderinfo format="html"><text>Mẫu trình bày.</text></graderinfo>
    <tags><tag><text>kc:{kc}</text></tag><tag><text>lms_qid:{lesson}.Q004</text></tag>
      <tag><text>lms_difficulty:easy</text></tag><tag><text>lms_solution_approved</text></tag></tags>
  </question>
</quiz>
"""
    fixture = tmp_path / "moodle-fixture.xml"
    fixture.write_text(
        template.format(book=BOOK_ID, lesson=LESSON_ID, kc=KC_CODE), encoding="utf-8"
    )
    actual = export_dir(tmp_path) / "moodle" / f"{LESSON_ID}.xml"
    assert ET.parse(actual).getroot().tag == "quiz"
    assert ET.canonicalize(from_file=actual, strip_text=True) == ET.canonicalize(
        from_file=fixture, strip_text=True
    )


def test_shortanswer_exports_exact_alternatives_in_difficulty_order(store):
    _, _, short, essay, _ = store.sources.questions[LESSON_ID]
    divisors = short.model_copy(
        update={
            "stem_md": "Liệt kê các ước của 36.",
            "answer": Answer(
                kind="text", value="1; 2; 3; 4; 6; 9; 12; 18; 36", tolerance=None
            ),
            "difficulty": "easy",
        }
    )
    pair = short.model_copy(
        update={
            "question_id": f"{LESSON_ID}.Q006",
            "stem_md": "Viết cặp nghiệm.",
            "answer": Answer(kind="expression", value="$(1,5; 2)$", tolerance=None),
            "difficulty": "medium",
        }
    )
    essay = essay.model_copy(update={"difficulty": "hard"})
    root = ET.fromstring(
        moodle_xml(
            BOOK_ID,
            LESSON_ID,
            [essay, pair, divisors],
            LessonAssets(
                store.sources.work, store.sources.work / "lessons" / LESSON_ID
            ),
        )
    )
    first, second, last = root.findall("./question")[1:]
    assert [question.findtext("idnumber") for question in (first, second, last)] == [
        question.question_id for question in (divisors, pair, essay)
    ]
    assert "thứ tự tăng dần" in first.findtext("questiontext/text")
    values = {
        answer.findtext("text") for answer in first.findall("answer[@fraction='100']")
    }
    assert values == {
        separator.join(["1", "2", "3", "4", "6", "9", "12", "18", "36"])
        for separator in (";", "; ", ",", ", ")
    }
    assert {answer.findtext("text") for answer in second.findall("answer")} == {
        "(1,5; 2)",
        "(1,5;2)",
        "(1,5, 2)",
    }
    assert last.findtext("graderinfo/text") == "Mẫu trình bày."
    assert last.find("generalfeedback") is None


def test_shortanswer_preserves_decimal_comma_and_escapes_moodle_wildcard():
    assert short_answer_variants("Rút gọn biểu thức.", "(1,5)") == ["(1,5)"]
    assert short_answer_variants("Viết cặp nghiệm.", "(1,5)") == [
        "(1,5)",
        "(1;5)",
        "(1; 5)",
        "(1, 5)",
    ]
    assert short_answer_variants("Viết tích.", "2*x") == [r"2\*x"]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            r"$\begin{cases}x-3y=2\-2x+5y=1\end{cases}$",
            r"\(\begin{cases}x-3y=2\-2x+5y=1\end{cases}\)",
        ),
        (r"$1{,}5x$", r"\(1{,}5x\)"),
        ("$$\n1+2\n=3\n$$", "\\[\n1+2\n=3\n\\]"),
        (r"\$5, $x+\$y$, \(z\) và một dấu $", r"\$5, \(x+\$y\), \(z\) và một dấu $"),
    ],
)
def test_mathjax_delimiters(source: str, expected: str) -> None:
    assert to_mathjax(source) == expected
