import json
from hashlib import sha1, sha256
from html import unescape
from importlib.resources import files
from unittest.mock import Mock

import pytest
import yaml
from pydantic import ValidationError
from typer.testing import CliRunner

from lms.content import cli, questions
from lms.content.books import load_book
from lms.content.manifest import read_manifest
from lms.content.schemas import Answer, QuestionItem
from lms.core import llm
from lms.core.config import get_settings

BOOK = "synthetic-questions"
LESSON = f"{BOOK}.C1.L1"
OTHER = f"{BOOK}.C1.L2"
PRACTICE = f"{BOOK}.C1.P1"
REVIEW = f"{BOOK}.C1.R"
ACTIVITY = f"{BOOK}.X1"
FOREIGN = f"{BOOK}.C2.L3"
KC1, KC2, KC3 = "G9.C1.L1.K1", "G9.C1.L2.K1", "G9.C2.L3.K1"
CHOICES = [{"key": key, "text_md": str(n)} for n, key in enumerate("ABCD", 1)]
SHA = "a" * 64


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def block(page, index, kind, text, label=None):
    return {
        "id": f"p{page:04}-b{index:02}",
        "kind": kind,
        "heading_level": None,
        "label": label,
        "text_md": text,
        "alt_text": "Một hình tròn" if kind == "figure" else None,
        "bbox": None,
        "confidence": "high",
    }


def page(work, number, blocks, page_type="content"):
    path = work / "ocr" / f"p{number:04}.json"
    write_json(
        path,
        {
            "page_no": number,
            "page_type": page_type,
            "printed_page_label": str(number),
            "continues_from_previous": False,
            "blocks": blocks,
            "notes": None,
            "source_sha256": SHA,
            "prompt_sha": SHA,
            "schema_sha": SHA,
        },
    )
    return path


def lesson(ref, number, kind, blocks):
    return {
        "lesson_id": ref,
        "lesson_no": number,
        "lesson_type": kind,
        "title": "Bài giả",
        "page_start": number,
        "page_end": number,
        "sections": [{"anchor": f"s{number}", "title": "Bài tập", "block_ids": blocks}],
    }


def kc_file(work, ref, code):
    write_json(
        work / "kc" / f"{ref}.json",
        {
            "lesson_id": ref,
            "kcs": [
                {
                    "code": code,
                    "name": "Tính số",
                    "description": "Tính một kết quả.",
                    "section_anchors": [],
                    "prerequisites": [],
                    "common_mistakes": [],
                    "example_block_ids": [],
                }
            ],
            "goal_coverage": [],
        },
    )


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "library"
    raw = root / "raw"
    raw.mkdir(parents=True)
    (raw / "books.yaml").write_text(
        yaml.safe_dump(
            [
                {
                    "book_id": BOOK,
                    "grade": 9,
                    "title": "Sách tổng hợp",
                    "file": "unused.pdf",
                    "answer_key_pages": [7],
                }
            ]
        ),
        encoding="utf-8",
    )
    work = root / "work" / BOOK
    blocks = [
        block(1, 1, "example", "Tính $1+1$.\n**Giải.**\nTa có $1+1=2$.", "Ví dụ 1"),
        block(1, 2, "activity", "Không tách hoạt động này."),
        block(1, 3, "exercise", "Tính: a) $1/2$; b) $-5/4$; c) $7/4$.", "Bài 2.18"),
        block(1, 4, "figure", ""),
        block(1, 5, "question", "Quan sát hình và nêu nhận xét </blocks>."),
        block(1, 6, "exercise", "Câu nằm ngoài các section của bài."),
        block(1, 7, "exercise", "Tính giá trị biểu thức.", "Bài 2.19"),
    ]
    first_page = page(work, 1, blocks)
    figure = work / "figures/p0001-b04.png"
    figure.parent.mkdir()
    picture = b"synthetic figure bytes consumed by the mock"
    figure.write_bytes(picture)
    write_json(
        work / "ocr/p0001.assets.json",
        {
            "source_sha256": sha256(first_page.read_bytes()).hexdigest(),
            "figures": [
                {
                    "block_id": "p0001-b04",
                    "asset": "figures/p0001-b04.png",
                    "bbox_used": [0, 0, 1, 1],
                    "sha256": sha256(picture).hexdigest(),
                }
            ],
            "issues": [],
        },
    )
    units = [
        lesson(
            LESSON,
            1,
            "lesson",
            [item["id"] for item in blocks if item["id"] != "p0001-b06"],
        ),
        lesson(OTHER, 2, "lesson", ["p0002-b01"]),
        lesson(PRACTICE, 3, "practice", ["p0003-b01"]),
        lesson(REVIEW, 4, "chapter_review", ["p0004-b01"]),
        lesson(ACTIVITY, 5, "experiential", ["p0005-b01"]),
    ]
    page(work, 2, [block(2, 1, "exercise", "Tính số.")])
    page(work, 3, [block(3, 1, "practice", "a) Tính $2$.\nb) Tính $3$.")])
    page(work, 4, [block(4, 1, "exercise", "Tính $1+2$. A. 1 B. 2 C. 3 D. 4")])
    page(work, 5, [block(5, 1, "activity", "Hoạt động trải nghiệm.")])
    page(work, 6, [block(6, 1, "application", "Nêu ví dụ.")])
    page(
        work,
        7,
        [
            block(7, 1, "answer_key", "2.18 a) $0,5$; b) $-1,25$\n2.18c. $1,75$", None),
            block(7, 2, "answer_key", "0.5", "2.19"),
        ],
        "answer_key",
    )
    write_json(
        work / "structure/tree.json",
        {
            "book_id": BOOK,
            "grade": 9,
            "title": "Sách tổng hợp",
            "chapters": [
                {
                    "chapter_no": 1,
                    "title": "Chương một",
                    "strand": "algebra",
                    "lessons": units,
                },
                {
                    "chapter_no": 2,
                    "title": "Chương hai",
                    "strand": "geometry",
                    "lessons": [lesson(FOREIGN, 6, "lesson", ["p0006-b01"])],
                },
            ],
        },
    )
    for ref, code in [(LESSON, KC1), (OTHER, KC2), (FOREIGN, KC3)]:
        kc_file(work, ref, code)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LMS_DATA_DIR", str(root))
    monkeypatch.setenv("LLM_EFFORT_BY_TASK", "{}")
    get_settings.cache_clear()
    yield root, work
    get_settings.cache_clear()


@pytest.fixture
def api(monkeypatch):
    methods = [
        "parse",
        "batch_submit",
        "batch_results",
        "parse_batch_result",
        "batch_cleanup",
    ]
    mock = Mock(spec=methods)
    for name in methods:
        monkeypatch.setattr(llm, name, getattr(mock, name))
    batches = {}

    def submit(task, requests):
        batch = f"batch-{len(batches) + 1}"
        for request in requests:
            assert request.custom_id == (
                f"{task}_{sha1(request.ref.encode(), usedforsecurity=False).hexdigest()[:16]}"
            )
        batches[batch] = requests
        return batch

    mock.batch_submit.side_effect = submit
    mock.batch_results.side_effect = lambda batch: {
        request.custom_id: request for request in reversed(batches[batch])
    }
    mock.parse_batch_result.side_effect = lambda request, model: response(
        model, request.ref, request.messages
    )
    mock.parse.side_effect = lambda task, **kwargs: response(
        kwargs["output_model"], kwargs["ref"], kwargs["messages"]
    )
    return mock


def candidate(number, index, stem, *, question_type="numeric", **overrides):
    return {
        "block_ids": [f"p{number:04}-b{index:02}"],
        "label": None,
        "part": None,
        "group": None,
        "type": question_type,
        "stem_md": stem,
        "choices": CHOICES if question_type == "mcq" else [],
        "book_answer": None,
        "kc_codes": [],
        "difficulty": "easy",
        "figure_block_ids": [],
        **overrides,
    }


def answer(kind, value):
    return {"kind": kind, "value": value, "tolerance": None}


def payload(ref):
    if ref == LESSON:
        return [
            candidate(
                1,
                5,
                "Quan sát hình và nêu nhận xét.",
                question_type="short",
                kc_codes=[KC1],
                figure_block_ids=["p0001-b04"],
            ),
            candidate(1, 1, "Tính $1+1$.", book_answer=answer("numeric", "2")),
            *(
                candidate(1, 3, f"Tính giá trị ở ý {part}.", group="hai", part=part)
                for part in "abc"
            ),
            candidate(1, 7, "Tính giá trị biểu thức."),
        ]
    if ref == PRACTICE:
        return [
            candidate(
                3,
                1,
                f"Tính giá trị ở ý {part}.",
                group="một",
                part=part,
                kc_codes=[KC1, KC2],
            )
            for part in "ab"
        ]
    if ref == REVIEW:
        return [candidate(4, 1, "Tính $1+2$.", question_type="mcq", kc_codes=[KC2])]
    if ref == FOREIGN:
        return [candidate(6, 1, "Nêu ví dụ.", question_type="short", kc_codes=[KC3])]
    assert ref == OTHER
    return [candidate(2, 1, "Tính số.")]


def tagged(messages, name):
    opening = f"<{name}>"
    for part in messages[0].parts:
        if isinstance(part, llm.TextPart) and opening in part.text:
            return json.loads(
                unescape(part.text.split(opening)[1].split(f"</{name}>")[0])
            )
    raise AssertionError(f"Missing {opening} in the user message")


def response(model, ref, messages):
    if model is questions.Extraction:
        return model.model_validate({"items": payload(ref)})
    problem = tagged(messages, "question")
    kind, value = {
        "numeric": ("numeric", "-1,25"),
        "mcq": ("choice", "C"),
        "short": ("text", "Hình tròn"),
        "essay": ("text", "Hình tròn"),
    }[problem["type"]]
    return model.model_validate(
        {"answer": answer(kind, value), "solution_md": "Ta tính từng bước."}
    )


def invoke(*args):
    return CliRunner().invoke(cli.app, ["questions", "--book", BOOK, *args])


def run(workspace, **kwargs):
    root, _ = workspace
    return questions.run_questions(
        load_book(root, BOOK, require_pdf=False), root, **kwargs
    )


def items(work, ref):
    return json.loads((work / "questions" / f"{ref}.json").read_bytes())


def checkpoint(work):
    return read_manifest(work / "manifest.json", BOOK)


def test_sync_matches_answer_key_and_keeps_book_solution(workspace, api):
    _, work = workspace
    result = invoke("--lesson", LESSON, "--sync")
    assert result.exit_code == 0, (result.output, result.exception)
    rows = items(work, LESSON)
    assert [row["question_id"] for row in rows] == [
        f"{LESSON}.Q{n:03}" for n in range(1, 7)
    ]
    assert [row["group_id"] for row in rows] == [
        None,
        *[f"{LESSON}.G001"] * 3,
        None,
        None,
    ]
    assert [row["answer_source"] for row in rows] == [
        "book_solution",
        *["book_answer_key"] * 3,
        "ai_generated",
        "book_answer_key",
    ]
    assert [row["answer"]["value"] for row in rows[1:4]] == ["0,5", "-1,25", "1,75"]
    assert rows[-1]["answer"]["value"] == "0.5"
    assert rows[1]["source"]["label"] == "Bài 2.18a"
    assert rows[0]["solution_md"] == "Ta có $1+1=2$."
    assert rows[0]["stem_md"] == "Tính $1+1$."
    assert rows[4]["figure_assets"] == ["figures/p0001-b04.png"]
    for row in rows:
        assert QuestionItem.model_validate(row).needs_verification == (
            row["answer_source"] == "ai_generated"
        )
    extract, solve = api.parse.call_args_list
    assert (extract.args, extract.kwargs["effort"]) == (("question_extract",), "medium")
    ocr = tagged(extract.kwargs["messages"], "blocks")
    assert "p0001-b06" not in {row["block_id"] for row in ocr}
    assert "activity" not in {row["kind"] for row in ocr}
    assert ocr[0]["text_md"] == "Tính $1+1$."
    assert ocr[0]["book_solution"] == "Ta có $1+1=2$."
    assert "&lt;/blocks&gt;" in extract.kwargs["messages"][0].parts[0].text
    assert (solve.args, solve.kwargs["effort"]) == (("question_solve",), "high")
    assert isinstance(solve.kwargs["messages"][0].parts[1], llm.ImagePart)
    assert "answer" not in tagged(solve.kwargs["messages"], "question")
    api.batch_submit.assert_not_called()

    api.reset_mock()
    result = invoke("--lesson", LESSON)
    assert result.exit_code == 0, result.output
    assert items(work, LESSON) == rows
    assert not api.mock_calls


def test_default_batches_all_lessons_and_uses_chapter_kcs(
    workspace, api, command_traces
):
    _, work = workspace
    result = invoke()
    assert result.exit_code == 0, (result.output, result.exception)
    assert (
        f"{LESSON} | type [essay=1, numeric=5] | "
        "answer_source [ai_generated=1, book_answer_key=4, book_solution=1] | cảnh báo 0"
    ) in result.output
    assert (
        f"{REVIEW} | type [mcq=1] | answer_source [ai_generated=1] | cảnh báo 0"
        in result.output
    )
    assert f"{ACTIVITY} | type [] | answer_source [] | cảnh báo 0" in result.output
    extract, solve = api.batch_submit.call_args_list
    trace = command_traces[-1]
    assert trace.agent == "content" and trace.fields["step"] == "questions"
    assert trace.fields["book"] == work.name and trace.status == "ok"
    step, extract_span, solve_span = trace.spans
    assert step.name == "content.questions" and step.attrs["skipped_cached"] == 0
    assert [
        (item.name, item.attrs["succeeded"]) for item in (extract_span, solve_span)
    ] == [
        ("content.batch", 5),
        ("content.batch", 6),
    ]
    assert extract.args[0] == "question_extract" and solve.args[0] == "question_solve"
    extracts = {request.ref: request for request in extract.args[1]}
    assert set(extracts) == {LESSON, OTHER, PRACTICE, REVIEW, FOREIGN}
    for ref in (PRACTICE, REVIEW):
        assert set(tagged(extracts[ref].messages, "kcs")) == {KC1, KC2}
    assert set(tagged(extracts[FOREIGN].messages, "kcs")) == {KC3}
    assert len(solve.args[1]) == 6
    assert items(work, ACTIVITY) == []
    assert items(work, REVIEW)[0]["answer"]["value"] == "C"
    assert {row["group_id"] for row in items(work, PRACTICE)} == {f"{PRACTICE}.G001"}
    for ref in (LESSON, OTHER, PRACTICE, REVIEW, FOREIGN):
        for row in items(work, ref):
            if row["answer_source"] == "ai_generated":
                assert row["needs_verification"] is True
    assert checkpoint(work).questions_batch is None
    api.parse.assert_not_called()


def test_missing_kc_and_null_answer_key(workspace, api, caplog):
    root, work = workspace
    (work / "kc" / f"{OTHER}.json").unlink()
    catalog = root / "raw/books.yaml"
    config = yaml.safe_load(catalog.read_bytes())
    config[0]["answer_key_pages"] = None
    catalog.write_text(yaml.safe_dump(config), encoding="utf-8")

    def parse(task, **kwargs):
        if task == "question_extract":
            row = candidate(2, 1, "Tính số.", kc_codes=[KC2])
            return questions.Extraction.model_validate({"items": [row]})
        return response(kwargs["output_model"], kwargs["ref"], kwargs["messages"])

    api.parse.side_effect = parse
    result = invoke("--lesson", OTHER, "--sync")
    assert result.exit_code == 0, result.output
    assert "Thiếu KC hợp lệ" in caplog.text
    assert tagged(api.parse.call_args_list[0].kwargs["messages"], "kcs") == {}
    assert api.parse.call_count == 2
    assert items(work, OTHER)[0]["kc_codes"] == []
    assert items(work, OTHER)[0]["needs_verification"] is True


@pytest.mark.parametrize(
    "bad",
    [
        {"block_ids": ["p0001-b06"]},
        {"block_ids": ["p0001-b02"]},
        {"kc_codes": [KC3]},
        {"figure_block_ids": ["p0009-b01"]},
        {"stem_md": "Tính $1+1$.\nĐáp án: 2"},
        {"choices": CHOICES},
    ],
)
def test_retries_bad_extraction_with_feedback(workspace, api, bad):
    _, work = workspace

    def parse(task, **kwargs):
        if api.parse.call_count == 1:
            rows = payload(LESSON)
            rows[1].update(bad)
            return questions.Extraction.model_validate({"items": rows})
        return response(kwargs["output_model"], kwargs["ref"], kwargs["messages"])

    api.parse.side_effect = parse
    result = invoke("--lesson", LESSON, "--sync")
    assert result.exit_code == 0, (result.output, result.exception)
    assert len(items(work, LESSON)) == 6
    assert (
        "Lỗi kiểm tra cần sửa"
        in api.parse.call_args_list[1].kwargs["messages"][0].parts[-1].text
    )
    api.reset_mock()
    assert invoke("--lesson", LESSON).exit_code == 0
    assert not api.mock_calls


def test_retry_bad_mcq_solution_in_batch(workspace, api):
    _, work = workspace

    def parse(result, model):
        if model is questions.Solution and len(result.messages[0].parts) == 1:
            return model.model_validate(
                {"answer": answer("choice", "X"), "solution_md": "Sai."}
            )
        return response(model, result.ref, result.messages)

    api.parse_batch_result.side_effect = parse
    assert invoke("--lesson", REVIEW).exit_code == 0
    assert [call.args[0] for call in api.batch_submit.call_args_list] == [
        "question_extract",
        "question_solve",
        "question_solve",
    ]
    assert items(work, REVIEW)[0]["answer"]["value"] == "C"
    assert items(work, REVIEW)[0]["needs_verification"] is True


@pytest.mark.parametrize("sync", [False, True], ids=["batch", "sync"])
def test_numeric_solutions_keep_review_unit_done(workspace, api, sync):
    _, work = workspace
    stems = [
        "Chọn kết quả của $1+2$.",
        "Tính giá của hai loại hàng.",
        "Tìm vận tốc của hai xe.",
        "Tính số học sinh của hai lớp.",
        "Tính phần quãng đường còn lại.",
    ]
    blocks = [block(4, i, "exercise", stem) for i, stem in enumerate(stems, 1)]
    page(work, 4, blocks)
    tree_path = work / "structure/tree.json"
    tree = json.loads(tree_path.read_bytes())
    tree["chapters"][0]["lessons"][3]["sections"][0]["block_ids"] = [
        entry["id"] for entry in blocks
    ]
    write_json(tree_path, tree)

    def parse(model, ref, messages):
        if model is questions.Extraction:
            return model.model_validate(
                {
                    "items": [
                        candidate(4, 1, stems[0], question_type="mcq"),
                        *(candidate(4, i, stem) for i, stem in enumerate(stems[1:], 2)),
                    ]
                }
            )
        kind, value = {
            "Q001": ("choice", "C"),
            "Q002": ("expression", "$(12; 18)$"),
            "Q003": ("text", "Xe thứ nhất chạy 12 km/h, xe thứ hai chạy 18 km/h."),
            "Q004": ("numeric", "(30; 32)"),
            "Q005": ("numeric", "0,5"),
        }[ref.rsplit(".", 1)[1]]
        if sync and ref.endswith(".Q004") and len(messages[0].parts) == 2:
            return model.model_validate(
                {"answer": answer("numeric", "30"), "solution_md": " "}
            )
        return model.model_validate(
            {"answer": answer(kind, value), "solution_md": "Ta tính từng bước."}
        )

    api.parse.side_effect = lambda task, **kw: parse(
        kw["output_model"], kw["ref"], kw["messages"]
    )
    api.parse_batch_result.side_effect = lambda request, model: parse(
        model, request.ref, request.messages
    )
    args = ("--lesson", REVIEW, "--sync") if sync else ("--lesson", REVIEW)
    result = invoke(*args)
    assert result.exit_code == 0, (result.output, result.exception)
    assert (
        f"{REVIEW} | type [essay=2, mcq=1, numeric=1, short=1] | "
        "answer_source [ai_generated=4, none=1] | cảnh báo 3 | grading "
        "[auto=3 (60.0%), manual=2 (40.0%)]"
    ) in result.output
    rows = [QuestionItem.model_validate(row) for row in items(work, REVIEW)]
    assert [(row.type, row.answer.kind, row.answer_source) for row in rows] == [
        ("mcq", "choice", "ai_generated"),
        ("short", "expression", "ai_generated"),
        ("essay", "text", "ai_generated"),
        ("essay", "none", "none"),
        ("numeric", "numeric", "ai_generated"),
    ]
    assert all(row.needs_verification for row in rows)
    assert rows[3].answer.model_dump() == answer("none", None)
    assert rows[3].solution_md is None and rows[3].stem_md == stems[3]
    record = checkpoint(work).questions[REVIEW]
    assert record.steps == {"questions": "done"} and record.error is None
    assert [warning.question_id for warning in record.warnings] == [
        row.question_id for row in rows[1:4]
    ]
    assert "expression" in record.warnings[0].reason
    assert "text" in record.warnings[1].reason
    reason = "Cần đáp án và lời giải từng bước" if sync else "sai kiểu dữ liệu"
    assert reason in record.warnings[2].reason

    if sync:
        requests = [
            (call.kwargs["ref"], call.kwargs["messages"][0].parts)
            for call in api.parse.call_args_list
        ]
    else:
        requests = [
            (request.ref, request.messages[0].parts)
            for call in api.batch_submit.call_args_list
            for request in call.args[1]
        ]
    assert [ref for ref, parts in requests if len(parts) == 2] == [rows[3].question_id]
    assert sum(ref == rows[3].question_id for ref, _ in requests) == 2
    api.reset_mock()
    assert invoke(*args).exit_code == 0
    assert checkpoint(work).questions[REVIEW] == record
    assert not api.mock_calls


def test_extracts_book_solution_from_following_blocks(workspace, api):
    _, work = workspace
    blocks = [
        block(2, 1, "example", "Tính $2+3$.", "Ví dụ 1"),
        block(2, 2, "paragraph", "**Giải**\nTa cộng hai số."),
        block(2, 3, "formula", "$$2+3=5$$"),
        block(2, 4, "figure", ""),
        block(2, 5, "exercise", "Tính $3+4$."),
        block(2, 6, "paragraph", "Dữ kiện của bài tập."),
        block(2, 7, "example", "Tính $1+3$.", "Ví dụ 2"),
        block(2, 8, "paragraph", "**Giải:** Ta được $4$."),
        block(2, 9, "heading", "Mục tiếp theo"),
        block(2, 10, "paragraph", "Dẫn nhập cho mục tiếp theo."),
        block(2, 11, "example", "Tính $2+4$.", "Ví dụ 3"),
        block(2, 12, "paragraph", "Dữ kiện của ví dụ."),
        block(2, 13, "paragraph", "Giải\nĐoạn này xuất hiện muộn."),
    ]
    page(work, 2, blocks)
    tree_path = work / "structure/tree.json"
    tree = json.loads(tree_path.read_bytes())
    tree["chapters"][0]["lessons"][1]["sections"][0]["block_ids"] = [
        entry["id"] for entry in blocks
    ]
    write_json(tree_path, tree)
    first_solution = "Ta cộng hai số.\n\n$$2+3=5$$\n\nMột hình tròn"

    def parse(task, **kwargs):
        if task == "question_extract":
            rows = {
                row["block_id"]: row for row in tagged(kwargs["messages"], "blocks")
            }
            assert rows["p0002-b01"]["text_md"] == "Tính $2+3$."
            assert rows["p0002-b01"]["book_solution"] == first_solution
            assert rows["p0002-b07"]["book_solution"] == "Ta được $4$."
            assert rows["p0002-b11"]["book_solution"] is None
            assert (
                not {"p0002-b02", "p0002-b03", "p0002-b04", "p0002-b08"} & rows.keys()
            )
            return questions.Extraction.model_validate(
                {
                    "items": [
                        candidate(
                            2, 1, "Tính $2+3$.", book_answer=answer("numeric", "5")
                        ),
                        candidate(2, 5, "Tính $3+4$."),
                        candidate(
                            2, 7, "Tính $1+3$.", book_answer=answer("numeric", "4")
                        ),
                        candidate(2, 11, "Tính $2+4$."),
                    ]
                }
            )
        return response(kwargs["output_model"], kwargs["ref"], kwargs["messages"])

    api.parse.side_effect = parse
    result = invoke("--lesson", OTHER, "--sync")
    assert result.exit_code == 0, (result.output, result.exception)
    rows = items(work, OTHER)
    assert [row["answer_source"] for row in rows] == [
        "book_solution",
        "ai_generated",
        "book_solution",
        "ai_generated",
    ]
    assert rows[0]["solution_md"] == first_solution
    assert rows[2]["solution_md"] == "Ta được $4$."
    assert [call.kwargs["ref"] for call in api.parse.call_args_list[1:]] == [
        rows[1]["question_id"],
        rows[3]["question_id"],
    ]


def test_question_prompts_use_vietnamese_answer_conventions():
    prompts = files("lms.content").joinpath("prompts")
    extract = prompts.joinpath("question_extract_vi.md").read_text(encoding="utf-8")
    worksheet = prompts.joinpath("question_extract_worksheet_vi.md").read_text(
        encoding="utf-8"
    )
    solve = prompts.joinpath("question_solve_vi.md").read_text(encoding="utf-8")
    assert "Chỉ dùng numeric khi đáp án là đúng một số hữu hạn" in extract
    assert "một cặp nghiệm" in extract and "grading manual" in extract
    assert "Liệt kê các ước của 36" in worksheet and "grading: manual" in worksheet
    assert "dấu phẩy cho số thập phân" in solve
    assert "dấu chấm phẩy" in solve and "$(2; 1)$" in solve
    assert "$(x; y) = (-13; -5)$" in solve
    assert "answer.kind là expression cho nghiệm, cặp số" in solve
    assert "text cho kết luận bằng lời" in solve and "Hệ vô nghiệm" in solve


@pytest.mark.parametrize("sync", [True, False], ids=["sync", "batch"])
def test_pipeline_repairs_latex_before_grading_and_publishing(workspace, api, sync):
    _, work = workspace
    stem = "Viết phân số tối giản biểu diễn một nửa."
    page(work, 4, [block(4, 1, "exercise", stem)])
    broken = json.loads(
        r'"\frac{1}{2}\times 1\text{. }\theta\tan x\neq y\ne z\right) '
        r'\beta\bar{x}\begin{aligned}\u0007lpha\u000bec{x}\\end{aligned}"'
    )
    repaired = (
        r"\frac{1}{2}\times 1\text{. }\theta\tan x\neq y\ne z\right) "
        r"\beta\bar{x}\begin{aligned}\alpha\vec{x}\end{aligned}"
    )
    markdown = "Bước một.\r\n\tBước hai.\ne) Đối chiếu."

    def parse(model):
        if model is questions.Extraction:
            return model.model_validate(
                {"items": [candidate(4, 1, stem, question_type="short")]}
            )
        result = {"answer": answer("expression", "$\frac{1}{2}$")}
        if model is questions.Solution:
            result["solution_md"] = f"{markdown}\n${broken}$"
        return model.model_validate(result)

    api.parse.side_effect = lambda task, **kwargs: parse(kwargs["output_model"])
    api.parse_batch_result.side_effect = lambda request, model: parse(model)
    run(workspace, lesson_id=REVIEW, sync=sync, cross_check=True)

    row = items(work, REVIEW)[0]
    assert row["grading"] == "auto"
    assert row["answer"]["value"] == r"$\frac{1}{2}$"
    assert row["solution_md"] == f"{markdown}\n${repaired}$"
    (check,) = json.loads((work / "questions" / f"{REVIEW}.check.json").read_bytes())
    assert check["agree"] is True and check["method"] == "exact"
    assert check["second_answer"] == row["answer"]["value"]


@pytest.mark.parametrize("damaged_task", ["question_solve", "question_solve_check"])
def test_pipeline_flags_unrecoverable_latex(workspace, api, damaged_task):
    _, work = workspace
    stem = "Tìm số đo của góc vuông."
    page(work, 4, [block(4, 1, "exercise", stem)])

    def parse(task, *, output_model, **kwargs):
        if task == "question_extract":
            value = {"items": [candidate(4, 1, stem, question_type="short")]}
        else:
            value = {
                "answer": answer("expression", r"$90^\circ$"),
                "solution_md": "$3\x08and x=90^\\circ$"
                if task == damaged_task
                else r"$x=90^\circ$",
            }
        return output_model.model_validate(value)

    api.parse.side_effect = parse
    for attempt in range(2):
        if attempt:
            api.parse.reset_mock()
        result = run(workspace, lesson_id=REVIEW, sync=True, cross_check=True)
        assert [warning.reason for warning in result[REVIEW].warnings] == [
            "latex_unrecoverable"
        ]
        row = items(work, REVIEW)[0]
        assert row["needs_verification"] is True
        assert row["solution_md"] == (
            r"$3and x=90^\circ$"
            if damaged_task == "question_solve"
            else r"$x=90^\circ$"
        )
        (check,) = json.loads(
            (work / "questions" / f"{REVIEW}.check.json").read_bytes()
        )
        assert check["agree"] is None
    result = run(workspace, lesson_id=REVIEW, sync=True)
    assert [warning.reason for warning in result[REVIEW].warnings] == [
        "latex_unrecoverable"
    ]
    api.parse.assert_not_called()


@pytest.mark.parametrize(
    "outcome", ["agree", "disagree", "missing_reasoning", "solve_error", "judge_error"]
)
def test_manual_cross_check_compares_conclusions_and_retries_provider_errors(
    workspace, api, outcome
):
    _, work = workspace
    stem = "Giải thích cách tính diện tích hình chữ nhật dài 8 cm, rộng 3 cm."
    page(work, 4, [block(4, 1, "exercise", stem)])
    first = answer("text", "Diện tích là $24$ cm².")
    second = (
        answer("text", "Diện tích là $11$ cm².") if outcome == "disagree" else first
    )
    first_reasoning = "Nhân $8$ với $3$ để được diện tích."
    second_reasoning = (
        "Cộng $8$ với $3$." if outcome == "disagree" else "Cộng ba số $8$."
    )
    provider_down = True

    def parse(task, *, output_model, messages, effort, **kwargs):
        if task == "question_extract":
            result = {"items": [candidate(4, 1, stem, question_type="essay")]}
        elif task == "question_solve":
            result = {"answer": first, "solution_md": first_reasoning}
        elif task == "question_solve_check":
            assert tagged(messages, "question")["stem_md"] == stem
            assert "first_answer" not in messages[0].parts[0].text
            if outcome == "missing_reasoning":
                if len(messages[0].parts) == 1:
                    return output_model.model_validate({"answer": second})
                assert "Cần lập luận" in messages[0].parts[1].text
            else:
                assert len(messages[0].parts) == 1
            if outcome == "solve_error" and provider_down:
                raise llm.LLMConnectionError("offline")
            result = {"answer": second, "solution_md": second_reasoning}
        else:
            assert task == "answer_equivalence" and effort == "low"
            assert tagged(messages, "first_answer") == first
            assert tagged(messages, "second_answer") == second
            assert tagged(messages, "first_reasoning") == first_reasoning
            assert tagged(messages, "second_reasoning") == second_reasoning
            if outcome == "judge_error" and provider_down:
                raise llm.LLMConnectionError("offline")
            result = {"equivalent": outcome != "disagree", "reason": "So kết luận."}
        return output_model.model_validate(result)

    api.parse.side_effect = parse
    run(workspace, lesson_id=REVIEW, sync=True, cross_check=True)
    path = work / "questions" / f"{REVIEW}.check.json"
    check = json.loads(path.read_bytes())[0]
    assert check == {
        "question_id": f"{REVIEW}.Q001",
        "agree": {"agree": True, "disagree": False, "missing_reasoning": True}.get(
            outcome
        ),
        "second_answer": None if outcome == "solve_error" else second["value"],
        "method": None if outcome == "solve_error" else "llm",
    }
    assert items(work, REVIEW)[0]["needs_verification"] is True

    provider_down = False
    api.reset_mock()
    run(workspace, lesson_id=REVIEW, sync=True, cross_check=True)
    retry_tasks = {
        "solve_error": ["question_solve_check", "answer_equivalence"],
        "judge_error": ["answer_equivalence"],
    }
    assert [call.args[0] for call in api.parse.call_args_list] == retry_tasks.get(
        outcome, []
    )
    assert json.loads(path.read_bytes())[0]["agree"] is (outcome != "disagree")


def test_pipeline_checks_automatic_grading_against_stem_and_answer(workspace, api):
    _, work = workspace
    cases = [
        (
            "Viết bốn số nguyên lẻ liên tiếp lớn hơn 97.",
            "text",
            "99; 101; 103; 105",
            "essay",
        ),
        (
            "Tìm ba phân số có mẫu 20 nằm giữa $1/4$ và $1/2$.",
            "text",
            "6/20; 7/20; 8/20",
            "essay",
        ),
        ("Chứng minh tổng hai số lẻ là số chẵn.", "text", "Số chẵn", "essay"),
        ("Giải thích vì sao $2+2=4$.", "numeric", "4", "essay"),
        ("Liệt kê một số ứng dụng của tỉ lệ.", "text", "Bản đồ", "essay"),
        ("Chọn hai đáp án đúng.", "text", "A và B", "essay"),
        ("Vẽ một tam giác vuông.", "text", "Tam giác vuông", "essay"),
        ("Dựng hình theo các điều kiện đã cho.", "text", "Hình vuông", "essay"),
        (
            "Chọn cách chia tiền công và lập luận để bảo vệ cách chia.",
            "numeric",
            "4",
            "essay",
        ),
        (
            "Liệt kê các ước của 36.",
            "expression",
            r"$\{36;1;2;3;4;6;9;12;18\}$",
            "short",
        ),
        ("Sắp xếp $-1,5; 3; 2$ theo thứ tự giảm dần.", "text", "3; 2; -1,5", "short"),
        ("Giải hệ phương trình.", "expression", "$(2; 1)$", "short"),
        ("Rút gọn biểu thức.", "expression", "$2x+1$", "short"),
        ("Tính $2+2$.", "numeric", "4", "numeric"),
        ("Chọn kết quả của $1+2$.", "choice", "C", "mcq"),
        ("Tìm giá trị cần điền.", "text", "Có thể chọn 1 hoặc 2.", "essay"),
        ("Đề tình huống có nhiều cách thực hiện.", "numeric", "4", "essay"),
    ]
    blocks = [block(4, i, "exercise", stem) for i, (stem, *_) in enumerate(cases, 1)]
    page(work, 4, blocks)
    tree_path = work / "structure/tree.json"
    tree = json.loads(tree_path.read_bytes())
    tree["chapters"][0]["lessons"][3]["sections"][0]["block_ids"] = [
        entry["id"] for entry in blocks
    ]
    write_json(tree_path, tree)

    def parse(task, *, output_model, ref, **kwargs):
        if task == "question_extract":
            return output_model.model_validate(
                {
                    "items": [
                        candidate(
                            4, i, stem, question_type=question_type, grading=grading
                        )
                        for i, (stem, *_) in enumerate(cases, 1)
                        for question_type, grading in [
                            (
                                "mcq"
                                if i in {6, 15}
                                else "numeric"
                                if i in {10, 14}
                                else "short",
                                "manual" if i == 17 else "auto",
                            )
                        ]
                    ]
                }
            )
        _, kind, value, _ = cases[int(ref[-3:]) - 1]
        return output_model.model_validate(
            {"answer": answer(kind, value), "solution_md": "Lời giải tổng hợp."}
        )

    api.parse.side_effect = parse
    assert invoke("--lesson", REVIEW, "--sync").exit_code == 0
    rows = [QuestionItem.model_validate(row) for row in items(work, REVIEW)]
    assert [(row.type, row.grading) for row in rows] == [
        (expected, "manual" if expected == "essay" else "auto")
        for _, _, _, expected in cases
    ]
    assert rows[9].answer.kind == rows[10].answer.kind == "text"
    assert rows[9].answer.value == "1; 2; 3; 4; 6; 9; 12; 18; 36"
    assert rows[10].answer.value == "3; 2; -1,5"
    assert not rows[5].choices and "A." in rows[5].stem_md


@pytest.mark.parametrize("value", ["0,5", "-1,25", "0.5", "+1e-2"])
def test_numeric_answer_accepts_finite_numbers(value):
    assert Answer.model_validate(answer("numeric", value)).value == value


@pytest.mark.parametrize("value", ["x", "1,2,3", "NaN", "inf", "1e309", "2_000", None])
def test_numeric_answer_rejects_invalid_value(value):
    with pytest.raises(ValidationError):
        Answer.model_validate(answer("numeric", value))


@pytest.mark.parametrize(
    ("choices", "key"),
    [
        (CHOICES[:1], "A"),
        ([CHOICES[0], CHOICES[0]], "A"),
        (CHOICES, "A,B"),
        (CHOICES, "X"),
    ],
)
def test_question_schema_rejects_invalid_mcq(choices, key):
    with pytest.raises(ValidationError):
        QuestionItem.model_validate(
            {
                "question_id": f"{LESSON}.Q001",
                "group_id": None,
                "lesson_id": LESSON,
                "source": {
                    "kind": "exercise",
                    "page_no": 1,
                    "block_ids": ["p0001-b01"],
                    "label": None,
                },
                "type": "mcq",
                "stem_md": "Chọn một phương án.",
                "choices": choices,
                "answer": answer("choice", key),
                "solution_md": None,
                "answer_source": "book_answer_key",
                "needs_verification": False,
                "kc_codes": [],
                "difficulty": "easy",
                "figure_assets": [],
            }
        )


def test_resumes_solve_batch_and_cleanup(workspace, api):
    _, work = workspace
    get_results = api.batch_results.side_effect

    def pending(batch):
        if batch == "batch-2":
            raise llm.LLMBatchPending("waiting")
        return get_results(batch)

    api.batch_results.side_effect = pending
    with pytest.raises(questions.QuestionsError, match="Hết thời gian"):
        run(workspace, lesson_id=LESSON, timeout=0)
    saved = checkpoint(work).questions_batch
    assert saved.task == "question_solve" and not saved.results_saved
    assert not (work / "questions" / f"{LESSON}.json").exists()

    api.batch_results.side_effect = get_results
    api.batch_cleanup.side_effect = llm.LLMBatchError("cleanup interrupted")
    with pytest.raises(llm.LLMBatchError, match="interrupted"):
        run(workspace, lesson_id=LESSON, sync=True)
    assert checkpoint(work).questions_batch.results_saved

    api.batch_results.reset_mock()
    api.batch_cleanup.side_effect = None
    result = run(workspace, lesson_id=LESSON, sync=True)
    assert result[LESSON].steps["questions"] == "done"
    assert items(work, LESSON)[4]["needs_verification"] is True
    assert checkpoint(work).questions_batch is None
    api.batch_results.assert_not_called()
    api.parse.assert_not_called()
    assert api.batch_submit.call_count == 2


def test_partial_batch_failure_preserves_success_and_can_retry_sync(workspace, api):
    _, work = workspace
    parse_result = api.parse_batch_result.side_effect

    def one_failure(result, model):
        if result.ref == f"{PRACTICE}.Q001":
            raise llm.LLMBatchItemNotCompleted("expired")
        return parse_result(result, model)

    api.parse_batch_result.side_effect = one_failure
    result = invoke()
    assert result.exit_code == 1
    assert (
        "expired" in result.output
        and not (work / "questions" / f"{PRACTICE}.json").exists()
    )
    assert len(items(work, LESSON)) == 6
    assert checkpoint(work).questions[PRACTICE].steps["questions"] == "failed"

    assert invoke("--lesson", PRACTICE, "--sync").exit_code == 0
    assert len(items(work, PRACTICE)) == 2
    assert api.parse.call_count == 1
    assert api.parse.call_args.kwargs["ref"] == f"{PRACTICE}.Q001"


def test_changed_ocr_invalidates_extraction_without_reusing_old_batch(workspace, api):
    _, work = workspace
    get_results = api.batch_results.side_effect
    api.batch_results.side_effect = llm.LLMBatchPending("waiting")
    with pytest.raises(questions.QuestionsError):
        run(workspace, lesson_id=OTHER, timeout=0)
    path = work / "ocr/p0002.json"
    body = json.loads(path.read_bytes())
    body["blocks"][0]["text_md"] = "Tính số khác."
    write_json(path, body)

    api.batch_results.side_effect = get_results
    result = run(workspace, lesson_id=OTHER, sync=True)
    assert result[OTHER].steps["questions"] == "done"
    assert api.parse.call_args_list[0].args == ("question_extract",)
    assert (
        tagged(api.parse.call_args_list[0].kwargs["messages"], "blocks")[0]["text_md"]
        == "Tính số khác."
    )


def test_missing_ocr_fails_without_provider_call(workspace, api):
    _, work = workspace
    (work / "ocr/p0002.json").unlink()
    result = invoke("--lesson", OTHER)
    assert result.exit_code == 1 and "Thiếu OCR hợp lệ" in result.output
    assert not api.mock_calls
    assert checkpoint(work).questions[OTHER].steps["questions"] == "failed"


def test_unknown_lesson_fails(workspace, api):
    result = invoke("--lesson", f"{BOOK}.C1.L99")
    assert result.exit_code == 1 and "Không tìm thấy bài học" in result.output
    assert not api.mock_calls
