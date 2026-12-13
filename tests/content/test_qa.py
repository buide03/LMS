import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lms.content import cli, qa
from lms.content.books import load_book
from lms.content.manifest import Manifest, ManifestPage, read_manifest, write_manifest
from lms.content.pages import book_manifest_path, render_book
from lms.content.schemas import Block, PageBlocks

DIGEST = "a" * 64


def make_block(
    text: str,
    *,
    page_no: int = 1,
    index: int = 1,
    kind: str = "paragraph",
    confidence: str = "high",
) -> Block:
    return Block(
        id=f"p{page_no:04}-b{index:02}",
        kind=kind,
        heading_level=1 if kind == "heading" else None,
        label=None,
        text_md=text,
        alt_text="Hình minh họa" if kind == "figure" else None,
        bbox=[0.1, 0.1, 0.9, 0.9] if kind == "figure" else None,
        confidence=confidence,
    )


def make_page(
    blocks: list[Block], *, page_no: int = 1, page_type: str = "content"
) -> PageBlocks:
    return PageBlocks(
        page_no=page_no,
        page_type=page_type,
        printed_page_label=str(page_no),
        continues_from_previous=False,
        blocks=blocks,
        notes=None,
    )


def write_ocr(
    work_dir: Path,
    page: PageBlocks,
    *,
    source_sha256: str = DIGEST,
) -> Path:
    path = work_dir / "ocr" / f"p{page.page_no:04}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        **page.model_dump(),
        "source_sha256": source_sha256,
        "prompt_sha": DIGEST,
        "schema_sha": DIGEST,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class TestLatexParse:
    def test_accepts_textbook_latex_conventions(self) -> None:
        formula = (
            r"Xét $1{,}5 + \dfrac{1}{2} + \ + \widehat{ABC} = 90^\circ$ và "
            r"$$\begin{cases} x + y = 1 \\ x - y = 0 \end{cases}$$"
        )
        assert qa.latex_parse(1, make_block(formula)) == []

    def test_reports_broken_macro_or_environment(self) -> None:
        block = make_block(r"Tính $\dfrac{1}$ và $$\begin{cases} x = 1 \end{matrix}$$")
        findings = qa.latex_parse(1, block)
        assert [(item.check, item.severity, item.block_id) for item in findings] == [
            ("latex_parse", "error", "p0001-b01"),
            ("latex_parse", "error", "p0001-b01"),
        ]

    def test_handles_empty_span_and_escaped_dollars(self) -> None:
        assert (
            qa.latex_parse(1, make_block(r"Giá 5\$ và đoạn rỗng $$$$ vẫn qua.")) == []
        )

    def test_names_missing_environment_closer_in_error(self) -> None:
        block = make_block(
            "Lời dẫn dài. " * 12
            + r"Xét $$\begin{cases} x=1 \\ y=2$$. "
            + "Xem phần sau. " * 12
        )
        (finding,) = qa.latex_parse(1, block)
        assert (finding.check, finding.severity) == ("latex_parse", "error")
        message, excerpt = finding.message.split(" Trích đoạn ‹")
        assert r"thiếu \end{cases}" in message
        assert r"\begin{cases} x=1 \\ y=2" in excerpt
        assert excerpt.startswith("…") and excerpt.endswith("…›")
        assert len(excerpt.removesuffix("›")) <= 80


class TestDelimitersBalanced:
    def test_accepts_nested_brackets_and_display_math(self) -> None:
        text = r"Tính $[(a + b) - \{1{,}5\}]$ và $$f(x) = [x + (1 + 2)]$$."
        assert qa.delimiters_balanced(1, make_block(text)) == []

    @pytest.mark.parametrize(
        "text",
        [
            r"Thiếu ngoặc $\frac{1}{2$",
            "Ngoặc chéo $([)]$",
            "Lệch dấu đô la $x + 1$$",
            "Một dấu mở $$x + 1",
            "Ngoặc ở hai công thức $x($ và $y)$",
            r"Ngoặc thừa sau dấu xuống hàng $$x \\)$$",
        ],
    )
    def test_reports_unbalanced_brackets_or_dollars(self, text: str) -> None:
        findings = qa.delimiters_balanced(1, make_block(text))
        assert len(findings) == 1
        assert findings[0].check == "delimiters_balanced"
        assert findings[0].severity == "error"

    def test_ignores_escaped_delimiters(self) -> None:
        text = r"Ký hiệu \$ và $\left\{x\right\}$, $\left(x\right)$, $\left[y\right]$, $\}$, $$x\\$$."
        assert qa.delimiters_balanced(1, make_block(text)) == []


@pytest.mark.parametrize(
    "text",
    [
        "Cho $(u; v)$ thỏa mãn $2u + v = 7$.\na) Điền vào bảng.",
        "a) $7x-3y=1$; b) $6x+0y=-4$; c) $2x+y=8$.",
        "Ghi chú (bổ sung sau. 1) Đọc đề. i) Nêu nhận xét [nếu có.",
        r"Tập hợp $\{1;2\}$ có hai phần tử.",
    ],
)
def test_qa_accepts_prose_list_markers_and_valid_math(
    tmp_path: Path, text: str
) -> None:
    page = make_page([make_block(text, kind="exercise")])
    path = write_ocr(tmp_path, page)
    assert qa._check_page(path.parent, 1, DIGEST) == []


class TestBadChars:
    def test_accepts_vietnamese_tabs_and_newlines(self) -> None:
        assert qa.bad_chars(1, make_block("Bài 1.\tGiải phương trình\r\nx = 2.")) == []

    def test_reports_replacement_and_control_characters(self) -> None:
        findings = qa.bad_chars(1, make_block("Lỗi \ufffd và ký tự \x00\x1f"))
        assert len(findings) == 1
        assert findings[0].severity == "error"
        assert "U+0000" in findings[0].message
        assert "U+001F" in findings[0].message
        assert "U+FFFD" in findings[0].message

    def test_handles_empty_text_and_deduplicates_codes(self) -> None:
        assert qa.bad_chars(1, make_block("")) == []
        findings = qa.bad_chars(1, make_block("\ufffd\ufffd"))
        assert findings[0].message.count("U+FFFD") == 1


class TestLowConfidence:
    def test_accepts_high_and_medium_without_excess_unknown_markers(self) -> None:
        page = make_page(
            [
                make_block("Nội dung rõ ràng.", index=1, confidence="high"),
                make_block("Nội dung vừa phải.", index=2, confidence="medium"),
            ]
        )
        assert qa.low_confidence(page) == []

    def test_reports_low_block_and_page_ratio_over_two_percent(self) -> None:
        page = make_page(
            [
                make_block("Mờ [?]", index=1, confidence="low"),
                make_block("a" * 40, index=2, confidence="high"),
            ]
        )
        findings = qa.low_confidence(page)
        assert [(item.block_id, item.severity) for item in findings] == [
            ("p0001-b01", "warn"),
            (None, "warn"),
        ]

    def test_two_percent_boundary_is_strict(self) -> None:
        at_limit = make_page([make_block("[?]" + "a" * 47)])
        over_limit = make_page([make_block("[?]" + "a" * 46)])
        assert qa.low_confidence(at_limit) == []
        assert len(qa.low_confidence(over_limit)) == 1


class TestEmptyContentPage:
    def test_accepts_content_page_with_block(self) -> None:
        assert qa.empty_content_page(make_page([make_block("Có chữ")])) == []

    def test_reports_content_page_without_blocks(self) -> None:
        findings = qa.empty_content_page(make_page([], page_type="content"))
        assert len(findings) == 1
        assert findings[0].block_id is None
        assert findings[0].severity == "error"

    def test_ignores_empty_non_content_page(self) -> None:
        assert qa.empty_content_page(make_page([], page_type="blank")) == []


class TestFigureIssues:
    def test_skips_when_sidecar_is_absent(self) -> None:
        assert qa.figure_issues(1, None) == []

    def test_converts_sidecar_issues_to_findings(self) -> None:
        sidecar = qa.FigureSidecar(
            issues=[
                qa.FigureIssue(
                    block_id="p0001-b02",
                    code="small_bbox",
                    message="Diện tích vùng hình nhỏ hơn 0.5% trang.",
                )
            ]
        )
        findings = qa.figure_issues(1, sidecar)
        assert len(findings) == 1
        assert findings[0].block_id == "p0001-b02"
        assert findings[0].check == "figure_issues"
        assert findings[0].severity == "warn"

    def test_accepts_empty_sidecar_issue_list(self) -> None:
        assert qa.figure_issues(1, qa.FigureSidecar(issues=[])) == []


class TestMathSignal:
    def test_accepts_target_block_when_math_is_wrapped(self) -> None:
        block = make_block("Bài 1. Giải $x + 1 = 2$.", kind="exercise")
        assert qa.math_signal(1, block) == []

    @pytest.mark.parametrize("kind", ["exercise", "example", "practice"])
    def test_warns_when_target_block_has_plain_expression(self, kind: str) -> None:
        findings = qa.math_signal(1, make_block("Tính x + y = 3.", kind=kind))
        assert len(findings) == 1
        assert findings[0].check == "math_signal"
        assert findings[0].severity == "warn"

    @pytest.mark.parametrize(
        "text",
        [
            "1.10.",
            "a)",
            "Bài 3",
            "Đo 36 đơn vị.",
            "Tăng 15%.",
            "Cân 2 tấn.",
            "Tính x +",
        ],
    )
    def test_ignores_labels_units_and_lone_operators(self, text: str) -> None:
        assert qa.math_signal(1, make_block(text, kind="exercise")) == []

    @pytest.mark.parametrize("expression", ["x + 2 = 5", "3x", "2y"])
    def test_finds_unwrapped_expression_even_with_wrapped_math(
        self, expression: str
    ) -> None:
        block = make_block(
            f"Cho $u = 7$, xét {expression} rồi so với $$v = 9$$.", kind="exercise"
        )
        (finding,) = qa.math_signal(1, block)
        assert expression in finding.message.split(" Trích đoạn ‹")[1]

    def test_does_not_treat_unclosed_math_as_prose(self) -> None:
        block = make_block("Xét $x + 2 = 5.", kind="exercise")
        assert qa.math_signal(1, block) == []

    def test_finds_expression_before_unclosed_math(self) -> None:
        block = make_block("Xét 3x rồi so với $y + 2 = 5.", kind="exercise")
        assert len(qa.math_signal(1, block)) == 1

    def test_ignores_non_target_kinds_and_empty_dollar_pairs(self) -> None:
        assert qa.math_signal(1, make_block("Chương 1: a > b", kind="paragraph")) == []
        empty_math = make_block("Bài 1. $$ $$ a < b", kind="exercise")
        assert len(qa.math_signal(1, empty_math)) == 1


class TestLatexSuspicious:
    def test_accepts_vietnamese_inside_text_command(self) -> None:
        block = make_block(r"Ta có $x > 0 \text{ với mọi số thực } x$.")
        assert qa.latex_suspicious(1, block) == []

    def test_warns_on_vietnamese_outside_text_command(self) -> None:
        block = make_block(r"Ta có $với \text{ mọi } x > 0$ và $\text{chưa đóng + đ$.")
        findings = qa.latex_suspicious(1, block)
        assert len(findings) == 2
        assert all(item.severity == "warn" for item in findings)

    def test_handles_nested_braces_and_decomposed_unicode(self) -> None:
        nested = make_block(r"$\text{nếu {đúng} thì } x > 0$")
        decomposed = make_block("$" + "a\u0301" + " + 1$")
        assert qa.latex_suspicious(1, nested) == []
        assert len(qa.latex_suspicious(1, decomposed)) == 1


def test_qa_cli_sorts_report_updates_manifest_and_shows_status(
    data_root: Path, catalog_entry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    book_id = catalog_entry["book_id"]
    render_book(load_book(data_root, book_id), data_root)
    manifest_path = book_manifest_path(data_root, book_id)
    manifest = read_manifest(manifest_path, book_id)
    assert manifest is not None
    for page in manifest.pages:
        assert page.steps["qa"] == "pending"
        page.steps["ocr"] = "done"
    write_manifest(manifest_path, manifest)

    work_dir = manifest_path.parent
    write_ocr(
        work_dir,
        make_page(
            [make_block("Bài 1. Tính x + 1 = 2.", page_no=1, kind="exercise")],
            page_no=1,
        ),
        source_sha256=manifest.pages[0].llm_sha256,
    )
    write_ocr(
        work_dir,
        make_page([], page_no=2, page_type="content"),
        source_sha256=manifest.pages[1].llm_sha256,
    )
    (work_dir / "ocr" / "p0002.assets.json").write_text(
        json.dumps(
            {
                "issues": [
                    {
                        "block_id": "p0002-b01",
                        "code": "invalid_bbox",
                        "message": "Ngoài phạm vi trang.",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    write_ocr(
        work_dir,
        make_page([make_block(r"Đặt $x = 1{,}5$.", page_no=3)], page_no=3),
        source_sha256=manifest.pages[2].llm_sha256,
    )

    result = CliRunner().invoke(cli.app, ["qa", "--book", book_id])
    assert result.exit_code == 0, result.exception
    assert f"QA sách {book_id}: đã kiểm tra 3 trang." in result.stdout
    assert result.stdout.splitlines()[1:] == [
        "Trang 2: điểm 5, 1 lỗi, 1 cảnh báo.",
        "Trang 1: điểm 2, 0 lỗi, 1 cảnh báo.",
    ]

    report = json.loads((work_dir / "qa" / "report.json").read_text(encoding="utf-8"))
    assert [item["page_no"] for item in report] == [2, 2, 1]
    assert "Trích đoạn ‹Bài 1. Tính x + 1 = 2.›" in report[2]["message"]
    saved = read_manifest(manifest_path, book_id)
    assert saved is not None
    assert [page.steps["qa"] for page in saved.pages] == ["done", "done", "done"]

    monkeypatch.setattr(cli, "ocr_cost", lambda book: 0)
    status = CliRunner().invoke(cli.app, ["status", "--book", book_id])
    assert status.exit_code == 0, status.exception
    assert "QA: 1 trang có lỗi, 2 trang có cảnh báo." in status.stdout


def test_run_qa_marks_corrupt_ocr_page_failed_and_keeps_valid_results(
    data_root: Path, catalog_entry: dict
) -> None:
    book_id = catalog_entry["book_id"]
    path = book_manifest_path(data_root, book_id)
    write_manifest(
        path,
        Manifest(
            book_id=book_id,
            page_count=3,
            source_sha256=DIGEST,
            pages=[
                ManifestPage(
                    page_no=1,
                    file="pages/p0001.png",
                    sha256=DIGEST,
                    width=10,
                    height=10,
                    source_sha256=DIGEST,
                    llm_sha256=DIGEST,
                    steps={"ocr": "done", "qa": "pending"},
                ),
                ManifestPage(
                    page_no=2,
                    file="pages/p0002.png",
                    sha256=DIGEST,
                    width=10,
                    height=10,
                    source_sha256=DIGEST,
                    llm_sha256=DIGEST,
                    steps={"ocr": "done", "qa": "pending"},
                ),
                ManifestPage(
                    page_no=3,
                    file="pages/p0003.png",
                    sha256=DIGEST,
                    width=10,
                    height=10,
                    source_sha256=DIGEST,
                    llm_sha256=DIGEST,
                    steps={"ocr": "pending", "qa": "done"},
                ),
            ],
        ),
    )
    write_ocr(path.parent, make_page([], page_no=1, page_type="content"))
    result = CliRunner().invoke(cli.app, ["qa", "--book", book_id])
    assert result.exit_code == 1
    assert "Trang 2:" in result.stderr

    saved = read_manifest(path, book_id)
    assert saved is not None
    assert [page.steps["qa"] for page in saved.pages] == ["done", "failed", "pending"]
    report = json.loads(
        (path.parent / "qa" / "report.json").read_text(encoding="utf-8")
    )
    assert [item["page_no"] for item in report] == [1]


def test_qa_reports_bad_chars_in_question_and_kc_json(data_root, catalog_entry):
    book_id = catalog_entry["book_id"]
    path = book_manifest_path(data_root, book_id)
    write_manifest(path, Manifest(book_id=book_id, page_count=1))
    artifacts = {
        "questions/lesson.json": [{"solution_md": "Tính $\frac{1}{2}\times 4$."}],
        "questions/lesson.check.json": [{"second_answer": "$x\neq y\right)$"}],
        "kc/lesson.json": {"kcs": [{"common_mistakes": ["Bỏ dấu $\beta$."]}]},
        "kc/clean.json": {"description": r"$\frac{1}{2}$" + "\r\n\tGhi chú."},
    }
    for name, value in artifacts.items():
        target = path.parent / name
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(value), encoding="utf-8")
    (path.parent / "kc" / "invalid.json").write_text("{", encoding="utf-8")

    result = CliRunner().invoke(cli.app, ["qa", "--book", book_id])
    assert result.exit_code == 0, result.output
    report = qa.read_qa_report(path.parent)
    by_file = {item.artifact: item for item in report}
    for name, location, codes in (
        ("questions/lesson.json", "$[0].solution_md", ("U+0009", "U+000C")),
        ("questions/lesson.check.json", "$[0].second_answer", ("U+000A", "U+000D")),
        ("kc/lesson.json", "$.kcs[0].common_mistakes[0]", ("U+0008",)),
    ):
        finding = by_file[name]
        assert finding.check == "bad_chars" and finding.severity == "error"
        assert finding.message.startswith(location)
        assert all(code in finding.message for code in codes)
        assert f"{name} · bad_chars" in result.stdout
    assert "kc/clean.json" not in by_file
    assert by_file["kc/invalid.json"].check == "invalid_json"
    assert qa.summarize(report) == []


def test_qa_error_branches_and_tie_breaking(
    data_root: Path, catalog_entry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    book_id = catalog_entry["book_id"]
    unrendered = CliRunner().invoke(cli.app, ["qa", "--book", book_id])
    assert unrendered.exit_code == 1
    assert f"lms-content pages --book {book_id}" in unrendered.stderr

    summaries = qa.summarize(
        [
            qa.Finding(
                page_no=4,
                block_id=None,
                check="low_confidence",
                severity="warn",
                message="cảnh báo",
            ),
            qa.Finding(
                page_no=2,
                block_id=None,
                check="low_confidence",
                severity="info",
                message="thông tin 1",
            ),
            qa.Finding(
                page_no=2,
                block_id=None,
                check="low_confidence",
                severity="info",
                message="thông tin 2",
            ),
        ]
    )
    assert [(item.page_no, item.score) for item in summaries] == [(2, 2), (4, 2)]

    path = book_manifest_path(data_root, book_id)
    legacy = ManifestPage(
        page_no=1,
        file="pages/p0001.png",
        sha256=DIGEST,
        width=10,
        height=10,
        source_sha256=DIGEST,
        llm_sha256=DIGEST,
        steps={"ocr": "done"},
    )
    assert legacy.steps["qa"] == "pending"
    write_manifest(
        path,
        Manifest(book_id=book_id, page_count=1, source_sha256=DIGEST, pages=[legacy]),
    )
    write_ocr(
        path.parent,
        make_page([make_block("Nội dung ổn.")], page_no=1),
        source_sha256="b" * 64,
    )
    mismatch = qa.run_qa(book_id, data_root)
    assert mismatch.checked_pages == 0
    assert 1 in mismatch.failures

    write_ocr(path.parent, make_page([make_block("Nội dung ổn.")], page_no=1))
    (path.parent / "ocr" / "p0001.assets.json").write_text("{bad", encoding="utf-8")
    bad_sidecar = qa.run_qa(book_id, data_root)
    assert 1 in bad_sidecar.failures

    (path.parent / "ocr" / "p0001.assets.json").unlink()
    assert qa.run_qa(book_id, data_root).failures == {}
    (path.parent / "qa" / "report.json").write_text("invalid", encoding="utf-8")
    monkeypatch.setattr(cli, "ocr_cost", lambda book: 0)
    status = CliRunner().invoke(cli.app, ["status", "--book", book_id])
    assert status.exit_code == 0
    assert "Báo cáo QA không đọc được" in status.stdout

    original_write = qa.write_atomic

    def fail_report(target: Path, contents: bytes) -> None:
        if target.name == "report.json":
            raise OSError("synthetic report write failure")
        original_write(target, contents)

    monkeypatch.setattr(qa, "write_atomic", fail_report)
    failed_report = CliRunner().invoke(cli.app, ["qa", "--book", book_id])
    assert failed_report.exit_code == 1
    assert "Không thể đọc hoặc ghi dữ liệu QA" in failed_report.stderr
    saved = read_manifest(path, book_id)
    assert saved is not None
    assert saved.pages[0].steps["qa"] == "failed"
