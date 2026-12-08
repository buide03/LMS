"""Generate draft Markdown + LaTeX gold templates from existing OCR JSON pages."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer
import yaml

from evals.content.ocr_eval import load_ocr_page
from lms.content.schemas import Block, PageBlocks
from lms.core.config import get_settings

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Sinh file mẫu gold (Markdown + LaTeX) từ OCR hiện có để giáo viên sửa.",
)

_BOX_KINDS = {"definition_box", "lesson_goals", "note"}


@dataclass(frozen=True)
class TemplateSummary:
    created: int
    skipped_existing: int
    output_dir: Path


def parse_page_selection(selection: str) -> set[int]:
    """Parse a page range specification like '1-20,25'."""
    numbers: set[int] = set()
    for item in selection.split(","):
        match = re.fullmatch(r"([0-9]+)(?:\s*-\s*([0-9]+))?", item.strip())
        if not match:
            raise ValueError("Danh sách trang không hợp lệ; ví dụ: 1-20,25.")
        first = int(match[1])
        last = int(match[2]) if match[2] else first
        if first < 1 or first > last:
            raise ValueError("Khoảng trang phải có số dương và đầu <= cuối.")
        numbers.update(range(first, last + 1))
    return numbers


def _with_label(block: Block) -> str:
    text = block.text_md.strip()
    if not block.label:
        return text
    label = block.label.strip()
    if text.startswith(f"**{label}**"):
        return text
    if text.startswith(label):
        rest = text[len(label) :].lstrip()
        return f"**{label}** {rest}" if rest else f"**{label}**"
    return f"**{label}** {text}" if text else f"**{label}**"


def render_block_markdown(block: Block) -> str:
    if block.kind == "figure":
        alt = (block.alt_text or "").strip()
        return f"![Hình: {alt}]()"
    if block.kind == "heading":
        level = block.heading_level or 1
        title = re.sub(r"^\s*#{1,6}\s*", "", block.text_md.strip())
        return f"{'#' * level} {title}"
    rendered = _with_label(block)
    if block.kind in _BOX_KINDS:
        return "\n".join(
            f"> {line}" if line.strip() else ">" for line in rendered.splitlines()
        )
    return rendered


def render_gold_template(book_id: str, page: PageBlocks) -> str:
    """Render one OCR PageBlocks artifact as a draft gold Markdown file."""
    frontmatter = {
        "book_id": book_id,
        "page_no": page.page_no,
        "printed_page": page.printed_page_label,
        "status": "draft",
        "verified_by": None,
        "verified_at": None,
        "verified_note": None,
    }
    yaml_text = yaml.safe_dump(
        frontmatter,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).strip()
    blocks_md = [
        rendered
        for block in page.blocks
        if (rendered := render_block_markdown(block).strip())
    ]
    body = "\n\n".join(blocks_md)
    if body:
        return f"---\n{yaml_text}\n---\n\n{body}\n"
    return f"---\n{yaml_text}\n---\n"


def generate_gold_templates(
    book_id: str,
    data_dir: Path,
    *,
    selection: str | None = None,
    force: bool = False,
) -> TemplateSummary:
    """Create draft pNNNN.md templates from data/work/<book_id>/ocr/pNNNN.json."""
    ocr_dir = data_dir / "work" / book_id / "ocr"
    if not ocr_dir.is_dir():
        raise FileNotFoundError(f"Không tìm thấy thư mục OCR: {ocr_dir}")

    selected_pages = parse_page_selection(selection) if selection is not None else None
    out_dir = data_dir / "eval" / "ocr_gold" / book_id
    out_dir.mkdir(parents=True, exist_ok=True)

    created = 0
    skipped_existing = 0
    for json_path in sorted(ocr_dir.glob("p[0-9][0-9][0-9][0-9].json")):
        page = load_ocr_page(json_path)
        if selected_pages is not None and page.page_no not in selected_pages:
            continue
        target = out_dir / f"p{page.page_no:04}.md"
        if target.exists() and not force:
            skipped_existing += 1
            continue
        target.write_text(render_gold_template(book_id, page), encoding="utf-8")
        created += 1

    return TemplateSummary(
        created=created,
        skipped_existing=skipped_existing,
        output_dir=out_dir,
    )


@app.command()
def cli(
    book: Annotated[str, typer.Option("--book", help="Mã sách cần tạo mẫu gold.")],
    pages: Annotated[
        str | None,
        typer.Option("--pages", help="Khoảng trang PDF, ví dụ 1-20,25."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Ghi đè các file mẫu đã tồn tại."),
    ] = False,
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Thư mục data gốc (mặc định theo cấu hình)."),
    ] = None,
) -> None:
    resolved_data = data_dir if data_dir is not None else get_settings().lms_data_dir
    try:
        summary = generate_gold_templates(
            book,
            resolved_data,
            selection=pages,
            force=force,
        )
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Lỗi: {exc}", err=True)
        raise typer.Exit(1) from None
    typer.echo(
        f"Đã tạo {summary.created} file mẫu gold tại {summary.output_dir} "
        f"(bỏ qua {summary.skipped_existing} file đã tồn tại)."
    )


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    app()


if __name__ == "__main__":
    main()
