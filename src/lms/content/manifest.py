"""Track page artifacts and checkpoint the content pipeline."""

from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

from lms.content.books import BookId
from lms.content.latex import LATEX_UNRECOVERABLE

Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
StepStatus = Literal["pending", "done", "failed"]


class ManifestError(Exception):
    """The requested book's checkpoint could not be loaded."""


class ManifestPage(BaseModel):
    model_config = ConfigDict(extra="allow")

    page_no: PositiveInt
    file: str
    sha256: Digest
    width: PositiveInt
    height: PositiveInt
    steps: dict[str, StepStatus] = Field(
        default_factory=lambda: {"ocr": "pending", "qa": "pending"}
    )
    source_sha256: Digest | None = None
    llm_sha256: Digest | None = None
    error: str | None = None

    @model_validator(mode="after")
    def ensure_step_defaults(self) -> "ManifestPage":
        self.steps.setdefault("ocr", "pending")
        self.steps.setdefault("qa", "pending")
        return self


class OCRBatchPage(BaseModel):
    page_no: PositiveInt
    custom_id: str
    source_sha256: Digest


class OCRBatch(BaseModel):
    batch_id: str
    pages: list[OCRBatchPage]
    prompt_sha: Digest
    schema_sha: Digest
    results_saved: bool = False


class LatexWarning(BaseModel):
    item_id: str
    reason: Literal["latex_unrecoverable"] = LATEX_UNRECOVERABLE
    needs_verification: Literal[True] = True


class ManifestLesson(BaseModel):
    steps: dict[str, StepStatus]
    input_sha256: Digest | None = None
    error: str | None = None
    kc_latex_warnings: list[LatexWarning] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class QuestionWarning(BaseModel):
    question_id: str
    reason: str


class QuestionsLesson(ManifestLesson):
    warnings: list[QuestionWarning] = Field(default_factory=list)
    type_counts: dict[str, int] = Field(default_factory=dict)
    answer_source_counts: dict[str, int] = Field(default_factory=dict)
    grading_counts: dict[str, int] = Field(default_factory=dict)


class KcBatch(BaseModel):
    batch_id: str
    lesson_id: str
    custom_id: str
    input_sha256: Digest
    results_saved: bool = False


class QuestionsBatchItem(BaseModel):
    custom_id: str
    input_sha256: Digest
    attempt: Literal[1, 2]


QuestionTask = Literal["question_extract", "question_solve", "question_solve_check"]


class QuestionsBatch(BaseModel):
    batch_id: str
    task: QuestionTask
    items: list[QuestionsBatchItem]
    results_saved: bool = False


class Manifest(BaseModel):
    model_config = ConfigDict(extra="allow")

    book_id: BookId
    page_count: PositiveInt
    pages: list[ManifestPage] = Field(default_factory=list)
    source_sha256: Digest | None = None
    batch: OCRBatch | None = None
    lessons: dict[str, ManifestLesson] = Field(default_factory=dict)
    kc_batch: KcBatch | None = None
    questions: dict[str, QuestionsLesson] = Field(default_factory=dict)
    questions_batch: QuestionsBatch | None = None

    @model_validator(mode="after")
    def check_page_numbers(self) -> "Manifest":
        numbers = {page.page_no for page in self.pages}
        if len(numbers) != len(self.pages) or any(
            number > self.page_count for number in numbers
        ):
            raise ValueError("Page numbers must be unique and within the PDF")
        return self

    def current_pages(self) -> list[ManifestPage]:
        """Return checkpoints for the current PDF rather than an older revision."""
        return [page for page in self.pages if page.source_sha256 == self.source_sha256]


def read_manifest(path: Path, book_id: str) -> Manifest | None:
    try:
        contents = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        manifest = Manifest.model_validate_json(contents)
    except ValidationError as exc:
        raise ManifestError(f"Manifest không hợp lệ: {path}") from exc
    if manifest.book_id != book_id:
        raise ManifestError(f"Manifest không thuộc sách {book_id}: {path}")
    return manifest


def write_atomic(path: Path, contents: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(contents)
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def write_manifest(path: Path, manifest: Manifest) -> None:
    write_atomic(path, (manifest.model_dump_json(indent=2) + "\n").encode("utf-8"))
