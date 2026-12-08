import json
import unicodedata
from hashlib import sha256
from pathlib import Path

import pytest

from evals.content.ocr_eval import (
    CER_THRESHOLD,
    FORMULA_ACCURACY_THRESHOLD,
    HEADING_LABEL_ACCURACY_THRESHOLD,
    MAX_WORST_ERRORS,
    compute_cer,
    extract_formulas,
    extract_gold_headings_and_labels,
    extract_gold_subheadings,
    extract_ocr_headings_and_labels,
    extract_ocr_subheadings,
    format_report,
    lcs_align,
    levenshtein_distance,
    normalize_latex,
    normalize_text_for_cer,
    normalize_vietnamese_tones,
    parse_gold_markdown,
    run_ocr_eval,
)
from lms.content.ocr import OCRArtifact
from lms.content.schemas import Block, PageBlocks


def _digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _make_block(
    page_no: int,
    idx: int,
    *,
    kind: str = "paragraph",
    heading_level: int | None = None,
    label: str | None = None,
    text_md: str = "",
    alt_text: str | None = None,
    bbox: list[float] | None = None,
) -> Block:
    return Block(
        id=f"p{page_no:04}-b{idx:02}",
        kind=kind,  # type: ignore[arg-type]
        heading_level=heading_level,  # type: ignore[arg-type]
        label=label,
        text_md=text_md,
        alt_text=alt_text,
        bbox=bbox,
        confidence="high",
    )


def _write_ocr_artifact(
    data_dir: Path,
    book_id: str,
    page_no: int,
    blocks: list[Block],
    *,
    as_artifact: bool = True,
) -> Path:
    ocr_dir = data_dir / "work" / book_id / "ocr"
    ocr_dir.mkdir(parents=True, exist_ok=True)
    path = ocr_dir / f"p{page_no:04}.json"
    if as_artifact:
        model: PageBlocks = OCRArtifact(
            page_no=page_no,
            page_type="content",
            printed_page_label=str(page_no),
            continues_from_previous=False,
            blocks=blocks,
            notes=None,
            source_sha256=_digest(f"src-{page_no}"),
            prompt_sha=_digest("prompt"),
            schema_sha=_digest("schema"),
        )
    else:
        model = PageBlocks(
            page_no=page_no,
            page_type="content",
            printed_page_label=str(page_no),
            continues_from_previous=False,
            blocks=blocks,
            notes=None,
        )
    path.write_text(model.model_dump_json(indent=2), encoding="utf-8")
    return path


def _write_gold_page(
    data_dir: Path,
    book_id: str,
    page_no: int,
    body: str,
    *,
    status: str = "verified",
) -> Path:
    gold_dir = data_dir / "eval" / "ocr_gold" / book_id
    gold_dir.mkdir(parents=True, exist_ok=True)
    path = gold_dir / f"p{page_no:04}.md"
    content = (
        "---\n"
        f"book_id: {book_id}\n"
        f"page_no: {page_no}\n"
        f"printed_page: {page_no}\n"
        f"status: {status}\n"
        "verified_by: gv_test\n"
        "verified_at: 2026-12-08\n"
        "verified_note: null\n"
        "---\n\n"
        f"{body}\n"
    )
    path.write_text(content, encoding="utf-8")
    return path


def test_levenshtein_and_cer_hand_examples() -> None:
    assert levenshtein_distance("", "") == 0
    assert levenshtein_distance("abc", "abc") == 0
    assert levenshtein_distance("kitten", "sitting") == 3
    assert levenshtein_distance("phương trình", "phương trinh") == 1

    cer_identical, edits_0, ref_0 = compute_cer("toán", "toán")
    assert (cer_identical, edits_0, ref_0) == (0.0, 0, 4)

    cer_empty, edits_e, ref_e = compute_cer("", "abc")
    assert (cer_empty, edits_e, ref_e) == (1.0, 3, 0)

    cer_empty_both, edits_eb, ref_eb = compute_cer("", "")
    assert (cer_empty_both, edits_eb, ref_eb) == (0.0, 0, 0)

    cer_val, edits, ref_len = compute_cer("abcdef", "abxdef")
    assert edits == 1
    assert ref_len == 6
    assert cer_val == pytest.approx(1 / 6)


def test_normalize_text_for_cer_strips_markdown_images_math_and_normalizes_nfc() -> (
    None
):
    nfd_word = unicodedata.normalize("NFD", "Phương trình")
    raw = (
        "---\n"
        "book_id: demo\n"
        "page_no: 1\n"
        "status: verified\n"
        "---\n"
        f"# {nfd_word}\n"
        "> **HĐ1** Tính $x + 1$ và $$\\frac{1}{2}$$.\n"
        "![Hình: đồ thị $y=x$]()\n"
        "- Ý một\n"
        "-3 là số âm\n"
        "| Cột 1 | Cột 2 |\n"
        "| --- | --- |\n"
        "| A | B |\n"
    )
    normalized = normalize_text_for_cer(raw)
    assert normalized == "Tính và . Ý một -3 là số âm Cột 1 Cột 2 A B"


def test_extract_and_normalize_latex_hand_examples() -> None:
    md = (
        "---\nbook_id: demo\npage_no: 1\nstatus: verified\n---\n"
        "![Hình: $ignored$]()\n"
        "Giá 5\\$ và biểu thức $\\left( \\dfrac{3{,}5 + \\text{x}}{2} \\right) \\quad \\text{cm}$ "
        "với\n"
        "$$\n\\tfrac{a}{b} \\, \\; \\qquad \\leftarrow \\Rightarrow \\text{ hoặc }\n$$"
    )
    formulas = extract_formulas(md)
    assert len(formulas) == 2
    assert normalize_latex(formulas[0]) == r"(\frac{3,5+x}{2})cm"
    assert normalize_latex(formulas[1]) == r"\frac{a}{b}\leftarrow\Rightarrowhoặc"
    assert normalize_latex(r"\left[ x + \right] \ ") == "[x+]"


def test_headings_and_labels_matching_case_insensitive_and_ordered() -> None:
    gold_md = (
        "# Chương I. Căn thức\n"
        "## Bài 1. Căn bậc hai\n"
        "### 1. Khái niệm\n"
        "#### Tiểu mục a\n"
        "> **HĐ1** Khám phá\n"
        "**Ví dụ 1** Giải mẫu\n"
        "**Luyện tập 1** Làm bài\n"
        "**1.1.** Bài tập\n"
    )
    ocr_page = PageBlocks(
        page_no=1,
        page_type="content",
        printed_page_label="1",
        continues_from_previous=False,
        blocks=[
            _make_block(
                1, 1, kind="heading", heading_level=1, text_md="CHƯƠNG I. CĂN THỨC"
            ),
            _make_block(
                1,
                2,
                kind="heading",
                heading_level=2,
                label="Bài 1",
                text_md="BÀI 1. CĂN BẬC HAI",
            ),
            _make_block(1, 3, kind="heading", heading_level=3, text_md="1. KHÁI NIỆM"),
            _make_block(1, 4, kind="heading", heading_level=4, text_md="Tiểu mục a"),
            _make_block(1, 5, kind="activity", label="HĐ1", text_md="**HĐ1** Khám phá"),
            _make_block(
                1, 6, kind="example", label="Ví dụ 1", text_md="**Ví dụ 1** Giải mẫu"
            ),
            _make_block(
                1,
                7,
                kind="practice",
                label="Luyện tập 1",
                text_md="**Luyện tập 1** Làm bài",
            ),
            _make_block(1, 8, kind="exercise", label="1.1", text_md="**1.1.** Bài tập"),
            _make_block(
                1,
                9,
                kind="figure",
                text_md="",
                alt_text="Hình vẽ",
                bbox=[0.1, 0.1, 0.5, 0.5],
            ),
        ],
        notes=None,
    )
    gold_items = extract_gold_headings_and_labels(gold_md)
    ocr_items = extract_ocr_headings_and_labels(ocr_page)
    matched, mismatches = lcs_align(gold_items, ocr_items)
    assert matched == len(gold_items) == len(ocr_items) == 7
    assert mismatches == []

    gold_sub = extract_gold_subheadings(gold_md)
    ocr_sub = extract_ocr_subheadings(ocr_page)
    sub_matched, sub_mismatches = lcs_align(gold_sub, ocr_sub)
    assert sub_matched == len(gold_sub) == len(ocr_sub) == 1
    assert sub_mismatches == []


def test_parse_gold_markdown_invalid_yaml_raises() -> None:
    with pytest.raises(TypeError, match="mapping"):
        parse_gold_markdown("---\n- item1\n---\nBody")


def test_run_ocr_eval_skips_draft_and_passes_verified(tmp_path: Path) -> None:
    book_id = "toan9-syn"
    _write_gold_page(
        tmp_path,
        book_id,
        1,
        "# CHƯƠNG I\n**HĐ1** Tính $\\dfrac{1}{2} + \\left( x \\right)$.\n![Hình: tam giác]()",
        status="verified",
    )
    _write_gold_page(
        tmp_path, book_id, 2, "# Trang nháp\nNội dung chưa duyệt", status="draft"
    )

    _write_ocr_artifact(
        tmp_path,
        book_id,
        1,
        [
            _make_block(1, 1, kind="heading", heading_level=1, text_md="CHƯƠNG I"),
            _make_block(
                1,
                2,
                kind="activity",
                label="HĐ1",
                text_md="**HĐ1** Tính $\\frac{1}{2} + (x)$.",
            ),
            _make_block(
                1,
                3,
                kind="figure",
                text_md="Chữ trong hình cần bỏ qua",
                alt_text="tam giác",
                bbox=[0.1, 0.2, 0.8, 0.9],
            ),
        ],
    )

    results_dir = tmp_path / "results"
    with pytest.warns(UserWarning, match="draft"):
        report = run_ocr_eval(tmp_path, results_dir=results_dir)

    assert report.status == "passed"
    assert report.pages_evaluated == 1
    assert len(report.skipped_draft_paths) == 1
    assert report.cer == 0.0
    assert report.formula_accuracy == 1.0
    assert report.heading_label_accuracy == 1.0
    assert report.result_path is not None
    saved = json.loads(Path(report.result_path).read_text(encoding="utf-8"))
    assert saved["status"] == "passed"
    assert saved["metrics"]["cer"]["threshold"] == CER_THRESHOLD


def test_run_ocr_eval_fails_thresholds_and_caps_worst_errors(tmp_path: Path) -> None:
    book_id = "toan9-syn"
    for page_no in range(1, 13):
        _write_gold_page(
            tmp_path,
            book_id,
            page_no,
            f"## Bài {page_no}\n**Ví dụ {page_no}** Văn bản chuẩn của trang {page_no} với $x={page_no}$.",
            status="verified",
        )
        if page_no == 12:
            continue  # missing OCR for page 12
        _write_ocr_artifact(
            tmp_path,
            book_id,
            page_no,
            [
                _make_block(
                    page_no,
                    1,
                    kind="heading",
                    heading_level=3,
                    text_md=f"Bài {page_no}",
                ),
                _make_block(
                    page_no,
                    2,
                    kind="example",
                    label=f"Ví dụ {page_no}",
                    text_md=f"Văn bản sai hoàn toàn ở trang {page_no} với $x={page_no + 1}$.",
                ),
            ],
            as_artifact=(page_no % 2 == 0),
        )

    with pytest.MonkeyPatch.context():
        report = run_ocr_eval(tmp_path, results_dir=tmp_path / "results")

    assert report.status == "failed"
    assert report.cer > CER_THRESHOLD
    assert not report.cer_passed
    assert not report.formula_passed
    assert not report.heading_label_passed
    assert report.missing_ocr_pages == 1
    assert len(report.worst_errors) == MAX_WORST_ERRORS
    assert report.worst_errors[0].kind == "missing_ocr"
    rendered = format_report(report)
    assert "KHÔNG ĐẠT" in rendered
    assert "Top 10 lỗi tệ nhất" in rendered


def test_lcs_align_handles_insertions_deletions_and_substitutions() -> None:
    matched, mismatches = lcs_align(["a", "b", "c", "d"], ["a", "x", "c", "e", "f"])
    assert matched == 2
    assert mismatches == [("b", "x"), ("d", "e"), (None, "f")]


def test_discover_gold_pages_raises_when_missing_frontmatter(tmp_path: Path) -> None:
    gold_dir = tmp_path / "eval" / "ocr_gold" / "toan9-syn"
    gold_dir.mkdir(parents=True)
    (gold_dir / "p0001.md").write_text("# Không có frontmatter\n", encoding="utf-8")

    with pytest.raises(ValueError, match="frontmatter"):
        run_ocr_eval(tmp_path, results_dir=tmp_path / "results")


def test_long_page_diff_snippet_and_report_formatting(tmp_path: Path) -> None:
    book_id = "toan9-syn"
    prefix = "Đây là phần mở đầu rất dài giống nhau hoàn toàn trên cả hai bản. "
    suffix = " Đây là phần kết thúc rất dài giống nhau hoàn toàn trên cả hai bản."
    _write_gold_page(
        tmp_path,
        book_id,
        1,
        f"{prefix}Từ chuẩn đúng{suffix}",
        status="verified",
    )
    _write_ocr_artifact(
        tmp_path,
        book_id,
        1,
        [
            _make_block(
                1,
                1,
                kind="paragraph",
                text_md=f"{prefix}Từ sai khác hẳn{suffix}",
            )
        ],
    )
    report = run_ocr_eval(tmp_path, book_id=book_id, results_dir=tmp_path / "results")
    assert report.status == "failed"
    assert report.worst_errors[0].gold.startswith("…")
    assert report.worst_errors[0].gold.endswith("…")
    assert "CER theo trang:" in format_report(report)


def test_normalize_latex_preserves_cases_linebreak_and_equivalences() -> None:
    cases_gold = r"\begin{cases} a = 1; \\ b = 2. \end{cases}"
    cases_ocr = r"\begin{cases}a=1 \\ b=2\end{cases}."
    assert normalize_latex(cases_gold) == r"\begin{cases}a=1\\b=2\end{cases}"
    assert normalize_latex(cases_ocr) == r"\begin{cases}a=1\\b=2\end{cases}"

    assert normalize_latex(r"x \ne 0, y \le 1, z \ge 2;") == r"x\neq0,y\leq1,z\geq2"
    assert normalize_latex(r"x \neq 0, y \leq 1, z \geq 2") == r"x\neq0,y\leq1,z\geq2"
    assert (
        normalize_latex(r"2 \cdot x \cdot \mathrm{cm} + \text{m},")
        == r"2\cdotx\cdotcm+m"
    )
    assert normalize_latex(r"\displaystyle \frac{1}{2} \, \; \ ") == r"\frac{1}{2}"
    assert normalize_latex(r"1 + 2 + ...") == r"1+2+..."

    md_with_backslash_before_dollar = "$$a=1\\\\$$"
    assert extract_formulas(md_with_backslash_before_dollar) == [r"a=1\\"]


def test_formula_matching_is_ordered_and_reports_aligned_mismatches(
    tmp_path: Path,
) -> None:
    book_id = "toan9-syn"
    # Swapped formulas: set matching would say 2/2, ordered LCS must say 1/3
    _write_gold_page(
        tmp_path,
        book_id,
        1,
        "Tính $a=1$, $b=2$ và $c=3$.",
        status="verified",
    )
    _write_ocr_artifact(
        tmp_path,
        book_id,
        1,
        [
            _make_block(
                1,
                1,
                kind="paragraph",
                text_md="Tính $b=2$, $a=1$ và $c=99$.",
            )
        ],
    )
    report = run_ocr_eval(tmp_path, results_dir=tmp_path / "results")
    assert report.formula_matched == 1
    assert report.formula_total == 3

    # Aligned mismatch pair between matching anchors must pair aligned items, not nearest
    _write_gold_page(
        tmp_path,
        book_id,
        2,
        "So $x=1$, $y=2$, $z=3$.",
        status="verified",
    )
    _write_ocr_artifact(
        tmp_path,
        book_id,
        2,
        [
            _make_block(
                2,
                1,
                kind="paragraph",
                text_md="So $x=1$, $w=999$, $z=3$.",
            )
        ],
    )
    report2 = run_ocr_eval(tmp_path, results_dir=tmp_path / "results2")
    formula_errs = [
        e for e in report2.worst_errors if e.kind == "formula" and e.page_no == 2
    ]
    assert len(formula_errs) == 1
    assert formula_errs[0].gold == "y=2"
    assert formula_errs[0].ocr == "w=999"


def test_heading_prefix_stripping_and_level4_advisory_submetric(tmp_path: Path) -> None:
    book_id = "toan9-syn"
    _write_gold_page(
        tmp_path,
        book_id,
        1,
        (
            "# Chương I. Căn thức\n"
            "## Bài 1. Phương trình\n"
            "### 1. Khái niệm\n"
            "### A. Kiến thức cần nhớ\n"
            "#### Tiểu mục kính lúp\n"
            "**Ví dụ 1.** Nội dung ví dụ.\n"
            "**1.10.** Bài tập mẫu.\n"
        ),
        status="verified",
    )
    _write_ocr_artifact(
        tmp_path,
        book_id,
        1,
        [
            _make_block(
                1,
                1,
                kind="heading",
                heading_level=1,
                label="Chương I",
                text_md="Căn thức",
            ),
            _make_block(
                1,
                2,
                kind="heading",
                heading_level=2,
                label="Bài 1",
                text_md="Phương trình",
            ),
            _make_block(
                1, 3, kind="heading", heading_level=3, label="1.", text_md="Khái niệm"
            ),
            _make_block(
                1,
                4,
                kind="heading",
                heading_level=3,
                label="A",
                text_md="Kiến thức cần nhớ",
            ),
            # OCR merged #### into paragraph instead of heading_level=4
            _make_block(1, 5, kind="paragraph", text_md="Tiểu mục kính lúp"),
            _make_block(
                1, 6, kind="example", label="Ví dụ 1", text_md="Nội dung ví dụ."
            ),
            _make_block(1, 7, kind="exercise", label="1.10", text_md="Bài tập mẫu."),
        ],
    )

    report = run_ocr_eval(tmp_path, results_dir=tmp_path / "results")
    assert report.heading_label_accuracy == 1.0
    assert report.heading_label_matched == 6
    assert report.heading_label_total == 6
    assert report.heading_label_passed
    assert report.sub_heading_matched == 0
    assert report.sub_heading_total == 1
    assert report.sub_heading_accuracy == 0.0

    rendered = format_report(report)
    assert "Chỉ số phụ" in rendered
    assert "Tiểu mục #### (phụ)" in rendered
    assert "tiểu mục #### 0/1" in rendered
    assert CER_THRESHOLD == 0.03
    assert FORMULA_ACCURACY_THRESHOLD == 0.95
    assert HEADING_LABEL_ACCURACY_THRESHOLD == 0.98


def test_cer_strips_bold_labels_headings_preserves_case_and_normalizes_vi_tones(
    tmp_path: Path,
) -> None:
    book_id = "toan9-syn"
    _write_gold_page(
        tmp_path,
        book_id,
        1,
        (
            "## Bài 1. Phương trình\n"
            "**Ví dụ 1** Tùy theo hóa chất.\n"
            "**Giải**\n"
            "Ta có kết quả.\n"
            "**1.10.** Giải bài tập.\n"
        ),
        status="verified",
    )
    _write_ocr_artifact(
        tmp_path,
        book_id,
        1,
        [
            _make_block(
                1,
                1,
                kind="heading",
                heading_level=2,
                label="Bài 1",
                text_md="PHƯƠNG TRÌNH",
            ),
            _make_block(
                1, 2, kind="example", label="Ví dụ 1", text_md="Tuỳ theo hoá chất."
            ),
            _make_block(1, 3, kind="paragraph", label="Giải", text_md="Ta có kết quả."),
            _make_block(1, 4, kind="exercise", label="1.10", text_md="Giải bài tập."),
        ],
    )
    report = run_ocr_eval(tmp_path, results_dir=tmp_path / "results")
    assert report.cer == 0.0
    assert report.status == "passed"

    # Case differences in prose must count as CER edits
    assert (
        compute_cer(
            normalize_text_for_cer("Toán học"),
            normalize_text_for_cer("toán học"),
        )[1]
        == 1
    )

    assert (
        normalize_text_for_cer(
            "**Ví dụ 1** Nội dung.\n**Giải** Lời giải.\n**1.10.** Đề bài."
        )
        == "Nội dung. Lời giải. Đề bài."
    )

    # Old/new Vietnamese tone placement normalization
    assert normalize_vietnamese_tones("Tùy hóa hòa thủy HÒA") == "Tuỳ hoá hoà thuỷ HOÀ"
    # Invalid tone before coda consonant must not be forgiven
    assert normalize_vietnamese_tones("tóan") == "tóan"
