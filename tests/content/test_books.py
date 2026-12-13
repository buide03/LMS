from pathlib import Path

import pytest
import yaml

from lms.content.books import BookConfigError, load_book


def test_load_book_catalog_fields(data_root: Path, catalog_entry: dict) -> None:
    book = load_book(data_root, catalog_entry["book_id"])

    assert book.file == (data_root / "raw" / catalog_entry["file"]).resolve()
    assert {
        **book.model_dump(exclude={"kind", "pair"}),
        "file": book.file.name,
    } == catalog_entry
    assert (book.kind, book.pair) == ("textbook", None)


def test_load_book_not_found_or_duplicate(data_root: Path, catalog_entry: dict) -> None:
    with pytest.raises(BookConfigError, match="Không tìm thấy mã sách mystery"):
        load_book(data_root, "mystery")

    (data_root / "raw" / "books.yaml").write_text(
        yaml.safe_dump([catalog_entry, catalog_entry]), encoding="utf-8"
    )
    with pytest.raises(BookConfigError, match="bị trùng"):
        load_book(data_root, catalog_entry["book_id"])


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("- book_id: [", "Danh mục sách không phải YAML hợp lệ"),
        ("- book_id: synthetic-b1", "Cấu hình sách không hợp lệ"),
    ],
)
def test_load_book_invalid_catalog(
    data_root: Path, catalog_entry: dict, contents: str, message: str
) -> None:
    (data_root / "raw" / "books.yaml").write_text(contents, encoding="utf-8")
    with pytest.raises(BookConfigError, match=message):
        load_book(data_root, catalog_entry["book_id"])


def test_book_file_must_be_inside_raw(data_root: Path, catalog_entry: dict) -> None:
    catalog_entry["file"] = "../elsewhere.pdf"
    (data_root / "raw" / "books.yaml").write_text(
        yaml.safe_dump([catalog_entry]), encoding="utf-8"
    )
    with pytest.raises(BookConfigError, match="đường dẫn tương đối"):
        load_book(data_root, catalog_entry["book_id"])
