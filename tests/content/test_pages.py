from hashlib import sha256
from pathlib import Path

import pymupdf
import pytest

from lms.content import pages
from lms.content.books import load_book
from lms.content.manifest import read_manifest, write_manifest


@pytest.fixture
def render_calls(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    original = pymupdf.Page.get_pixmap
    calls = []

    def track(page: pymupdf.Page, **kwargs) -> pymupdf.Pixmap:
        assert kwargs["dpi"] == 300
        calls.append(page.number + 1)
        return original(page, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_pixmap", track)
    return calls


def test_render_outputs_and_reuses_all_unchanged_pages(
    data_root: Path, catalog_entry: dict, render_calls: list[int]
) -> None:
    book = load_book(data_root, catalog_entry["book_id"])
    result = pages.render_book(book, data_root)
    path = pages.book_manifest_path(data_root, book.book_id)
    assert read_manifest(path, book.book_id) == result
    assert result.page_count == 3
    assert result.source_sha256 == sha256(book.file.read_bytes()).hexdigest()
    assert render_calls == [1, 2, 3]

    for number, page in enumerate(result.pages, 1):
        assert page.page_no == number
        assert page.file == f"pages/p{number:04}.png"
        full = path.parent / page.file
        reduced = full.with_suffix(".llm.png")
        full_image = pymupdf.Pixmap(full)
        reduced_image = pymupdf.Pixmap(reduced)
        assert (full_image.xres, full_image.yres) == (300, 300)
        assert (page.width, page.height) == (full_image.width, full_image.height)
        assert page.sha256 == sha256(full.read_bytes()).hexdigest()
        assert page.llm_sha256 == sha256(reduced.read_bytes()).hexdigest()
        assert page.steps == {"ocr": "pending", "qa": "pending"}
        assert max(reduced_image.width, reduced_image.height) == min(
            max(full_image.width, full_image.height), 1568
        )
        assert reduced_image.width / reduced_image.height == pytest.approx(
            full_image.width / full_image.height, rel=0.001
        )

    result.pages[0].steps["ocr"] = "done"
    write_manifest(path, result)
    manifest_bytes = path.read_bytes()

    assert pages.render_book(book, data_root) == result
    assert path.read_bytes() == manifest_bytes
    assert render_calls == [1, 2, 3]


def test_cache_recovers_missing_or_changed_artifacts(
    data_root: Path, catalog_entry: dict, render_calls: list[int]
) -> None:
    book = load_book(data_root, catalog_entry["book_id"])
    original = pages.render_book(book, data_root)
    path = pages.book_manifest_path(data_root, book.book_id)
    (path.parent / "pages/p0001.png").write_bytes(b"unexpected replacement")
    (path.parent / "pages/p0002.llm.png").unlink()
    (path.parent / "pages/p0003.llm.png").write_bytes(b"unexpected replacement")
    render_calls.clear()

    assert pages.render_book(book, data_root) == original
    assert render_calls == [1]
    for page in original.pages:
        full = path.parent / page.file
        assert sha256(full.read_bytes()).hexdigest() == page.sha256
        assert (
            sha256(full.with_suffix(".llm.png").read_bytes()).hexdigest()
            == page.llm_sha256
        )


def test_pdf_change_resets_only_changed_page_steps(
    data_root: Path, catalog_entry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = load_book(data_root, catalog_entry["book_id"])
    original = pages.render_book(book, data_root)
    path = pages.book_manifest_path(data_root, book.book_id)
    for page in original.pages:
        page.steps["ocr"] = "done"
    write_manifest(path, original)

    with pymupdf.open(book.file) as document:
        document[1].insert_text((20, 52), "Changed synthetic page")
        document.saveIncr()

    render = pymupdf.Page.get_pixmap
    calls = []

    def interrupt(page: pymupdf.Page, **kwargs) -> pymupdf.Pixmap:
        calls.append(page.number + 1)
        if calls == [1, 2]:
            raise RuntimeError("synthetic render interruption")
        return render(page, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_pixmap", interrupt)
    with pytest.raises(pages.PageRenderError, match="trang PDF số 2"):
        pages.render_book(book, data_root)
    checkpoint = read_manifest(path, book.book_id)
    assert [page.page_no for page in checkpoint.current_pages()] == [1]

    updated = pages.render_book(book, data_root)
    assert updated.source_sha256 != original.source_sha256
    assert calls == [1, 2, 2, 3]
    assert [page.steps["ocr"] for page in updated.pages] == ["done", "pending", "done"]
    assert updated.pages[0].sha256 == original.pages[0].sha256
    assert updated.pages[1].sha256 != original.pages[1].sha256
    assert updated.pages[2].sha256 == original.pages[2].sha256


def test_render_resumes_after_an_interruption(
    data_root: Path, catalog_entry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = load_book(data_root, catalog_entry["book_id"])
    original = pymupdf.Page.get_pixmap
    calls = []

    def interrupt(page: pymupdf.Page, **kwargs) -> pymupdf.Pixmap:
        calls.append(page.number + 1)
        if calls == [1, 2]:
            raise RuntimeError("synthetic render failure")
        return original(page, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_pixmap", interrupt)
    with pytest.raises(pages.PageRenderError, match="trang PDF số 2"):
        pages.render_book(book, data_root)

    path = pages.book_manifest_path(data_root, book.book_id)
    checkpoint = read_manifest(path, book.book_id)
    assert checkpoint.page_count == 3
    assert [page.page_no for page in checkpoint.current_pages()] == [1]
    assert [page.page_no for page in pages.render_book(book, data_root).pages] == [
        1,
        2,
        3,
    ]
    assert calls == [1, 2, 2, 3]


def test_render_refuses_overlapping_writers(
    data_root: Path, catalog_entry: dict
) -> None:
    book = load_book(data_root, catalog_entry["book_id"])
    work_dir = pages.book_manifest_path(data_root, book.book_id).parent
    with (
        pages._lock_book(work_dir),
        pytest.raises(pages.PageRenderError, match="Không thể khóa"),
    ):
        pages.render_book(book, data_root)
    assert len(pages.render_book(book, data_root).pages) == 3
