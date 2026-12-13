import json
import re
from hashlib import sha256
from html import unescape
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest
import yaml
from typer.testing import CliRunner

from lms.content import cli
from lms.content.books import BookConfigError, load_book
from lms.content.export.lesson_pack import run_export
from lms.content.kc import KcError, run_kc
from lms.content.manifest import read_manifest
from lms.content.ocr import OCRArtifact
from lms.content.questions import QuestionsError, run_questions
from lms.content.review.loader import ReviewSources, filter_questions, page_id
from lms.content.review.store import ReviewStore
from lms.content.schemas import Block, LessonPack
from lms.content.structure import run_structure
from lms.core import llm
from lms.core.config import get_settings

THEORY, WORKSHEET = "ontap-lt", "ontap-bt"
LESSON = f"{THEORY}.C6.L2"
WORKSHEET_LESSON = f"{WORKSHEET}.C6.L2"
KC = "G9.C6.L2.K1"
FIGURE_BYTES = b"synthetic worksheet figure"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def ocr_page(work, page, rows):
    blocks = [
        Block(
            id=f"p{page:04}-b{index:02}",
            kind=kind,
            heading_level=3 if kind == "heading" else None,
            label=label[0] if label else None,
            text_md=text,
            alt_text="Đồ thị thử" if kind == "figure" else None,
            bbox=None,
            confidence="high",
        )
        for index, (kind, text, *label) in enumerate(rows, 1)
    ]
    artifact = OCRArtifact(
        page_no=page,
        page_type="content",
        printed_page_label=None,
        continues_from_previous=page == 3,
        blocks=blocks,
        notes=None,
        source_sha256="a" * 64,
        prompt_sha="b" * 64,
        schema_sha="c" * 64,
    )
    path = work / "ocr" / f"p{page:04}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(artifact.model_dump_json(), encoding="utf-8")
    return path


@pytest.fixture
def paired(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    raw.mkdir()
    catalog = [
        {
            "book_id": THEORY,
            "grade": 9,
            "title": "Lý thuyết thử",
            "file": "a.pdf",
            "kind": "theory",
        },
        {
            "book_id": WORKSHEET,
            "grade": 9,
            "title": "Bài tập thử",
            "file": "b.pdf",
            "kind": "exercises",
            "pair": THEORY,
        },
    ]
    (raw / "books.yaml").write_text(
        yaml.safe_dump(catalog, allow_unicode=True), encoding="utf-8"
    )
    theory = tmp_path / "work" / THEORY
    worksheet = tmp_path / "work" / WORKSHEET
    ocr_page(
        theory,
        1,
        [
            ("heading", "CHƯƠNG 6. Đại số"),
            ("heading", "Bài 6.2. Phân số (trang 3)"),
            ("heading", "**Kiến thức cần nhớ:**"),
            ("paragraph", "\n".join(f"- Mục tiêu {number}" for number in range(1, 8))),
            (
                "table",
                "Tên | Cách làm\n--- | ---\nMục tiêu 8 | Mẫu\nMục tiêu 9 | Tử\nMục tiêu 10 | Dấu",
            ),
            ("heading", "Ví dụ:"),
            ("paragraph", "Tìm số nguyên đứng sau số $6$."),
            ("heading", "Lời giải"),
            ("paragraph", "Kết quả bằng $7$."),
            (
                "example",
                "Ví dụ: Tìm số nguyên đứng sau số $7$.\n**Giải:** Kết quả bằng $8$.",
            ),
        ],
    )
    ocr_page(
        theory,
        2,
        [
            ("heading", "CHƯƠNG 7. Hình học"),
            ("heading", "Bài 7.1. Góc"),
            ("paragraph", "Xem góc trong hình."),
        ],
    )
    worksheet_page = ocr_page(
        worksheet,
        2,
        [
            ("heading", "CHƯƠNG 11  /  Đại số"),
            ("heading", "Phân số", "Bài 6.2"),
            ("paragraph", "**Họ tên:** Học sinh thử Lớp: …"),
            ("heading", "CƠ BẢN"),
            (
                "exercise",
                "**01.** Tìm phân số theo hình.\n....\n02. Tìm $x$:\na) $x+2=7$.",
            ),
            ("paragraph", "····"),
        ],
    )
    ocr_page(
        worksheet,
        3,
        [
            ("paragraph", "b) Viết kết quả dưới dạng phân số.\n$\\ldots$"),
            ("figure", ""),
            ("paragraph", "VẬN DỤNG 03. Tìm số liền trước."),
            ("heading", "THỬ THÁCH"),
            ("exercise", "Rút gọn $x^2$.", "04."),
            ("heading", "LẬP LUẬN"),
            ("exercise", "05. Chứng minh $1/2=2/4$."),
            ("exercise", "**Mã tủ thông minh.** Tìm mật mã thử."),
        ],
    )
    ocr_page(
        worksheet,
        4,
        [
            ("heading", "CHƯƠNG 7  /  Hình học"),
            ("heading", "Bài 7.1. Góc"),
            ("exercise", "01. Tìm góc."),
        ],
    )
    figure = worksheet / "figures" / "p0003-b02.png"
    figure.parent.mkdir()
    figure.write_bytes(FIGURE_BYTES)
    write_json(
        worksheet / "ocr" / "p0003.assets.json",
        {
            "page_no": 3,
            "source_sha256": sha256(
                (worksheet / "ocr" / "p0003.json").read_bytes()
            ).hexdigest(),
            "issues": [],
            "figures": [
                {
                    "block_id": "p0003-b02",
                    "asset": f"figures/{figure.name}",
                    "bbox_used": [0.1, 0.1, 0.9, 0.9],
                    "sha256": sha256(FIGURE_BYTES).hexdigest(),
                }
            ],
        },
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LMS_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path, theory, worksheet, worksheet_page
    get_settings.cache_clear()


def tree_for(root, book_id):
    return run_structure(load_book(root, book_id, require_pdf=False), root)


def tagged(messages, tag):
    for part in messages[0].parts:
        if isinstance(part, llm.TextPart) and (
            match := re.search(rf"<{tag}>(.*?)</{tag}>", part.text, re.DOTALL)
        ):
            return json.loads(unescape(match[1]))
    raise AssertionError(f"Missing <{tag}> in the user message")


def valid_kc(goal_items):
    return {
        "lesson_id": LESSON,
        "kcs": [
            {
                "code": f"G9.C6.L2.K{index}",
                "name": f"So sánh phân số {index}",
                "description": "So sánh phân số bằng cách quy đồng.",
                "section_anchors": ["c6-l2-s1"],
                "prerequisites": [],
                "common_mistakes": ["Nhầm mẫu số."],
                "example_block_ids": [],
            }
            for index in range(1, 4)
        ],
        "goal_coverage": [
            {"goal_index": goal["goal_index"], "kc_codes": [KC]} for goal in goal_items
        ],
    }


def answer(kind, value):
    return {"kind": kind, "value": value, "tolerance": None}


def extraction_item(row, *, book_answer=None):
    return {
        "block_ids": [row["block_id"]],
        "label": None,
        "group": None,
        "part": None,
        "type": "short",
        "stem_md": row["text_md"],
        "choices": [],
        "book_answer": book_answer,
        "kc_codes": [KC],
        "difficulty": "medium",
        "figure_block_ids": [],
    }


def fake_parse(task, *, messages, output_model, ref, **kwargs):
    if task == "kc_extract":
        result = valid_kc(tagged(messages, "lesson_goals"))
    elif task == "question_extract":
        assert tagged(messages, "kcs")[KC]
        rows = tagged(messages, "blocks")
        if ref == WORKSHEET_LESSON:
            result = {"items": [extraction_item(row) for row in reversed(rows)]}
        else:
            rows = [row for row in rows if row["kind"] == "example"]
            assert [row["book_solution"] for row in rows] == [
                "Kết quả bằng $7$.",
                "Kết quả bằng $8$.",
            ]
            result = {
                "items": [
                    extraction_item(row, book_answer=answer("numeric", str(number)))
                    for row, number in zip(rows, [7, 8], strict=True)
                ]
            }
    elif task == "question_solve":
        number = int(ref[-3:])
        value = {
            1: answer("expression", r"$\dfrac{1}{2}$"),
            2: answer("expression", "$(2; 1)$"),
            5: answer("text", "$1/2=2/4$"),
        }.get(number, answer("numeric", "5,0"))
        result = {
            "answer": value,
            "solution_md": "Nhân cả tử và mẫu của $1/2$ với $2$."
            if number == 5
            else "Lời giải thử lần một.",
        }
    elif task == "question_solve_check":
        value = {
            1: answer("expression", r"\(\frac{1}{2}\)"),
            2: answer("expression", "$(2; 3)$"),
            3: answer("none", None),
            4: answer("expression", r"\frac{10}{2}"),
            5: answer("text", "Hai phân số bằng nhau."),
            6: answer("numeric", "5,0"),
        }.get(int(ref[-3:]), answer("numeric", "5.00"))
        result = {
            "answer": value,
            "solution_md": "Chia cả tử và mẫu của $2/4$ cho $2$ ta được $1/2$."
            if ref.endswith("Q005")
            else None,
        }
    else:
        assert task == "answer_equivalence"
        assert kwargs["effort"] == "low"
        assert tagged(messages, "question")["stem_md"]
        first = tagged(messages, "first_answer")
        second = tagged(messages, "second_answer")
        match ref[-3:]:
            case "002":
                assert first["value"] == "$(2; 1)$" and second["value"] == "$(2; 3)$"
                assert any(
                    isinstance(part, llm.ImagePart) for part in messages[0].parts
                )
                result = {"equivalent": False, "reason": "Tung độ khác nhau."}
            case "004":
                assert first["value"] == "5,0" and second["value"] == r"\frac{10}{2}"
                result = {"equivalent": True, "reason": "Cả hai bằng năm."}
            case "005":
                assert first["value"] == "$1/2=2/4$"
                assert second["value"] == "Hai phân số bằng nhau."
                assert "Nhân" in tagged(messages, "first_reasoning")
                assert "Chia" in tagged(messages, "second_reasoning")
                result = {
                    "equivalent": True,
                    "reason": "Cùng chứng minh hai phân số bằng nhau.",
                }
            case _:
                raise AssertionError(f"Unexpected equivalence call for {ref}")
    return output_model.model_validate(result)


def prepare_qa(root, monkeypatch):
    parse = Mock(side_effect=fake_parse)
    monkeypatch.setattr(llm, "parse", parse)
    tree_for(root, THEORY)
    tree_for(root, WORKSHEET)
    book = load_book(root, THEORY, require_pdf=False)
    run_kc(book, root, lesson_id=LESSON, sync=True)
    parse.reset_mock()
    return parse, book


def test_structure_reads_paired_headings_without_resolver(paired, monkeypatch):
    root, theory, worksheet, _ = paired
    resolver = Mock(
        side_effect=AssertionError("Heading-only structure must skip the resolver")
    )
    monkeypatch.setattr(llm, "parse", resolver)
    theory_chapters = tree_for(root, THEORY).chapters
    worksheet_chapters = tree_for(root, WORKSHEET).chapters
    assert [(ch.chapter_no, ch.title) for ch in theory_chapters] == [
        (6, "Đại số"),
        (7, "Hình học"),
    ]
    assert [(ch.chapter_no, ch.title) for ch in worksheet_chapters] == [
        (6, "Đại số"),
        (7, "Hình học"),
    ]
    lesson = theory_chapters[0].lessons[0]
    assert (lesson.lesson_id, lesson.lesson_no, lesson.title) == (LESSON, 2, "Phân số")
    assert [item.title for item in lesson.sections[:2]] == [
        "Kiến thức cần nhớ",
        "Ví dụ",
    ]
    markdown = (theory / "lessons" / LESSON / "lesson.md").read_text(encoding="utf-8")
    assert markdown.count("## Ví dụ {") == 1
    assert "Kết quả bằng $8$." in markdown
    draft = worksheet_chapters[0].lessons[0]
    assert (draft.lesson_id, draft.page_start, draft.page_end) == (
        WORKSHEET_LESSON,
        2,
        3,
    )
    assert read_json(worksheet / "structure" / "decisions.json") == {
        "decisions": [],
        "warnings": [
            {
                "code": "chapter_heading_mismatch",
                "block_id": "p0002-b02",
                "page_no": 2,
                "heading_chapter": 11,
                "lesson_chapter": 6,
            }
        ],
    }
    resolver.assert_not_called()


@pytest.mark.parametrize("target", ["absent", WORKSHEET])
def test_catalog_rejects_an_invalid_pair_target(paired, target):
    root, *_ = paired
    path = root / "raw" / "books.yaml"
    entries = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries[1]["pair"] = target
    path.write_text(yaml.safe_dump(entries), encoding="utf-8")
    with pytest.raises(BookConfigError, match="sách lý thuyết hợp lệ"):
        load_book(root, WORKSHEET, require_pdf=False)


def test_theory_goals_cover_bullets_and_table_rows_and_retry(paired, monkeypatch):
    root, theory, *_ = paired
    tree_for(root, THEORY)
    calls = []

    def parse(task, *, messages, output_model, **kwargs):
        assert task == "kc_extract"
        goals = tagged(messages, "lesson_goals")
        assert [item["goal_index"] for item in goals] == list(range(1, 9))
        assert "\n".join(item["text"] for item in goals).splitlines() == [
            *(f"Mục tiêu {index}" for index in range(1, 8)),
            "Mục tiêu 8 | Mẫu",
            "Mục tiêu 9 | Tử",
            "Mục tiêu 10 | Dấu",
        ]
        result = valid_kc(goals)
        if not calls:
            result["goal_coverage"].pop()
        else:
            assert "goal_coverage" in messages[0].parts[-1].text
        calls.append(goals)
        return output_model.model_validate(result)

    monkeypatch.setattr(llm, "parse", parse)
    book = load_book(root, THEORY, require_pdf=False)
    assert run_kc(book, root, lesson_id=LESSON, sync=True)[LESSON].steps["kc"] == "done"
    assert len(calls) == 2
    assert len(read_json(theory / "kc" / f"{LESSON}.json")["goal_coverage"]) == 8
    with pytest.raises(KcError, match=THEORY):
        run_kc(load_book(root, WORKSHEET, require_pdf=False), root, sync=True)


def test_paired_questions_cross_check_review_and_export(paired, monkeypatch):
    root, theory, worksheet, _ = paired
    parse, _ = prepare_qa(root, monkeypatch)
    result = CliRunner().invoke(
        cli.app,
        [
            "questions",
            "--book",
            WORKSHEET,
            "--lesson",
            LESSON,
            "--sync",
            "--cross-check",
        ],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    questions = read_json(theory / "questions" / f"{LESSON}.json")
    practice, examples = questions[:6], questions[6:]
    assert len(examples) == 2
    assert [item["question_id"] for item in questions] == [
        f"{LESSON}.Q{index:03}" for index in range(1, 9)
    ]
    assert {item["lesson_id"] for item in questions} == {LESSON}
    assert [item["source"]["label"] for item in practice] == [
        "01.",
        "02.",
        "03.",
        "04.",
        "05.",
        "Mã tủ thông minh.",
    ]
    assert [item["difficulty"] for item in practice] == [
        "easy",
        "easy",
        "medium",
        "hard",
        "hard",
        "hard",
    ]
    assert practice[1]["source"] == {
        "kind": "exercise",
        "book_id": WORKSHEET,
        "label": "02.",
        "page_no": 2,
        "block_ids": ["p0002-b05", "p0003-b01", "p0003-b02"],
    }
    assert "a)" in practice[1]["stem_md"] and "b)" in practice[1]["stem_md"]
    assert all(
        item["source"]["book_id"] == WORKSHEET and item["kc_codes"] == [KC]
        for item in practice
    )
    assert all(
        item["answer_source"] == "ai_generated" and item["needs_verification"]
        for item in practice
    )
    assert all(
        item["source"]["book_id"] == THEORY
        and item["source"]["kind"] == "example"
        and item["answer_source"] == "book_solution"
        for item in examples
    )
    assert not (worksheet / "questions").is_dir()

    extract = next(
        call for call in parse.call_args_list if call.kwargs["ref"] == WORKSHEET_LESSON
    )
    message = extract.kwargs["messages"][0].parts[0].text
    assert all(
        value not in message for value in ("Họ tên", "Lớp", "....", "····", "ldots")
    )
    first = {
        call.kwargs["ref"]: call.kwargs
        for call in parse.call_args_list
        if call.args == ("question_solve",)
    }
    checks = [
        call.kwargs
        for call in parse.call_args_list
        if call.args == ("question_solve_check",)
    ]
    assert len(first) == len(checks) == len(practice)
    for call in checks:
        initial = first[call["ref"]]
        assert call["effort"] == "high" and call["system"] != initial["system"]
        assert call["messages"] == initial["messages"]
        assert set(tagged(call["messages"], "question")) == {
            "type",
            "stem_md",
            "choices",
            "figures",
        }
    assert isinstance(first[f"{LESSON}.Q002"]["messages"][0].parts[1], llm.ImagePart)
    check_file = theory / "questions" / f"{LESSON}.check.json"
    assert [item["agree"] for item in read_json(check_file)] == [
        True,
        False,
        None,
        True,
        True,
        True,
    ]
    assert [item["method"] for item in read_json(check_file)] == [
        "normalized",
        "llm",
        None,
        "llm",
        "llm",
        "exact",
    ]
    parse.reset_mock()
    rerun = CliRunner().invoke(
        cli.app,
        ["questions", "--book", THEORY, "--lesson", LESSON, "--sync", "--cross-check"],
    )
    assert rerun.exit_code == 0, (rerun.output, rerun.exception)
    parse.assert_not_called()

    sources = ReviewSources(theory)
    disagree = filter_questions(
        sources.questions[LESSON],
        None,
        True,
        checks=sources.question_checks,
        disagreements_only=True,
    )
    assert list(disagree) == [f"{LESSON}.Q002"]
    store = ReviewStore(root / "review" / "review.sqlite", sources)
    store.approve("page", page_id(THEORY, 1), reviewer="Giáo viên")
    store.approve("lesson_tree", LESSON, reviewer="Giáo viên")
    store.approve("kc_set", LESSON, reviewer="Giáo viên")
    for question in sources.questions[LESSON]:
        store.approve(
            "question",
            question.question_id,
            reviewer="Giáo viên",
            answer_checked=question.needs_verification,
        )
    assert run_export(root, THEORY, lesson_id=LESSON).exported == [LESSON]
    output = root / "export" / THEORY
    pack = LessonPack.model_validate_json(
        (output / "lesson_packs" / f"{LESSON}.json").read_bytes()
    )
    assert pack.practice_question_ids == [item["question_id"] for item in practice]
    assert [item.question_id for item in pack.worked_examples] == [
        item["question_id"] for item in examples
    ]
    untrusted = [f"{LESSON}.Q{number:03}" for number in (2, 3)]
    assert [item["question_id"] for item in read_json(output / "solutions.json")] == [
        qid for qid in pack.practice_question_ids if qid not in untrusted
    ]
    xml = ElementTree.parse(output / "moodle" / f"{LESSON}.xml")
    assert xml.findtext(".//tag/text[.='lms_leak_judge']") == "lms_leak_judge"
    for qid in untrusted:
        node = xml.find(f"question[idnumber='{qid}']")
        assert node is not None
        assert node.get("type") == "essay"
        assert node.find("answer") is None
        assert not node.findtext("generalfeedback/text")
        assert not node.findtext("graderinfo/text")
        assert "lms_solution_approved" not in [
            tag.text for tag in node.findall("tags/tag/text")
        ]
    assert len(xml.findall(".//idnumber")) == len(questions)
    assert (
        xml.findtext(f"question[idnumber='{LESSON}.Q004']/generalfeedback/text")
        == "Lời giải thử lần một."
    )
    assert (
        xml.findtext(f"question[idnumber='{LESSON}.Q005']/graderinfo/text")
        == r"Nhân cả tử và mẫu của \(1/2\) với \(2\)."
    )
    assert not xml.findtext(f"question[idnumber='{LESSON}.Q005']/generalfeedback/text")
    assert xml.find(".//questiontext/file").get("name") == f"{WORKSHEET}-p0003-b02.png"
    assert (
        output / "assets" / f"{WORKSHEET}-p0003-b02.png"
    ).read_bytes() == FIGURE_BYTES


def test_missing_exercise_in_extraction_fails_lesson_after_retry(paired, monkeypatch):
    root, theory, *_ = paired
    parse, book = prepare_qa(root, monkeypatch)

    def incomplete(task, **kwargs):
        result = fake_parse(task, **kwargs)
        result.items.pop()
        return result

    parse.side_effect = incomplete
    record = run_questions(book, root, lesson_id=LESSON, sync=True)[LESSON]
    assert record.steps["questions"] == "failed"
    assert "thiếu câu bài tập" in record.error
    assert not (theory / "questions" / f"{LESSON}.json").exists()
    assert [call.args[0] for call in parse.call_args_list] == ["question_extract"] * 2


@pytest.mark.parametrize(
    "short_answer, short_type",
    [(r"$x=\frac{y-1}{2}$", "short"), ("$(2; 3)$", "essay"), ("$x=2 y=3$", "essay")],
)
def test_worksheet_splits_independent_results_and_resumes(
    paired, monkeypatch, short_answer, short_type
):
    root, theory, worksheet, _ = paired
    problems = [
        (
            "Tìm ƯCLN và BCNN của 12 và 18.",
            [
                ("numeric", "Tìm ƯCLN của 12 và 18.", "numeric", "6"),
                ("numeric", "Tìm BCNN của 12 và 18.", "numeric", "36"),
            ],
        ),
        (
            "Tính $7^2$; $(-3)^3$; $-4^2$.",
            [
                ("numeric", f"Tính ${power}$.", "numeric", value)
                for power, value in [("7^2", "49"), ("(-3)^3", "-27"), ("-4^2", "-16")]
            ],
        ),
        (
            "Đổi chủ thể $x$ trong $y=2x+1$. Giải thích vì sao kết quả đúng bằng thay ngược.",
            [
                (
                    "short",
                    "Đổi chủ thể $x$ trong $y=2x+1$.",
                    "expression",
                    short_answer,
                ),
                (
                    "short",
                    "Giải thích bằng thay ngược biểu thức của $x$ trong $y=2x+1$.",
                    "text",
                    "Thay biểu thức của $x$ vào vế phải thu được $y$.",
                ),
            ],
        ),
        ("Liệt kê các ước của 6.", []),
    ]
    ocr_page(
        worksheet,
        2,
        [
            ("heading", "CHƯƠNG 6. Đại số"),
            ("heading", "Phân số", "Bài 6.2"),
            ("heading", "VẬN DỤNG"),
            *(
                ("exercise", f"{index:02}. {stem}")
                for index, (stem, _) in enumerate(problems, 1)
            ),
        ],
    )
    ocr_page(worksheet, 3, [])
    parse, book = prepare_qa(root, monkeypatch)
    solved = {"Liệt kê các ước của 6.": ("text", "1; 2; 3; 6")}
    solved.update(
        {stem: (kind, value) for _, parts in problems for _, stem, kind, value in parts}
    )

    def parse_split(task, *, messages, output_model, ref, **kwargs):
        if task == "question_extract" and ref == WORKSHEET_LESSON:
            rows = tagged(messages, "blocks")
            items = [
                dict(
                    extraction_item(row),
                    subquestions=[
                        {"type": question_type, "stem_md": stem}
                        for question_type, stem, _, _ in parts
                    ],
                )
                for row, (_, parts) in zip(rows, problems, strict=True)
            ]
            assert "subquestions" in kwargs["system"]
            if len(messages[0].parts) == 1:
                items[0]["subquestions"].pop()
            return output_model.model_validate({"items": items})
        if task == "question_solve":
            question = tagged(messages, "question")
            kind, value = solved[question["stem_md"]]
            if ref.endswith("Q003b"):
                assert question["type"] == "essay"
            return output_model.model_validate(
                {"answer": answer(kind, value), "solution_md": "Giải từng bước."}
            )
        return fake_parse(
            task, messages=messages, output_model=output_model, ref=ref, **kwargs
        )

    parse.side_effect = parse_split
    run_questions(book, root, lesson_id=LESSON, sync=True)
    output = theory / "questions" / f"{LESSON}.json"
    original = output.read_bytes()
    rows = read_json(output)
    assert [row["question_id"] for row in rows] == [
        f"{LESSON}.Q{suffix}"
        for suffix in (
            "001a",
            "001b",
            "002a",
            "002b",
            "002c",
            "003a",
            "003b",
            "004",
            "005",
            "006",
        )
    ]
    assert [row["source"]["label"] for row in rows[:8]] == [
        "01a",
        "01b",
        "02a",
        "02b",
        "02c",
        "03a",
        "03b",
        "04.",
    ]
    assert [row["type"] for row in rows[:8]] == ["numeric"] * 5 + [
        short_type,
        "essay",
        "short",
    ]
    assert rows[5]["grading"] == ("manual" if short_type == "essay" else "auto")
    assert rows[6]["grading"] == "manual"
    assert all(row["grading"] == "auto" for row in [*rows[:5], rows[7]])
    for start, end, number in ((0, 2, 1), (2, 5, 2), (5, 7, 3)):
        group = rows[start:end]
        assert {row["group_id"] for row in group} == {f"{LESSON}.G{number:03}"}
        assert all(
            row["source"]["block_ids"] == [f"p0002-b{number + 3:02}"] for row in group
        )
        assert all(row["source"]["book_id"] == WORKSHEET for row in group)
        assert all(
            row["difficulty"] == "medium" and row["kc_codes"] == [KC] for row in group
        )
    assert rows[7]["group_id"] is None
    parse.reset_mock()
    run_questions(book, root, lesson_id=LESSON, sync=True)
    assert output.read_bytes() == original
    parse.assert_not_called()


def test_worksheet_inherits_combined_group_heading_across_pages(paired, monkeypatch):
    root, theory, worksheet, _ = paired
    ocr_page(
        worksheet,
        2,
        [
            ("heading", "CHƯƠNG 11 / Đại số"),
            ("heading", "Phân số", "Bài 6.2"),
            ("heading", "**CƠ BẢN:**"),
            ("exercise", "**Số đứng trước** Tìm số đứng trước $3$."),
            ("heading", "VẬN\u00a0 DỤNG"),
            ("exercise", "08. Rút gọn phân số $4/6$."),
            ("heading", "### **THỬ\u00a0THÁCH\u2009/\u202fLẬP\u00a0LUẬN:**"),
        ],
    )
    ocr_page(
        worksheet,
        3,
        [
            ("exercise", "09. Tìm hai góc còn lại."),
            ("exercise", "10. Tính diện tích hình vuông."),
            ("exercise", "**Hình vuông** Tìm chu vi.", "11."),
            ("exercise", "**12.** **Bể nước.** Tìm thể tích."),
            ("paragraph", "**Mã tủ thông minh** Tìm mật mã."),
        ],
    )
    _, book = prepare_qa(root, monkeypatch)
    result = run_questions(book, root, lesson_id=LESSON, sync=True)
    assert result[LESSON].steps["questions"] == "done"
    questions = read_json(theory / "questions" / f"{LESSON}.json")
    assert [
        (item["source"]["label"], item["difficulty"])
        for item in questions
        if item["source"]["book_id"] == WORKSHEET
    ] == [
        ("Số đứng trước", "easy"),
        ("08.", "medium"),
        ("09.", "hard"),
        ("10.", "hard"),
        ("11.", "hard"),
        ("12.", "hard"),
        ("Mã tủ thông minh", "hard"),
    ]


def test_cross_check_retries_only_failed_equivalence(paired, monkeypatch):
    root, theory, *_ = paired
    parse, book = prepare_qa(root, monkeypatch)

    def unavailable(task, **kwargs):
        if task == "answer_equivalence" and kwargs["ref"].endswith("Q002"):
            raise llm.LLMTruncated("Không có kết luận")
        return fake_parse(task, **kwargs)

    parse.side_effect = unavailable
    run_questions(book, root, lesson_id=LESSON, sync=True, cross_check=True)
    check_file = theory / "questions" / f"{LESSON}.check.json"
    failed = read_json(check_file)[1]
    assert failed["agree"] is None and failed["method"] == "llm"
    parse.reset_mock(side_effect=True)
    parse.side_effect = fake_parse
    run_questions(book, root, lesson_id=LESSON, sync=True, cross_check=True)
    assert read_json(check_file)[1]["agree"] is False
    parse.assert_called_once()
    assert parse.call_args.args == ("answer_equivalence",)
    assert parse.call_args.kwargs["ref"].endswith("Q002")


def test_resumes_pending_independent_batch_without_repeating_first_solve(
    paired, monkeypatch
):
    root, theory, *_ = paired
    parse, book = prepare_qa(root, monkeypatch)
    run_questions(book, root, lesson_id=LESSON, sync=True)
    parse.reset_mock()
    requested = {}

    def submit(task, requests):
        assert task == "question_solve_check"
        requested.update((request.custom_id, request) for request in requests)
        return "batch_check"

    def parse_result(request, model):
        if request.ref.endswith("Q003"):
            raise llm.LLMTruncated("Không có đủ đầu ra")
        return fake_parse(
            "question_solve_check",
            messages=request.messages,
            output_model=model,
            ref=request.ref,
        )

    batch_submit = Mock(side_effect=submit)
    batch_results = Mock(side_effect=llm.LLMBatchPending("batch_check"))
    monkeypatch.setattr(llm, "batch_submit", batch_submit)
    monkeypatch.setattr(llm, "batch_results", batch_results)
    monkeypatch.setattr(llm, "parse_batch_result", parse_result)
    cleanup = Mock()
    monkeypatch.setattr(llm, "batch_cleanup", cleanup)
    with pytest.raises(QuestionsError, match="Hết thời gian"):
        run_questions(book, root, lesson_id=LESSON, cross_check=True, timeout=0)

    checkpoint = read_manifest(theory / "manifest.json", THEORY)
    assert checkpoint.questions_batch.task == "question_solve_check"
    assert (theory / "questions" / f"{LESSON}.json").exists()
    assert not (theory / "questions" / f"{LESSON}.check.json").exists()
    batch_results.side_effect = None
    batch_results.return_value = requested
    run_questions(book, root, lesson_id=LESSON, cross_check=True)
    assert read_json(theory / "questions" / f"{LESSON}.check.json")[2]["agree"] is None
    assert [call.args for call in parse.call_args_list] == [("answer_equivalence",)] * 3
    batch_submit.assert_called_once()
    cleanup.assert_called_once_with("batch_check")
