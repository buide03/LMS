"""CLI for RAG chunk ingestion."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from sqlalchemy.exc import SQLAlchemyError

from lms.agent.rag.embed import BgeM3Embedder, Embedder, EmbeddingError, FakeEmbedder
from lms.agent.rag.ingest import IngestError, ingest_path
from lms.core.config import get_settings
from lms.core.db import get_session
from lms.core.tracing import span
from lms.core.tracing.persistence import traced_run

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Quản lý kho tri thức RAG cho gia sư AI.",
)


@app.callback()
def _root() -> None:
    """Công cụ dòng lệnh RAG."""


def _fail(message: str) -> NoReturn:
    typer.echo(f"Lỗi: {message}", err=True)
    raise typer.Exit(1) from None


@app.command(help="Chunk và nhúng lesson pack vào bảng aitutor.rag_chunk.")
def ingest(
    pack: Annotated[
        Path,
        typer.Option(
            "--pack",
            help="Đường dẫn tới tệp lesson pack JSON hoặc thư mục chứa lesson packs.",
        ),
    ],
    course: Annotated[
        int,
        typer.Option("--course", min=1, help="Mã khoá học Moodle (courseid)."),
    ],
    solutions: Annotated[
        Path | None,
        typer.Option(
            "--solutions",
            help="Đường dẫn tới tệp solutions.json (tuỳ chọn).",
        ),
    ] = None,
    fake_embedder: Annotated[
        bool,
        typer.Option(
            "--fake-embedder",
            help="Dùng FakeEmbedder (hash 1024 chiều) thay vì bge-m3 thật.",
        ),
    ] = False,
    batch_size: Annotated[
        int,
        typer.Option("--batch-size", min=1, help="Kích thước batch khi nhúng bge-m3."),
    ] = 32,
) -> None:
    try:
        with (
            traced_run(get_settings(), "rag_ingest", courseid=course),
            span(
                "rag.ingest",
                lessons=0,
                inserted=0,
                updated=0,
                skipped=0,
                deleted=0,
                embed_ms=0,
            ),
            get_session() as session,
            session.begin(),
        ):
            embedder: Embedder = (
                FakeEmbedder()
                if fake_embedder
                else BgeM3Embedder(batch_size=batch_size)
            )
            result = ingest_path(
                session,
                embedder,
                course_id=course,
                pack_path=pack,
                solutions_path=solutions,
            )
    except (IngestError, EmbeddingError, ValueError) as exc:
        _fail(str(exc))
    except SQLAlchemyError as exc:
        _fail(f"Lỗi cơ sở dữ liệu khi ingest RAG: {exc}")

    typer.echo(
        f"Đã ingest khoá {result.course_id}: tổng {result.total_chunks} chunk "
        f"(thêm {result.inserted}, giữ nguyên {result.unchanged}, xoá {result.deleted})."
    )


def main() -> None:
    """Emit Vietnamese CLI output in UTF-8, including when redirected."""
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    app()
