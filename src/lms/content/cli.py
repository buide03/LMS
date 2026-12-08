import sys
from collections import Counter
from typing import Annotated, NoReturn

import typer

from lms.content.books import BookConfigError, load_book
from lms.content.manifest import ManifestError, read_manifest
from lms.content.pages import PageRenderError, book_manifest_path, render_book
from lms.core.config import get_settings

app = typer.Typer(
    no_args_is_help=True, add_completion=False, help="Xử lý nội dung sách."
)
BookOption = Annotated[
    str, typer.Option("--book", help="Mã sách trong danh mục books.yaml.")
]


def _fail(error: Exception) -> NoReturn:
    typer.echo(f"Lỗi: {error}", err=True)
    raise typer.Exit(1) from None


@app.command(help="Tách các trang PDF thành ảnh PNG.")
def pages(book: BookOption) -> None:
    data_dir = get_settings().lms_data_dir
    try:
        manifest = render_book(load_book(data_dir, book), data_dir)
    except (BookConfigError, ManifestError, PageRenderError) as exc:
        _fail(exc)
    except OSError:
        _fail(
            PageRenderError(
                f"Không thể đọc hoặc ghi dữ liệu của sách {book} tại {data_dir}."
            )
        )
    typer.echo(f"Đã chuẩn bị {manifest.page_count} trang PDF cho sách {book}.")


@app.command(help="Xem số trang và tiến độ xử lý.")
def status(book: BookOption) -> None:
    data_dir = get_settings().lms_data_dir
    try:
        load_book(data_dir, book)
        manifest = read_manifest(book_manifest_path(data_dir, book), book)
    except (BookConfigError, ManifestError) as exc:
        _fail(exc)
    except OSError:
        _fail(ManifestError(f"Không thể đọc dữ liệu của sách {book} tại {data_dir}."))
    if manifest is None:
        typer.echo(
            f"Sách {book} chưa được tách trang. Chạy lms-content pages --book {book}."
        )
        return

    current = manifest.current_pages()
    remaining = manifest.page_count - len(current)
    typer.echo(f"Sách {book} · Số trang PDF: {manifest.page_count}")
    typer.echo(f"{'Bước':<16} {'Hoàn tất':>8} {'Chờ':>6} {'Lỗi':>6}")
    typer.echo(f"{'Tách trang':<16} {len(current):>8} {remaining:>6} {0:>6}")
    steps = {"ocr"} | {step for page in current for step in page.steps}
    for step in sorted(steps):
        totals = Counter(page.steps.get(step, "pending") for page in current)
        typer.echo(
            f"{step.upper():<16} {totals['done']:>8} "
            f"{totals['pending'] + remaining:>6} {totals['failed']:>6}"
        )


def main() -> None:
    """Emit Vietnamese CLI output in UTF-8, including when it is redirected."""
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    app()
