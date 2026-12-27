import json
from pathlib import Path
from unittest.mock import Mock

import pymupdf
import pytest
import yaml
from typer.testing import CliRunner

from lms.content import cli
from lms.content.books import BookConfig
from lms.content.ocr import OCRArtifact
from lms.content.schemas import Block, BookTree
from lms.content.structure import StructureError, run_structure
from lms.core import llm
from lms.core.config import get_settings


def block(kind, text, *, label=None, level=None, alt=None):
    return {
        "kind": kind,
        "text_md": text,
        "label": label,
        "heading_level": level,
        "alt_text": alt,
        "bbox": None,
        "confidence": "high",
    }


def heading(text, label=None, level=None):
    return block("heading", text, label=label, level=level)


def page(work, number, *blocks, kind="content", printed=None, continues=False):
    artifact = OCRArtifact(
        page_no=number,
        page_type=kind,
        printed_page_label=printed,
        continues_from_previous=continues,
        notes=None,
        source_sha256="0" * 64,
        prompt_sha="1" * 64,
        schema_sha="2" * 64,
        blocks=[
            Block(id=f"p{number:04}-b{index:02}", **item)
            for index, item in enumerate(blocks, 1)
        ],
    )
    (work / "ocr" / f"p{number:04}.json").write_text(
        artifact.model_dump_json(), encoding="utf-8"
    )


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    book = BookConfig(
        book_id="synthetic-b5",
        title="Sách tổng hợp",
        grade=9,
        file=Path("absent.pdf"),
        page_offset=1,
        toc_pages=[5],
        skip_pages=[4],
        glossary_pages=[15, 16],
    )
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "books.yaml").write_text(
        yaml.safe_dump([book.model_dump(mode="json")], allow_unicode=True),
        encoding="utf-8",
    )
    work = tmp_path / "work" / book.book_id
    (work / "ocr").mkdir(parents=True)
    (work / "ocr" / "p0004.json").write_text("not OCR", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LMS_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    parse = Mock(side_effect=AssertionError("Unexpected resolver call"))
    monkeypatch.setattr(llm, "parse", parse)
    yield tmp_path, book, work, parse
    get_settings.cache_clear()


def test_structure_cli_exports_tree_markdown_and_glossary(synthetic):
    root, book, work, parse = synthetic
    page(
        work,
        5,
        heading("MỤC LỤC"),
        block(
            "table",
            """
| Nội dung | Trang |
| --- | ---: |
| **Chương I. Chủ đề thứ nhất** | 5 |
| Bài 1. Bài mở đầu | 5 |
| Bài 2. Bài thứ hai | 7 |
""",
        ),
        heading("Chủ đề thứ hai", "Chương II"),
        heading("Bài 3"),
        block("paragraph", "Bài thứ ba........9\n§ 4. Bài thứ tư … 11"),
        kind="toc",
    )
    page(
        work,
        6,
        heading("CHỦ ĐỀ THỨ NHẤT", "Chương I", 1),
        heading("BÀI MỞ ĐẦU", "Bài 1", 2),
        heading("CÁCH LÀM", "1", 3),
        block("paragraph", "Một đoạn đang"),
        printed="5",
    )
    page(
        work,
        7,
        block("paragraph", "nối tiếp."),
        heading("a) Trường hợp riêng", level=4),
        block("example", "Lời giải tổng hợp.", label="Ví dụ 1"),
        block("exercise", "1.1 Tính giá trị.", label="1.1"),
        block("fun_fact", "Nội dung vui.", label="Em có biết?"),
        block("figure", "", alt="Hình thử [A]"),
        printed="6",
        continues=True,
    )
    page(
        work,
        8,
        heading("BÀI THỨ HAI", "Bài 2", 2),
        heading("1. Cách làm"),
        block("figure", "", alt="Hình chưa cắt"),
        printed="7",
    )
    page(
        work,
        11,
        heading("Hình học"),
        heading("CHỦ ĐỀ THỨ HAI", "Chương II", 1),
        heading("BÀI THỨ BA", "Bài 3", 2),
        heading("CÁCH LÀM", "1", 3),
        printed="9",
    )
    page(work, 12, heading("§ 4. BÀI THỨ TƯ"), heading("1. Cách làm"), printed=None)
    page(
        work,
        15,
        block("glossary", "Mô tả $x$.", label="Biến số"),
        block(
            "table",
            "| Thuật ngữ | Giải thích |\n| --- | --- |\n| Vế trái | Phần bên trái. |",
        ),
        block("glossary", "Hệ số: Số đứng trước biến.\nBiểu thức .... 12"),
        kind="other",
    )
    (work / "figures").mkdir()
    with pymupdf.open() as document:
        document.new_page(width=16, height=16)
        png = document[0].get_pixmap().tobytes("png")
    (work / "figures" / "p0007-b06.png").write_bytes(png)
    (work / "ocr" / "p0007.assets.json").write_text("{}", encoding="utf-8")

    result = CliRunner().invoke(cli.app, ["structure", "--book", book.book_id])
    assert result.exit_code == 0, result.exception
    assert "2 chương, 4 bài" in result.stdout
    tree_file = work / "structure" / "tree.json"
    tree = BookTree.model_validate_json(tree_file.read_bytes())
    assert [
        (chapter.chapter_no, chapter.title, chapter.strand) for chapter in tree.chapters
    ] == [
        (1, "Chủ đề thứ nhất", "algebra"),
        (2, "Chủ đề thứ hai", "geometry"),
    ]
    lessons = [lesson for chapter in tree.chapters for lesson in chapter.lessons]
    assert [
        (lesson.lesson_id, lesson.title, lesson.page_start, lesson.page_end)
        for lesson in lessons
    ] == [
        (f"{book.book_id}.C1.L1", "Bài mở đầu", 6, 7),
        (f"{book.book_id}.C1.L2", "Bài thứ hai", 8, 8),
        (f"{book.book_id}.C2.L3", "Bài thứ ba", 11, 11),
        (f"{book.book_id}.C2.L4", "Bài thứ tư", 12, 12),
    ]
    anchors = [section.anchor for lesson in lessons for section in lesson.sections]
    assert anchors == ["c1-l1-s1", "c1-l1-s1-1", "c1-l2-s1", "c2-l3-s1", "c2-l4-s1"]
    assert lessons[0].sections[0].block_ids == ["p0006-b03", "p0006-b04", "p0007-b01"]
    folder = work / "lessons" / lessons[0].lesson_id
    markdown = folder / "lesson.md"
    assert markdown.read_text(encoding="utf-8") == (
        "# Bài mở đầu\n\n## 1. Cách làm {#c1-l1-s1}\n\nMột đoạn đang nối tiếp.\n\n"
        "### a) Trường hợp riêng {#c1-l1-s1-1}\n\n**Ví dụ 1** Lời giải tổng hợp.\n\n"
        "1.1 Tính giá trị.\n\n**Em có biết?** Nội dung vui.\n\n"
        "![Hình thử \\[A\\]](assets/p0007-b06.png)\n"
    )
    assert (folder / "assets" / "p0007-b06.png").read_bytes() == png
    assert "![Hình chưa cắt]()" in (
        work / "lessons" / lessons[1].lesson_id / "lesson.md"
    ).read_text(encoding="utf-8")
    assert read_json(work / "structure" / "glossary.json") == [
        {"term": "Biến số", "definition_md": "Mô tả $x$.", "page": 15},
        {"term": "Vế trái", "definition_md": "Phần bên trái.", "page": 15},
        {"term": "Hệ số", "definition_md": "Số đứng trước biến.", "page": 15},
        {"term": "Biểu thức", "definition_md": "12", "page": 15},
    ]
    report = read_json(work / "structure" / "decisions.json")
    assert not report["decisions"]
    assert {item["code"] for item in report["warnings"]} == {
        "missing_figure_asset",
        "page_offset_mismatch",
        "missing_glossary_page",
    }
    snapshot = tree_file.read_bytes(), markdown.read_bytes()
    assert run_structure(book, root) == tree
    assert (tree_file.read_bytes(), markdown.read_bytes()) == snapshot
    parse.assert_not_called()


def test_structure_special_units_and_partial_ocr(synthetic):
    root, book, work, parse = synthetic
    page(
        work,
        5,
        block(
            "paragraph",
            "Chương I: Số học ... 5\nBài 1: Bài tổng hợp ... 5\n"
            "Luyện tập chung ... 6\nBài tập cuối chương ... 7\n"
            "HOẠT ĐỘNG THỰC HÀNH TRẢI NGHIỆM\nMột hoạt động ... 8\nHoạt động khác ... 20",
        ),
        kind="toc",
    )
    page(work, 6, heading("Chương I: SỐ HỌC"), heading("Bài 1: BÀI TỔNG HỢP"))
    page(work, 7, heading("LUYỆN TẬP CHUNG", level=2), heading("1. Cách làm", level=3))
    page(
        work,
        8,
        heading("BÀI TẬP CUỐI CHƯƠNG", level=2),
        heading("1. Cách làm", level=3),
    )
    page(work, 9, heading("MỘT HOẠT ĐỘNG", level=2), heading("1. Cách làm", level=3))
    page(
        work,
        10,
        heading("HOẠT ĐỘNG TRẢI NGHIỆM: DỰ ÁN", level=2),
        heading("1. Cách làm", level=3),
    )
    tree = run_structure(book, root)
    assert tree.chapters[-1].strand == "experiential"
    lessons = [lesson for chapter in tree.chapters for lesson in chapter.lessons]
    assert [
        (lesson.lesson_id.removeprefix(book.book_id), lesson.lesson_type)
        for lesson in lessons
    ] == [
        (".C1.L1", "lesson"),
        (".C1.P1", "practice"),
        (".C1.R", "chapter_review"),
        (".X1", "experiential"),
        (".X2", "experiential"),
    ]
    assert lessons[3].title == "Một hoạt động"
    assert lessons[4].title == "HOẠT ĐỘNG TRẢI NGHIỆM: DỰ ÁN"
    assert [lesson.sections[0].anchor for lesson in lessons[1:]] == [
        "c1-p1-s1",
        "c1-r-s1",
        "x1-s1",
        "x2-s1",
    ]
    parse.assert_not_called()


@pytest.mark.parametrize("leader", [" — ", " – ", "-", ".", "…", " .... — ", " "])
def test_toc_titles_drop_page_and_leaders(synthetic, leader):
    root, book, work, parse = synthetic
    page(
        work,
        5,
        heading(f"# Bài 1. Mô hình thử{leader}5"),
        heading("Luyện tập chung — … 6 —"),
        kind="toc",
    )
    page(work, 6, heading("Tiêu đề OCR", "Bài 1", 3))
    page(work, 7, heading("LUYỆN TẬP CHUNG", level=4))

    lessons = run_structure(book, root).chapters[0].lessons
    assert [lesson.title for lesson in lessons] == ["Mô hình thử", "Luyện tập chung"]
    assert [lesson.sections[0].title for lesson in lessons] == [
        "Mô hình thử",
        "Luyện tập chung",
    ]
    parse.assert_not_called()


@pytest.mark.parametrize("fact_first", [True, False])
def test_ocr_sections_and_fact_box_have_stable_anchors(synthetic, fact_first):
    root, book, work, parse = synthetic
    page(work, 5, heading("Mục lục"), kind="toc")
    fact = block("fun_fact", "Ghi chép thêm.", label="Em có biết?")
    caption = heading("MỘT GÓC NHÌN KHÁC", level=2)
    page(
        work,
        6,
        heading("Chương I. Sổ tay thử", level=4),
        heading("Mô hình thử", "Bài 1", 3),
        block("lesson_goals", "Mở đầu."),
        heading("1 CHỌN MẪU", level=1),
        heading("CHUẨN BỊ $X__A +  Y$", level=3),
        heading("Luyện tập 7", "Luyện tập 7", 2),
        block("practice", "Thử điền vào bảng."),
        heading("TÍNH THỬ", "2", 1),
        heading("Một cách Kiểm Tra", level=4),
        heading("TỔNG HỢP", "3", 2),
        heading("ĐỌC BẢNG", level=3),
        heading("ĐỐI CHIẾU", "4.", 3),
        heading("5. LƯU KẾT QUẢ", "5.", None),
        heading("Dòng mẫu", level=4),
        *((fact, caption) if fact_first else (caption, fact)),
        heading("ĐIỂM XUẤT PHÁT $AB$", "1.", 3),
        block("paragraph", "Chi tiết trong khung."),
        heading("2. Điểm dừng", level=3),
        block("paragraph", "Dòng cuối của khung."),
        heading("bÀi TậP", level=4),
        block("exercise", "Tạo một bảng mẫu."),
    )
    page(
        work,
        7,
        heading("Luyện tập chung", level=3),
        block("example", "Một mẫu đã điền."),
        heading("BÀI TẬP", level=1),
        block("exercise", "Tạo bảng thứ hai."),
    )
    page(
        work, 8, heading("Bài 2. Trang ghi chép"), block("paragraph", "Một đoạn riêng.")
    )
    page(
        work,
        9,
        heading("Bài tập cuối chương I", level=4),
        heading("A. CHỌN PHƯƠNG ÁN", level=2),
        block("exercise", "Khoanh một phương án."),
        heading("VIẾT NHẬN XÉT", "B", 1),
    )

    tree = run_structure(book, root)
    lessons = tree.chapters[0].lessons
    assert [
        [(section.anchor, section.title) for section in lesson.sections]
        for lesson in lessons
    ] == [
        [
            ("c1-l1-s1", "1. Chọn mẫu"),
            ("c1-l1-s1-1", "Chuẩn bị $X__A +  Y$"),
            ("c1-l1-s2", "2. Tính thử"),
            ("c1-l1-s2-1", "Một cách Kiểm Tra"),
            ("c1-l1-s3", "3. Tổng hợp"),
            ("c1-l1-s3-1", "Đọc bảng"),
            ("c1-l1-s4", "4. Đối chiếu"),
            ("c1-l1-s5", "5. Lưu kết quả"),
            ("c1-l1-s5-1", "Dòng mẫu"),
            ("c1-l1-s6", "Bài tập"),
            ("c1-l1-s7", "Em có biết? / Một góc nhìn khác"),
            ("c1-l1-s7-1", "1. Điểm xuất phát $AB$"),
            ("c1-l1-s7-2", "2. Điểm dừng"),
        ],
        [("c1-p1-s1", "Luyện tập chung"), ("c1-p1-s2", "Bài tập")],
        [("c1-l2-s1", "Trang ghi chép")],
        [("c1-r-s1", "A. Chọn phương án"), ("c1-r-s2", "B. Viết nhận xét")],
    ]
    sections = {
        section.anchor: section for lesson in lessons for section in lesson.sections
    }
    assert len(sections) == sum(len(lesson.sections) for lesson in lessons)
    assert sections["c1-l1-s1"].block_ids == ["p0006-b03", "p0006-b04"]
    assert sections["c1-l1-s1-1"].block_ids == ["p0006-b05", "p0006-b06", "p0006-b07"]
    assert sections["c1-l1-s6"].block_ids == ["p0006-b21", "p0006-b22"]
    assert sections["c1-l1-s7"].block_ids == ["p0006-b15", "p0006-b16"]
    assert sections["c1-l1-s7-1"].block_ids == ["p0006-b17", "p0006-b18"]
    assert sections["c1-l1-s7-2"].block_ids == ["p0006-b19", "p0006-b20"]
    assert sections["c1-p1-s1"].block_ids == ["p0007-b02"]
    assert sections["c1-p1-s2"].block_ids == ["p0007-b03", "p0007-b04"]
    assert sections["c1-l2-s1"].block_ids == ["p0008-b02"]
    assert sorted(
        block_id for section in lessons[0].sections for block_id in section.block_ids
    ) == [f"p0006-b{index:02}" for index in range(3, 23)]
    markdown = work / "lessons" / lessons[0].lesson_id / "lesson.md"
    tree_file = work / "structure" / "tree.json"
    snapshot = tree_file.read_bytes(), markdown.read_bytes()
    text = markdown.read_text(encoding="utf-8")
    assert "## Bài tập {#c1-l1-s6}\n\nTạo một bảng mẫu." in text
    assert text.index("{#c1-l1-s6}") < text.index("{#c1-l1-s7}")
    assert "### 1. Điểm xuất phát $AB$ {#c1-l1-s7-1}" in text
    assert run_structure(book, root) == tree
    assert (tree_file.read_bytes(), markdown.read_bytes()) == snapshot
    parse.assert_not_called()


def test_fact_box_does_not_capture_following_numbered_section(synthetic):
    root, book, work, parse = synthetic
    page(work, 5, heading("Mục lục"), kind="toc")
    page(
        work,
        6,
        heading("Bài 1. Bản nháp"),
        heading("1. Ghi lại", level=3),
        heading("Một ghi chú", level=2),
    )
    page(
        work,
        7,
        block("fun_fact", "Một dòng bổ sung."),
        heading("1. Bố trí", level=3),
        heading("2. Chú giải", level=2),
        heading("Đọc lại", "2", 3),
        block("paragraph", "Đoạn tổng kết."),
    )

    lesson = run_structure(book, root).chapters[0].lessons[0]
    assert [(section.anchor, section.title) for section in lesson.sections] == [
        ("c1-l1-s1", "1. Ghi lại"),
        ("c1-l1-s2", "2. Đọc lại"),
        ("c1-l1-s3", "Em có biết? / Một ghi chú"),
        ("c1-l1-s3-1", "1. Bố trí"),
        ("c1-l1-s3-2", "2. Chú giải"),
    ]
    assert lesson.page_end == 7
    assert lesson.sections[1].block_ids == ["p0007-b04", "p0007-b05"]
    assert lesson.sections[2].block_ids == ["p0006-b03", "p0007-b01"]
    parse.assert_not_called()


def add_conflict(work):
    page(
        work,
        5,
        block(
            "paragraph",
            "Chương I. Chủ đề ... 5\nBài 1. Tiêu đề & <dữ liệu> ... 5\n"
            "Bài 2. Mất heading ... 9\nBài 3. Chưa OCR ... 30",
        ),
        kind="toc",
    )
    page(work, 6, heading("Chương I. CHỦ ĐỀ"))
    page(work, 9, heading("Bài 1. TIÊU ĐỀ"), heading("1. Một mục"))
    page(work, 10, block("paragraph", "Nội dung không có heading."), printed="9")


def test_resolver_records_decisions_and_resumes(synthetic, command_traces):
    root, book, work, parse = synthetic
    add_conflict(work)

    def resolve(**kwargs):
        assert kwargs["task"] == "structure_resolve"
        assert kwargs["ref"] == book.book_id
        assert "effort" not in kwargs
        message = kwargs["messages"][0].parts[0].text
        assert "<du_lieu_sach>" in message and "&amp; &lt;dữ liệu&gt;" in message
        model = kwargs["output_model"]
        for schema in [
            model.model_json_schema(),
            *model.model_json_schema()["$defs"].values(),
        ]:
            assert schema["additionalProperties"] is False
            assert set(schema["required"]) == set(schema["properties"])
        return model.model_validate(
            {
                "decisions": [
                    {
                        "toc_id": "toc-2",
                        "block_id": "p0009-b01",
                        "reason": "Giữ heading OCR.",
                    },
                    {
                        "toc_id": "toc-3",
                        "block_id": "p0010-b01",
                        "reason": "Bắt đầu ở đoạn mở đầu.",
                    },
                ]
            }
        )

    parse.side_effect = resolve
    tree = run_structure(book, root)
    lessons = tree.chapters[0].lessons
    assert [lesson.page_start for lesson in lessons] == [9, 10]
    assert lessons[0].title == "Tiêu đề & <dữ liệu>"
    report = read_json(work / "structure" / "decisions.json")
    assert [
        (item["code"], item["block_id"], item["reason"]) for item in report["decisions"]
    ] == [
        ("page_disagreement", "p0009-b01", "Giữ heading OCR."),
        ("missing_heading", "p0010-b01", "Bắt đầu ở đoạn mở đầu."),
    ]
    markdown = work / "lessons" / lessons[1].lesson_id / "lesson.md"
    markdown.unlink()
    assert run_structure(book, root) == tree
    assert "Nội dung không có heading." in markdown.read_text(encoding="utf-8")
    assert read_json(work / "structure" / "decisions.json") == report
    result = CliRunner().invoke(cli.app, ["structure", "--book", book.book_id])
    assert result.exit_code == 0, result.output
    [trace] = command_traces
    assert trace.agent == "content" and trace.fields["step"] == "structure"
    assert trace.fields["book"] == book.book_id and trace.status == "ok"
    [step] = trace.spans
    assert step.name == "content.structure" and step.attrs["skipped_cached"] == 1
    parse.assert_called_once()


@pytest.mark.parametrize("failure", ["api", "unseen_block", "missing_decision"])
def test_invalid_resolver_result_does_not_publish_or_cache(synthetic, failure):
    root, book, work, parse = synthetic
    add_conflict(work)

    def resolve(**kwargs):
        if failure == "api":
            raise llm.LLMError("Resolver unavailable")
        decisions = [{"toc_id": "toc-2", "block_id": None, "reason": "Giữ nguyên."}]
        if failure == "unseen_block":
            decisions.append(
                {"toc_id": "toc-3", "block_id": "p0120-b01", "reason": "Không hợp lệ."}
            )
        return kwargs["output_model"].model_validate({"decisions": decisions})

    parse.side_effect = resolve
    expected = llm.LLMError if failure == "api" else StructureError
    with pytest.raises(expected):
        run_structure(book, root)
    assert not (work / "structure").exists()


def test_missing_and_invalid_toc_fail_before_resolving(synthetic):
    root, book, work, parse = synthetic
    result = CliRunner().invoke(cli.app, ["structure", "--book", book.book_id])
    assert result.exit_code == 1
    assert "Chưa có OCR cho trang mục lục" in result.stderr
    (work / "ocr" / "p0005.json").write_text("{}", encoding="utf-8")
    with pytest.raises(StructureError, match="p0005.json"):
        run_structure(book, root)
    parse.assert_not_called()


def test_continuation_does_not_join_after_figure_or_jump_ocr_gap(synthetic):
    root, book, work, parse = synthetic
    page(work, 5, heading("Mục lục"), kind="toc")
    page(work, 6, heading("Bài 1. Bài thử"), block("figure", "", alt="Hình"))
    page(work, 7, block("paragraph", "Đoạn riêng."), continues=True)
    page(work, 9, block("paragraph", "Đoạn sau trang chưa OCR."), continues=True)
    tree = run_structure(book, root)
    lesson_id = tree.chapters[0].lessons[0].lesson_id
    markdown = (work / "lessons" / lesson_id / "lesson.md").read_text(encoding="utf-8")
    assert (
        markdown == "# Bài thử\n\n## Bài thử {#c1-l1-s1}\n\n![Hình]()\n\n"
        "Đoạn riêng.\n\nĐoạn sau trang chưa OCR.\n"
    )
    parse.assert_not_called()
