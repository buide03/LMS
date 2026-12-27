import subprocess
import sys
from collections import Counter
from importlib.util import find_spec
from pathlib import Path
from sqlite3 import Error as SQLiteError
from typing import Annotated, NoReturn, get_args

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
from lms.content.qa import QAError, read_qa_report, run_qa, summarize
from lms.content.telemetry import content_step, mark_step_failure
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
    settings = get_settings()
    data_dir = settings.lms_data_dir
    try:
        with content_step(settings, "ocr", book) as stage:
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
            mark_step_failure(
                stage,
                sum(page.steps.get(TASK) == "failed" for page in processed),
                "OCRError",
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


@app.command(help="Kiểm tra chất lượng OCR và ký tự trong tệp câu hỏi, KC.")
def qa(book: BookOption) -> None:
    data_dir = get_settings().lms_data_dir
    try:
        load_book(data_dir, book)
        result = run_qa(book, data_dir)
    except (BookConfigError, ManifestError, PageRenderError, QAError) as exc:
        _fail(exc)
    except OSError:
        _fail(QAError(f"Không thể đọc hoặc ghi dữ liệu QA của sách {book}."))
    typer.echo(f"QA sách {book}: đã kiểm tra {result.checked_pages} trang.")
    for page in result.summaries:
        typer.echo(
            f"Trang {page.page_no}: điểm {page.score}, {page.errors} lỗi, "
            f"{page.warnings} cảnh báo."
        )
    for finding in result.artifact_findings:
        typer.echo(f"{finding.artifact} · {finding.check} · {finding.message}")
    if result.failures:
        for page_no, message in sorted(result.failures.items()):
            typer.echo(f"Trang {page_no}: {message}", err=True)
        _fail(QAError(f"Không thể kiểm tra {len(result.failures)} trang."))


@app.command(
    "repair-latex", help="Sửa ký tự điều khiển trong câu hỏi, kiểm chéo và KC đã lưu."
)
def repair_latex(book: BookOption) -> None:
    from lms.content.latex_cache import LatexCacheError, repair_cached_latex

    data_dir = get_settings().lms_data_dir
    try:
        config = load_book(data_dir, book, require_pdf=False)
        restored, removed, marked = repair_cached_latex(config, data_dir)
    except (BookConfigError, LatexCacheError, PageRenderError) as exc:
        _fail(exc)
    except OSError:
        _fail(LatexCacheError(f"Không thể đọc hoặc ghi cache của sách {book}."))
    typer.echo(
        f"Sách {book} đã khôi phục {restored} chỗ, xóa {removed} ký tự "
        f"và đánh dấu {marked} mục cần kiểm tra."
    )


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
    steps = {"ocr", "qa"} | {step for page in current for step in page.steps}
    for step in sorted(steps):
        totals = Counter(page.steps.get(step, "pending") for page in current)
        typer.echo(
            f"{step.upper():<16} {totals['done']:>8} "
            f"{totals['pending'] + remaining:>6} {totals['failed']:>6}"
        )

    checked = {
        page.page_no
        for page in current
        if page.steps.get("ocr") == page.steps.get("qa") == "done"
    }
    try:
        report = read_qa_report(book_manifest_path(data_dir, book).parent)
        summaries = summarize(
            [finding for finding in report if finding.page_no in checked]
        )
    except (QAError, OSError):
        typer.echo("Báo cáo QA không đọc được; hãy chạy lại lệnh qa.")
    else:
        typer.echo(
            f"QA: {sum(page.errors > 0 for page in summaries)} trang có lỗi, "
            f"{sum(page.warnings > 0 for page in summaries)} trang có cảnh báo."
        )

    try:
        cost = f"${ocr_cost(book):.9f}"
    except SQLAlchemyError:
        cost = "không khả dụng (kiểm tra cơ sở dữ liệu)"
    typer.echo(f"Chi phí OCR ước tính: {cost}")


@app.command(help="Dựng cây chương, bài, mục và xuất bài học Markdown từ OCR.")
def structure(book: BookOption) -> None:
    from lms.content.structure import StructureError, run_structure

    settings = get_settings()
    data_dir = settings.lms_data_dir
    try:
        with content_step(settings, "structure", book):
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

    settings = get_settings()
    data_dir = settings.lms_data_dir
    try:
        with content_step(settings, "kc", book) as stage:
            processed = run_kc(
                load_book(data_dir, book, require_pdf=False),
                data_dir,
                lesson_id=lesson,
                sync=sync,
            )
            mark_step_failure(
                stage,
                sum(item.steps["kc"] == "failed" for item in processed.values()),
                "KcError",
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
    cross_check: Annotated[
        bool,
        typer.Option(
            "--cross-check", help="Giải độc lập lần nữa để kiểm chéo đáp án AI."
        ),
    ] = False,
) -> None:
    from lms.content.questions import QuestionsError, run_questions

    settings = get_settings()
    data_dir = settings.lms_data_dir
    try:
        with content_step(settings, "questions", book) as stage:
            processed = run_questions(
                load_book(data_dir, book, require_pdf=False),
                data_dir,
                lesson_id=lesson,
                sync=sync,
                cross_check=cross_check,
            )
            mark_step_failure(
                stage,
                sum(item.steps["questions"] == "failed" for item in processed.values()),
                "QuestionsError",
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
        auto = record.grading_counts.get("auto", 0)
        manual = record.grading_counts.get("manual", 0)
        total = auto + manual
        typer.echo(
            f"{ref} | type [{by_type}] | answer_source [{by_source}] "
            f"| cảnh báo {len(record.warnings)} | grading "
            f"[auto={auto} ({auto / total if total else 0:.1%}), "
            f"manual={manual} ({manual / total if total else 0:.1%})]"
        )
        if record.error:
            typer.echo(f"{ref}: {record.error}", err=True)
    if totals["failed"]:
        raise typer.Exit(1)


@app.command(help="Xuất bài đã duyệt cho gia sư và ngân hàng câu hỏi Moodle.")
def export(
    book: Annotated[str, typer.Option("--book", help="Mã sách đã qua bước duyệt.")],
    lesson: Annotated[
        str | None, typer.Option("--lesson", help="Mã đầy đủ của bài học.")
    ] = None,
) -> None:
    from lms.content.export.assets import ExportError
    from lms.content.export.lesson_pack import run_export
    from lms.content.review.loader import ReviewInputError

    data_dir = get_settings().lms_data_dir
    try:
        result = run_export(data_dir, book, lesson_id=lesson)
    except (ExportError, ReviewInputError, QAError) as exc:
        _fail(exc)
    except (OSError, SQLiteError):
        _fail(ExportError(f"Không thể đọc hoặc ghi dữ liệu xuất của sách {book}."))

    typer.echo(
        f"Sách {book} đã xuất {len(result.exported)} bài, "
        f"bỏ qua {len(result.skipped)} bài."
    )
    for ref, reasons in result.skipped.items():
        typer.echo(f"Bỏ qua {ref} – {' '.join(reasons)}")


@app.command(help="Mở công cụ duyệt nội dung trên máy này.")
def review() -> None:
    if find_spec("streamlit") is None:
        _fail(RuntimeError("Hãy cài công cụ duyệt bằng uv sync --group review."))
    app_path = Path(__file__).with_name("review") / "app.py"
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                str(app_path),
                "--server.address",
                "127.0.0.1",
                "--server.headless",
                "true",
                "--browser.gatherUsageStats",
                "false",
            ],
            check=False,
        )
    except KeyboardInterrupt:
        raise typer.Exit(130) from None
    except OSError as exc:
        _fail(exc)
    if result.returncode:
        raise typer.Exit(result.returncode)


@app.command("review-backfill", help="Gắn hash nguồn cho các bản duyệt trước #56.")
def review_backfill(
    book: Annotated[str, typer.Option("--book", help="Mã sách đã qua bước duyệt.")],
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Chỉ thống kê các bản ghi cần cập nhật.")
    ] = False,
) -> None:
    from pydantic import TypeAdapter, ValidationError

    from lms.content.books import BookId
    from lms.content.review.loader import ItemType, ReviewInputError, ReviewSources
    from lms.content.review.store import ReviewError, ReviewStore

    try:
        TypeAdapter(BookId).validate_python(book)
    except ValidationError:
        _fail(ReviewError(f"Mã sách không hợp lệ: {book}."))

    data_dir = get_settings().lms_data_dir
    try:
        sources = ReviewSources(data_dir / "work" / book)
        result = ReviewStore.backfill_source_hashes(
            data_dir / "review" / "review.sqlite", sources, dry_run=dry_run
        )
    except (ReviewInputError, QAError) as exc:
        _fail(exc)
    except OSError:
        _fail(ReviewError(f"Không thể đọc dữ liệu nguồn của sách {book}."))
    except SQLiteError:
        _fail(
            ReviewError(f"Không thể đọc hoặc ghi cơ sở dữ liệu duyệt của sách {book}.")
        )

    counts = ", ".join(f"{kind}={result.by_type[kind]}" for kind in get_args(ItemType))
    action = "Chạy thử, sẽ gắn hash cho" if dry_run else "Đã gắn hash cho"
    typer.echo(
        f"Sách {book}. {action} {result.by_type.total()} dòng ({counts}). "
        f"Thiếu nguồn {result.missing_source} dòng. Bỏ qua {result.already_hashed} dòng đã có hash."
    )


def main() -> None:
    """Emit Vietnamese CLI output in UTF-8, including when it is redirected."""
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    app()
