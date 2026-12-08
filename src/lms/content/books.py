"""Read the book catalog and resolve an input PDF inside its raw directory."""

from pathlib import Path
from typing import Annotated

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
    TypeAdapter,
    ValidationError,
)

BookId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class BookConfigError(Exception):
    """The catalog entry or its input file could not be loaded."""


class BookConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    book_id: BookId
    grade: PositiveInt
    title: Title
    file: Path
    page_offset: int = 0
    toc_pages: list[PositiveInt] = Field(default_factory=list)
    glossary_pages: list[PositiveInt] = Field(default_factory=list)
    answer_key_pages: list[PositiveInt] | None = None
    skip_pages: list[PositiveInt] = Field(default_factory=list)
    pilot_chapter: PositiveInt | None = None


_catalog = TypeAdapter(list[BookConfig])


def load_book(data_dir: Path, book_id: str, *, require_pdf: bool = True) -> BookConfig:
    raw_dir = (data_dir / "raw").resolve()
    catalog_file = raw_dir / "books.yaml"
    try:
        entries = _catalog.validate_python(
            yaml.safe_load(catalog_file.read_text(encoding="utf-8-sig"))
        )
    except FileNotFoundError as exc:
        raise BookConfigError(f"Không tìm thấy danh mục sách: {catalog_file}") from exc
    except (UnicodeError, yaml.YAMLError) as exc:
        raise BookConfigError(
            f"Danh mục sách không phải YAML hợp lệ: {catalog_file}"
        ) from exc
    except ValidationError as exc:
        location = ".".join(str(part) for part in exc.errors()[0]["loc"])
        field = f" (mục {location})" if location else ""
        raise BookConfigError(
            f"Cấu hình sách không hợp lệ{field}: {catalog_file}"
        ) from exc

    matches = [entry for entry in entries if entry.book_id == book_id]
    if not matches:
        raise BookConfigError(f"Không tìm thấy mã sách {book_id} trong {catalog_file}")
    if len(matches) != 1:
        raise BookConfigError(f"Mã sách {book_id} bị trùng trong {catalog_file}")

    book = matches[0]
    pdf_path = (raw_dir / book.file).resolve()
    if book.file.is_absolute() or not pdf_path.is_relative_to(raw_dir):
        raise BookConfigError(
            f"Trường file của sách {book_id} phải là đường dẫn tương đối trong {raw_dir}"
        )
    if require_pdf and not pdf_path.is_file():
        raise BookConfigError(f"Không tìm thấy tệp PDF của sách {book_id}: {pdf_path}")
    return book.model_copy(update={"file": pdf_path})
