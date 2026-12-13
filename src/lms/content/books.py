"""Read the book catalog and resolve an input PDF inside its raw directory."""

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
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
    kind: Literal["textbook", "theory", "exercises"] = "textbook"
    pair: BookId | None = None
    page_offset: int = 0
    toc_pages: list[PositiveInt] = Field(default_factory=list)
    glossary_pages: list[PositiveInt] = Field(default_factory=list)
    answer_key_pages: list[PositiveInt] | None = None
    skip_pages: list[PositiveInt] = Field(default_factory=list)
    pilot_chapter: PositiveInt | None = None

    @model_validator(mode="after")
    def check_pair(self) -> "BookConfig":
        if (self.kind == "exercises") != (self.pair is not None):
            raise ValueError("Only exercise books require a theory pair")
        return self


_catalog = TypeAdapter(list[BookConfig])


def _read_catalog(catalog_file: Path) -> list[BookConfig]:
    try:
        return _catalog.validate_python(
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


def paired_exercises(data_dir: Path, theory_id: str) -> BookConfig | None:
    matches = [
        entry
        for entry in _read_catalog(data_dir / "raw" / "books.yaml")
        if entry.pair == theory_id
    ]
    if len(matches) > 1:
        raise BookConfigError(
            f"Sách lý thuyết {theory_id} có nhiều sách bài tập ghép cặp."
        )
    return matches[0] if matches else None


def load_book(data_dir: Path, book_id: str, *, require_pdf: bool = True) -> BookConfig:
    raw_dir = (data_dir / "raw").resolve()
    catalog_file = raw_dir / "books.yaml"
    entries = _read_catalog(catalog_file)
    matches = [entry for entry in entries if entry.book_id == book_id]
    if not matches:
        raise BookConfigError(f"Không tìm thấy mã sách {book_id} trong {catalog_file}")
    if len(matches) != 1:
        raise BookConfigError(f"Mã sách {book_id} bị trùng trong {catalog_file}")

    book = matches[0]
    if book.pair is not None:
        targets = [entry for entry in entries if entry.book_id == book.pair]
        if len(targets) != 1 or targets[0].kind != "theory":
            raise BookConfigError(
                f"Sách bài tập {book_id} phải ghép với một sách lý thuyết hợp lệ: {book.pair}."
            )
    pdf_path = (raw_dir / book.file).resolve()
    if book.file.is_absolute() or not pdf_path.is_relative_to(raw_dir):
        raise BookConfigError(
            f"Trường file của sách {book_id} phải là đường dẫn tương đối trong {raw_dir}"
        )
    if require_pdf and not pdf_path.is_file():
        raise BookConfigError(f"Không tìm thấy tệp PDF của sách {book_id}: {pdf_path}")
    return book.model_copy(update={"file": pdf_path})
