from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evals.content import make_gold_template
from evals.content.ocr_eval import parse_gold_markdown
from lms.content.ocr import OCRArtifact
from lms.content.schemas import Block


def _write_sample_ocr(data_dir: Path, book_id: str, page_no: int) -> None:
    ocr_dir = data_dir / "work" / book_id / "ocr"
    ocr_dir.mkdir(parents=True, exist_ok=True)
    artifact = OCRArtifact(
        page_no=page_no,
        page_type="content",
        printed_page_label=str(page_no + 1),
        continues_from_previous=False,
        blocks=[
            Block(
                id=f"p{page_no:04}-b01",
                kind="heading",
                heading_level=2,
                label=None,
                text_md=f"Bài {page_no}. Phương trình",
                alt_text=None,
                bbox=None,
                confidence="high",
            ),
            Block(
                id=f"p{page_no:04}-b02",
                kind="definition_box",
                heading_level=None,
                label="Định nghĩa",
                text_md="Phương trình bậc nhất có dạng $ax+b=0$.",
                alt_text=None,
                bbox=None,
                confidence="high",
            ),
            Block(
                id=f"p{page_no:04}-b03",
                kind="activity",
                heading_level=None,
                label="HĐ1",
                text_md="HĐ1 Giải phương trình $x+1=0$.",
                alt_text=None,
                bbox=None,
                confidence="high",
            ),
            Block(
                id=f"p{page_no:04}-b04",
                kind="figure",
                heading_level=None,
                label=None,
                text_md="",
                alt_text="trục số",
                bbox=[0.1, 0.2, 0.8, 0.6],
                confidence="high",
            ),
        ],
        notes=None,
        source_sha256=sha256(b"img").hexdigest(),
        prompt_sha=sha256(b"prompt").hexdigest(),
        schema_sha=sha256(b"schema").hexdigest(),
    )
    (ocr_dir / f"p{page_no:04}.json").write_text(
        artifact.model_dump_json(indent=2), encoding="utf-8"
    )


def test_make_gold_template_renders_and_preserves_existing(tmp_path: Path) -> None:
    book_id = "toan9-syn"
    for page_no in (1, 2, 3):
        _write_sample_ocr(tmp_path, book_id, page_no)

    result = CliRunner().invoke(
        make_gold_template.app,
        ["--book", book_id, "--pages", "1,3", "--data-dir", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert "Đã tạo 2 file mẫu gold" in result.output

    gold_dir = tmp_path / "eval" / "ocr_gold" / book_id
    p1 = gold_dir / "p0001.md"
    p2 = gold_dir / "p0002.md"
    p3 = gold_dir / "p0003.md"
    assert p1.is_file()
    assert not p2.exists()
    assert p3.is_file()

    fm, body = parse_gold_markdown(p1.read_text(encoding="utf-8"))
    assert fm is not None
    assert fm.book_id == book_id
    assert fm.page_no == 1
    assert fm.printed_page == "2"
    assert fm.status == "draft"
    assert "## Bài 1. Phương trình" in body
    assert "> **Định nghĩa** Phương trình bậc nhất có dạng $ax+b=0$." in body
    assert "**HĐ1** Giải phương trình $x+1=0$." in body
    assert "![Hình: trục số]()" in body

    p1.write_text("teacher edited content", encoding="utf-8")
    rerun = CliRunner().invoke(
        make_gold_template.app,
        ["--book", book_id, "--data-dir", str(tmp_path)],
    )
    assert rerun.exit_code == 0
    assert "Đã tạo 1 file mẫu gold" in rerun.output
    assert "bỏ qua 2 file đã tồn tại" in rerun.output
    assert p1.read_text(encoding="utf-8") == "teacher edited content"

    forced = CliRunner().invoke(
        make_gold_template.app,
        ["--book", book_id, "--pages", "1", "--force", "--data-dir", str(tmp_path)],
    )
    assert forced.exit_code == 0
    assert "## Bài 1. Phương trình" in p1.read_text(encoding="utf-8")


@pytest.mark.parametrize("selection", ["abc", "5-2", "0"])
def test_parse_page_selection_rejects_invalid_ranges(selection: str) -> None:
    with pytest.raises(ValueError):
        make_gold_template.parse_page_selection(selection)


def test_make_gold_template_missing_ocr_dir_exits_nonzero(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        make_gold_template.app,
        ["--book", "missing-book", "--data-dir", str(tmp_path)],
    )
    assert result.exit_code == 1
    assert "Không tìm thấy thư mục OCR" in result.output


def test_make_gold_template_blank_page_and_label_variants(tmp_path: Path) -> None:
    book_id = "toan9-syn"
    ocr_dir = tmp_path / "work" / book_id / "ocr"
    ocr_dir.mkdir(parents=True)
    blank = OCRArtifact(
        page_no=5,
        page_type="blank",
        printed_page_label=None,
        continues_from_previous=False,
        blocks=[],
        notes=None,
        source_sha256=sha256(b"blank").hexdigest(),
        prompt_sha=sha256(b"prompt").hexdigest(),
        schema_sha=sha256(b"schema").hexdigest(),
    )
    (ocr_dir / "p0005.json").write_text(blank.model_dump_json(), encoding="utf-8")

    labeled = OCRArtifact(
        page_no=6,
        page_type="content",
        printed_page_label="5",
        continues_from_previous=False,
        blocks=[
            Block(
                id="p0006-b01",
                kind="example",
                heading_level=None,
                label="Ví dụ 1",
                text_md="**Ví dụ 1** Giải phương trình.",
                alt_text=None,
                bbox=None,
                confidence="high",
            ),
            Block(
                id="p0006-b02",
                kind="paragraph",
                heading_level=None,
                label=None,
                text_md="Đoạn văn thường.",
                alt_text=None,
                bbox=None,
                confidence="high",
            ),
        ],
        notes=None,
        source_sha256=sha256(b"p6").hexdigest(),
        prompt_sha=sha256(b"prompt").hexdigest(),
        schema_sha=sha256(b"schema").hexdigest(),
    )
    (ocr_dir / "p0006.json").write_text(labeled.model_dump_json(), encoding="utf-8")

    result = CliRunner().invoke(
        make_gold_template.app,
        ["--book", book_id, "--data-dir", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    p5_text = (tmp_path / "eval" / "ocr_gold" / book_id / "p0005.md").read_text(
        encoding="utf-8"
    )
    assert p5_text.endswith("---\n")
    p6_text = (tmp_path / "eval" / "ocr_gold" / book_id / "p0006.md").read_text(
        encoding="utf-8"
    )
    assert "**Ví dụ 1** Giải phương trình." in p6_text
    assert "**Ví dụ 1** **Ví dụ 1**" not in p6_text
    assert "Đoạn văn thường." in p6_text
