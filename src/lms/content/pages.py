"""Render and checkpoint each page of a source PDF."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

import pymupdf

from lms.content.books import BookConfig
from lms.content.manifest import (
    Manifest,
    ManifestPage,
    read_manifest,
    write_atomic,
    write_manifest,
)

RENDER_DPI = 300
LLM_MAX_SIDE = 1568


class PageRenderError(Exception):
    """The source PDF or one of its page images could not be processed."""


def book_manifest_path(data_dir: Path, book_id: str) -> Path:
    return data_dir / "work" / book_id / "manifest.json"


@contextmanager
def _lock_book(work_dir: Path) -> Iterator[None]:
    """Keep concurrent renderers from publishing mixed page generations."""
    work_dir.mkdir(parents=True, exist_ok=True)
    with (work_dir / ".pages.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise PageRenderError(
                f"Không thể khóa thư mục tách trang: {work_dir}"
            ) from exc
        yield


def _read_cached(path: Path, expected: str | None) -> bytes | None:
    if expected is None:
        return None
    try:
        contents = path.read_bytes()
    except FileNotFoundError:
        return None
    return contents if sha256(contents).hexdigest() == expected else None


def _llm_png(pixmap: pymupdf.Pixmap, full_png: bytes) -> bytes:
    long_side = max(pixmap.width, pixmap.height)
    if long_side <= LLM_MAX_SIDE:
        return full_png
    scale = LLM_MAX_SIDE / long_side
    width = max(1, round(pixmap.width * scale))
    height = max(1, round(pixmap.height * scale))
    return pymupdf.Pixmap(pixmap, width, height).tobytes("png")


def _prepare_page(
    document: pymupdf.Document,
    page_no: int,
    work_dir: Path,
    source_sha256: str,
    previous: ManifestPage | None,
) -> ManifestPage:
    relative_path = Path("pages") / f"p{page_no:04}.png"
    full_path = work_dir / relative_path
    llm_path = full_path.with_suffix(".llm.png")
    if (
        previous
        and previous.source_sha256 == source_sha256
        and previous.file == relative_path.as_posix()
    ):
        cached = _read_cached(full_path, previous.sha256)
        if cached is not None:
            if _read_cached(llm_path, previous.llm_sha256) is not None:
                return previous
            preview = _llm_png(pymupdf.Pixmap(cached), cached)
            write_atomic(llm_path, preview)
            return previous.model_copy(
                update={"llm_sha256": sha256(preview).hexdigest()}
            )

    try:
        pixmap = document.load_page(page_no - 1).get_pixmap(dpi=RENDER_DPI)
        full_png = pixmap.tobytes("png")
        preview = _llm_png(pixmap, full_png)
    except (RuntimeError, pymupdf.mupdf.FzErrorBase) as exc:
        raise PageRenderError(f"Không thể tạo ảnh trang PDF số {page_no}.") from exc

    write_atomic(full_path, full_png)
    write_atomic(llm_path, preview)
    fields = {
        "file": relative_path.as_posix(),
        "sha256": sha256(full_png).hexdigest(),
        "width": pixmap.width,
        "height": pixmap.height,
        "source_sha256": source_sha256,
        "llm_sha256": sha256(preview).hexdigest(),
    }
    if previous and previous.sha256 == fields["sha256"]:
        return previous.model_copy(update=fields)
    return ManifestPage(page_no=page_no, **fields)


def _render_document(
    document: pymupdf.Document, path: Path, book_id: str, source_sha256: str
) -> Manifest:
    manifest = read_manifest(path, book_id)
    if manifest is None:
        manifest = Manifest(
            book_id=book_id, page_count=document.page_count, source_sha256=source_sha256
        )
        write_manifest(path, manifest)
    elif (
        manifest.source_sha256 != source_sha256
        or manifest.page_count != document.page_count
    ):
        # Retain old records so unchanged page images keep their downstream states after a restart.
        manifest.source_sha256 = source_sha256
        manifest.page_count = document.page_count
        manifest.pages = [
            page for page in manifest.pages if page.page_no <= manifest.page_count
        ]
        write_manifest(path, manifest)

    pages = {page.page_no: page for page in manifest.pages}
    for page_no in range(1, document.page_count + 1):
        previous = pages.get(page_no)
        page = _prepare_page(document, page_no, path.parent, source_sha256, previous)
        if page is previous:
            continue
        pages[page_no] = page
        manifest.pages = [pages[number] for number in sorted(pages)]
        write_manifest(path, manifest)
    return manifest


def render_book(book: BookConfig, data_dir: Path) -> Manifest:
    path = book_manifest_path(data_dir, book.book_id)
    with _lock_book(path.parent):
        try:
            # Render the same PDF snapshot used to compute the cache key.
            source = book.file.read_bytes()
        except FileNotFoundError as exc:
            raise PageRenderError(f"Không tìm thấy tệp PDF: {book.file}") from exc
        try:
            document = pymupdf.open(stream=source, filetype="pdf")
        except RuntimeError as exc:
            raise PageRenderError(
                f"Tệp PDF bị hỏng hoặc không hợp lệ: {book.file}"
            ) from exc
        with document:
            if document.needs_pass:
                raise PageRenderError(f"Tệp PDF cần mật khẩu để mở: {book.file}")
            if not document.is_pdf or document.is_repaired or not document.page_count:
                raise PageRenderError(f"Tệp PDF bị hỏng hoặc không hợp lệ: {book.file}")
            return _render_document(
                document, path, book.book_id, sha256(source).hexdigest()
            )
