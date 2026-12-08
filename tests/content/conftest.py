from pathlib import Path

import pymupdf
import pytest
import yaml

from lms.core.config import get_settings

BOOK_ID = "synthetic-b1"
PDF_NAME = "synthetic book (1).pdf"


@pytest.fixture
def catalog_entry() -> dict:
    return {
        "book_id": BOOK_ID,
        "grade": 9,
        "title": "Sách thử nghiệm",
        "file": PDF_NAME,
        "page_offset": 1,
        "toc_pages": [1],
        "glossary_pages": [3],
        "answer_key_pages": None,
        "skip_pages": [2],
        "pilot_chapter": 1,
    }


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, catalog_entry: dict):
    root = tmp_path / "synthetic-library"
    raw_dir = root / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "books.yaml").write_text(
        yaml.safe_dump([catalog_entry], allow_unicode=True), encoding="utf-8"
    )
    with pymupdf.open() as document:
        for number, (width, height) in enumerate(
            ((360, 486), (504, 216), (144, 216)), 1
        ):
            page = document.new_page(width=width, height=height)
            page.insert_text((20, 30), f"Synthetic test page {number}")
        document.save(raw_dir / PDF_NAME)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LMS_DATA_DIR", str(root))
    get_settings.cache_clear()
    try:
        yield root
    finally:
        get_settings.cache_clear()
