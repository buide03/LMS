"""Load generated review items without modifying pipeline artifacts."""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal

from pydantic import TypeAdapter, ValidationError

from lms.content.ocr import OCRArtifact
from lms.content.qa import Finding, read_qa_report, summarize
from lms.content.schemas import (
    AnswerSource,
    BookTree,
    Grading,
    KcProposal,
    Lesson,
    QuestionCheck,
    QuestionItem,
)

ItemType = Literal["page", "lesson_tree", "kc_set", "question"]
Payload = OCRArtifact | BookTree | KcProposal | QuestionItem


class ReviewInputError(ValueError):
    """A generated artifact could not be used for review."""


def page_id(book_id: str, page_no: int) -> str:
    return f"{book_id}:p{page_no:04}"


def book_ids(data_dir: Path) -> list[str]:
    return sorted(
        path.name
        for path in (data_dir / "work").glob("*")
        if (path / "structure" / "tree.json").is_file() or (path / "ocr").is_dir()
    )


def lessons(tree: BookTree | None) -> list[Lesson]:
    return (
        [lesson for chapter in tree.chapters for lesson in chapter.lessons]
        if tree
        else []
    )


def _read[T](path: Path, schema: TypeAdapter[T]) -> T | None:
    try:
        return schema.validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except ValidationError as exc:
        raise ReviewInputError(f"Tệp {path.name} không đúng định dạng.") from exc


class ReviewSources:
    def __init__(self, work: Path) -> None:
        self.work = work
        self.book_id = work.name
        self.tree = _read(work / "structure" / "tree.json", TypeAdapter(BookTree))
        self.pages: dict[int, OCRArtifact] = {}
        self.kcs: dict[str, KcProposal] = {}
        self.questions: dict[str, list[QuestionItem]] = {}
        self.question_checks: dict[str, QuestionCheck] = {}
        self.generated: dict[tuple[ItemType, str], Payload] = {}

        for path in sorted((work / "ocr").glob("p*.json")):
            if not re.fullmatch(r"p[0-9]{4}", path.stem):
                continue
            page = _read(path, TypeAdapter(OCRArtifact))
            if page is None:
                continue
            if path.stem != f"p{page.page_no:04}":
                raise ReviewInputError(
                    f"Số trang trong {path.name} không khớp tên tệp."
                )
            self.pages[page.page_no] = page
            self.generated["page", page_id(self.book_id, page.page_no)] = page

        self.findings: dict[int, list[Finding]] = defaultdict(list)
        report = read_qa_report(work)
        for finding in report:
            if finding.page_no is not None:
                self.findings[finding.page_no].append(finding)
        self.qa_scores = {
            summary.page_no: summary.score for summary in summarize(report)
        }

        if self.tree is None:
            return
        if self.tree.book_id != self.book_id:
            raise ReviewInputError("Cấu trúc không thuộc sách đã chọn.")

        for lesson in lessons(self.tree):
            ref = lesson.lesson_id
            if (
                ("lesson_tree", ref) in self.generated
                or not re.fullmatch(
                    rf"{re.escape(self.book_id)}\.(?:C[0-9]+\.(?:[LP][0-9]+|R)|X[0-9]+)",
                    ref,
                )
                or not 1 <= lesson.page_start <= lesson.page_end <= 9999
            ):
                raise ReviewInputError(
                    f"Mã bài hoặc ranh giới trang không hợp lệ: {ref}."
                )
            self.generated["lesson_tree", ref] = self.tree
            kc = _read(work / "kc" / f"{ref}.json", TypeAdapter(KcProposal))
            if kc is not None:
                if kc.lesson_id != ref:
                    raise ReviewInputError(f"Tệp KC không thuộc bài {ref}.")
                self.kcs[ref] = kc
                self.generated["kc_set", ref] = kc
            items = _read(
                work / "questions" / f"{ref}.json", TypeAdapter(list[QuestionItem])
            )
            self.questions[ref] = items or []
            for question in self.questions[ref]:
                key = ("question", question.question_id)
                if (
                    question.lesson_id != ref
                    or key in self.generated
                    or not re.fullmatch(
                        rf"{re.escape(ref)}\.Q[0-9]{{3}}[a-z]?", question.question_id
                    )
                ):
                    raise ReviewInputError(
                        f"Mã câu hỏi không hợp lệ: {question.question_id}."
                    )
                self.generated[key] = question
            checks = _read(
                work / "questions" / f"{ref}.check.json",
                TypeAdapter(list[QuestionCheck]),
            )
            question_ids = {question.question_id for question in self.questions[ref]}
            for check in checks or []:
                if (
                    check.question_id not in question_ids
                    or check.question_id in self.question_checks
                ):
                    raise ReviewInputError(
                        f"Mã câu kiểm chéo không hợp lệ: {check.question_id}."
                    )
                self.question_checks[check.question_id] = check

    def ordered_pages(self) -> list[int]:
        return sorted(self.pages, key=lambda page: (-self.qa_scores.get(page, 0), page))

    def page_image(self, page_no: int) -> Path:
        return self.work / "pages" / f"p{page_no:04}.png"


def filter_questions(
    questions: Iterable[QuestionItem],
    source: AnswerSource | None,
    verify: bool | None,
    *,
    grading: Grading | None = None,
    checks: Mapping[str, QuestionCheck] | None = None,
    disagreements_only: bool = False,
) -> dict[str, QuestionItem]:
    return {
        item.question_id: item
        for item in questions
        if (source is None or item.answer_source == source)
        and (verify is None or item.needs_verification == verify)
        and (grading is None or item.grading == grading)
        and (
            not disagreements_only
            or (
                checks is not None
                and (check := checks.get(item.question_id)) is not None
                and check.agree is False
            )
        )
    }
