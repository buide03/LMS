import sys
from collections import Counter
from typing import Annotated, NoReturn

import typer
from sqlalchemy.exc import SQLAlchemyError

from lms.content.books import BookConfigError, load_book
from lms.content.manifest import ManifestError, read_manifest
from lms.content.ocr import (
    DEFAULT_BATCH_TIMEOUT,
    DEFAULT_POLL_INTERVAL,
    TASK,
    OCRError,
    ocr_cost,
    run_ocr,
)
from lms.content.pages import PageRenderError, book_manifest_path, render_book
from lms.core import llm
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


@app.command(help="OCR các trang PDF đã tách sang JSON có cấu trúc.")
def ocr(
    book: BookOption,
    pages: Annotated[
        str | None, typer.Option("--pages", help="Khoảng trang PDF, ví dụ 1-20,25.")
    ] = None,
    sync: Annotated[
        bool, typer.Option("--sync", help="Gọi đồng bộ từng trang thay vì gửi batch.")
    ] = False,
    retry_failed: Annotated[
        bool, typer.Option("--retry-failed", help="Chạy lại các trang OCR bị lỗi.")
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Bỏ qua cache và OCR lại các trang đã chọn.")
    ] = False,
    timeout: Annotated[
        float,
        typer.Option("--timeout", help="Thời gian chờ batch tối đa, tính bằng giây."),
    ] = DEFAULT_BATCH_TIMEOUT,
    poll_interval: Annotated[
        float,
        typer.Option(
            "--poll-interval", help="Chu kỳ kiểm tra trạng thái batch, tính bằng giây."
        ),
    ] = DEFAULT_POLL_INTERVAL,
) -> None:
    data_dir = get_settings().lms_data_dir
    try:
        processed = run_ocr(
            load_book(data_dir, book),
            data_dir,
            selection=pages,
            sync=sync,
            retry_failed=retry_failed,
            force=force,
            timeout=timeout,
            interval=poll_interval,
        )
    except (
        BookConfigError,
        ManifestError,
        PageRenderError,
        OCRError,
        llm.LLMError,
    ) as exc:
        _fail(exc)
    except OSError:
        _fail(
            OCRError(f"Không thể đọc hoặc ghi dữ liệu của sách {book} tại {data_dir}.")
        )
    totals = Counter(page.steps.get(TASK, "pending") for page in processed)
    typer.echo(f"OCR sách {book}: hoàn tất {totals['done']}, lỗi {totals['failed']}.")


@app.command(help="Cắt hình từ ảnh trang theo tọa độ OCR.")
def figures(book: BookOption) -> None:
    from lms.content.figures import FigureError, run_figures

    data_dir = get_settings().lms_data_dir
    try:
        processed = run_figures(load_book(data_dir, book), data_dir)
    except (BookConfigError, ManifestError, PageRenderError, FigureError) as exc:
        _fail(exc)
    except OSError:
        _fail(
            FigureError(
                f"Không thể đọc hoặc ghi dữ liệu của sách {book} tại {data_dir}."
            )
        )
    totals = Counter(page.steps["figures"] for page in processed)
    typer.echo(
        f"Cắt hình sách {book}: hoàn tất {totals['done']}, "
        f"chờ {totals['pending']}, lỗi {totals['failed']}."
    )
    if totals["failed"]:
        raise typer.Exit(1)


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

    try:
        cost = f"${ocr_cost(book):.9f}"
    except SQLAlchemyError:
        cost = "không khả dụng (kiểm tra cơ sở dữ liệu)"
    typer.echo(f"Chi phí OCR ước tính: {cost}")


@app.command(help="Dựng cây chương, bài, mục và xuất bài học Markdown từ OCR.")
def structure(book: BookOption) -> None:
    from lms.content.structure import StructureError, run_structure

    data_dir = get_settings().lms_data_dir
    try:
        tree = run_structure(load_book(data_dir, book, require_pdf=False), data_dir)
    except (BookConfigError, PageRenderError, StructureError, llm.LLMError) as exc:
        _fail(exc)
    except OSError:
        _fail(OSError(f"Không thể đọc hoặc ghi cấu trúc sách {book} tại {data_dir}."))
    count = sum(len(chapter.lessons) for chapter in tree.chapters)
    typer.echo(
        f"Đã dựng cấu trúc sách {book}: {len(tree.chapters)} chương, {count} bài."
    )


@app.command(help="Đề xuất thành phần kiến thức (KC) cho bài học.")
def kc(
    book: BookOption,
    lesson: Annotated[
        str | None, typer.Option("--lesson", help="Mã đầy đủ của bài học.")
    ] = None,
    sync: Annotated[bool, typer.Option("--sync", help="Gọi đồng bộ từng bài.")] = False,
) -> None:
    from lms.content.kc import KcError, run_kc

    data_dir = get_settings().lms_data_dir
    try:
        processed = run_kc(
            load_book(data_dir, book, require_pdf=False),
            data_dir,
            lesson_id=lesson,
            sync=sync,
        )
    except (
        BookConfigError,
        ManifestError,
        PageRenderError,
        KcError,
        llm.LLMError,
    ) as exc:
        _fail(exc)
    except OSError:
        _fail(KcError(f"Không thể đọc hoặc ghi KC của sách {book} tại {data_dir}."))
    totals = Counter(record.steps["kc"] for record in processed.values())
    typer.echo(f"KC sách {book}: hoàn tất {totals['done']}, lỗi {totals['failed']}.")
    for lesson_id, record in processed.items():
        if record.error:
            typer.echo(f"{lesson_id}: {record.error}", err=True)
    if totals["failed"]:
        raise typer.Exit(1)


@app.command(help="Tách câu hỏi, ghép đáp án và sinh lời giải còn thiếu.")
def questions(
    book: BookOption,
    lesson: Annotated[
        str | None, typer.Option("--lesson", help="Mã đầy đủ của bài học.")
    ] = None,
    sync: Annotated[
        bool, typer.Option("--sync", help="Gọi đồng bộ thay vì gửi batch.")
    ] = False,
) -> None:
    from lms.content.questions import QuestionsError, run_questions

    data_dir = get_settings().lms_data_dir
    try:
        processed = run_questions(
            load_book(data_dir, book, require_pdf=False),
            data_dir,
            lesson_id=lesson,
            sync=sync,
        )
    except (
        BookConfigError,
        ManifestError,
        PageRenderError,
        QuestionsError,
        llm.LLMError,
    ) as exc:
        _fail(exc)
    except OSError:
        _fail(
            QuestionsError(
                f"Không thể đọc hoặc ghi câu hỏi của sách {book} tại {data_dir}."
            )
        )
    totals = Counter(record.steps["questions"] for record in processed.values())
    typer.echo(
        f"Câu hỏi sách {book}: hoàn tất {totals['done']}, lỗi {totals['failed']}."
    )
    for ref, record in processed.items():
        by_type = ", ".join(
            f"{key}={count}" for key, count in sorted(record.type_counts.items())
        )
        by_source = ", ".join(
            f"{key}={count}"
            for key, count in sorted(record.answer_source_counts.items())
        )
        typer.echo(
            f"{ref} | type [{by_type}] | answer_source [{by_source}] "
            f"| cảnh báo {len(record.warnings)}"
        )
        if record.error:
            typer.echo(f"{ref}: {record.error}", err=True)
    if totals["failed"]:
        raise typer.Exit(1)


def main() -> None:
    """Emit Vietnamese CLI output in UTF-8, including when it is redirected."""
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    app()
