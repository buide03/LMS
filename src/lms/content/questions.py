"""Extract textbook questions and resolve their answers in source order."""

import json
import logging
import re
from base64 import b64encode
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache, partial
from hashlib import sha1, sha256
from html import escape
from importlib.resources import files
from pathlib import Path
from time import monotonic, sleep
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from lms.content.books import BookConfig
from lms.content.figures import _FigureAsset, _Sidecar
from lms.content.manifest import (
    Manifest,
    QuestionsBatch,
    QuestionsBatchItem,
    QuestionsLesson,
    QuestionWarning,
    read_manifest,
    write_atomic,
    write_manifest,
)
from lms.content.ocr import DEFAULT_BATCH_TIMEOUT, DEFAULT_POLL_INTERVAL, OCRArtifact
from lms.content.pages import _lock_book, book_manifest_path
from lms.content.schemas import (
    Answer,
    Block,
    BookTree,
    Chapter,
    Choice,
    Difficulty,
    KcProposal,
    Lesson,
    QuestionItem,
    QuestionType,
    Source,
    check_choices,
    check_question_answer,
)
from lms.core import llm
from lms.core.config import Effort, get_settings

EXTRACT = "question_extract"
SOLVE = "question_solve"
STEP = "questions"
QUESTION_KINDS = {"example", "practice", "application", "question", "exercise"}
CONTEXT_KINDS = {"heading", "figure", "paragraph", "formula", "table"}
SOLUTION = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+)?[*_]*Giải[*_]*[ \t]*[:.]?[ \t]*[*_]*[ \t]*\r?$",
    re.IGNORECASE | re.MULTILINE,
)
SOLUTION_PREFIX = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+)?[*_]*Giải[*_]*[ \t]*[:.][*_]*[ \t]*",
    re.IGNORECASE | re.MULTILINE,
)
ANSWER_IN_STEM = re.compile(
    r"\b(?:Đáp án|Đáp số|Lời giải)[*_]*[ \t]*:"
    r"|^[ \t]*(?:#{1,6}[ \t]+)?[*_]*(?:Đáp án|Đáp số|Lời giải)[*_]*[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
KEY_LABEL = re.compile(
    r"^(?:Bài[ \t]+)?([0-9]+(?:\.[0-9]+)+)"
    r"(?:[ \t]*([a-z])\)?)?(?=$|[\s:.*_)–—-])",
    re.IGNORECASE,
)
KEY_PART = re.compile(r"(?:^|[\n;])[ \t]*([a-z])\)[ \t]*", re.IGNORECASE)
QUESTION_LIST = TypeAdapter(list[QuestionItem])
NO_ANSWER = Answer(kind="none", value=None, tolerance=None)
logger = logging.getLogger(__name__)


class QuestionsError(Exception):
    """Question extraction could not proceed or finish in this invocation."""


class ExtractedQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    block_ids: list[str]
    label: str | None
    group: str | None
    part: str | None
    type: QuestionType
    stem_md: str
    choices: list[Choice]
    book_answer: Answer | None
    kc_codes: list[str]
    difficulty: Difficulty
    figure_block_ids: list[str]


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    items: list[ExtractedQuestion]


class Solution(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    answer: Answer
    solution_md: str


@dataclass(frozen=True)
class LessonInput:
    blocks: dict[str, Block]
    figures: dict[str, _FigureAsset]
    solutions: dict[str, str]
    kc_codes: set[str]
    message: str


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _tag(name: str, data: object) -> str:
    return f"<{name}>{escape(_json(data), quote=False)}</{name}>"


def _read_page(work: Path, page_no: int) -> tuple[OCRArtifact, bytes]:
    name = f"p{page_no:04}.json"
    try:
        contents = (work / "ocr" / name).read_bytes()
        page = OCRArtifact.model_validate_json(contents)
    except (FileNotFoundError, ValidationError) as exc:
        raise QuestionsError(f"Thiếu OCR hợp lệ tại {name}.") from exc
    if page.page_no != page_no:
        raise QuestionsError(f"Số trang OCR không khớp tại {name}.")
    return page, contents


def _figures(work: Path, page_no: int, contents: bytes) -> list[_FigureAsset]:
    try:
        sidecar = _Sidecar.model_validate_json(
            (work / "ocr" / f"p{page_no:04}.assets.json").read_bytes()
        )
    except FileNotFoundError:
        return []
    except ValidationError:
        logger.warning("Sidecar hình trang %d không hợp lệ.", page_no)
        return []
    if sidecar.source_sha256 != sha256(contents).hexdigest():
        logger.warning(
            "Sidecar hình trang %d đã cũ. Hãy chạy lại bước figures.", page_no
        )
        return []
    return sidecar.figures


def _lesson_input(
    work: Path,
    chapter: Chapter,
    lesson: Lesson,
    read_page: Callable[[int], tuple[OCRArtifact, bytes]],
    read_kcs: Callable[[str], dict[str, str]],
) -> LessonInput:
    sections = {
        block_id: section.title
        for section in lesson.sections
        for block_id in section.block_ids
    }
    if any(not re.fullmatch(r"p[0-9]{4}-b[0-9]{2}", key) for key in sections):
        raise QuestionsError("Mã block trong tree.json không hợp lệ.")
    pages = sorted({int(key[1:5]) for key in sections})
    blocks = {}
    figures = {}
    for number in pages:
        page, contents = read_page(number)
        blocks.update(
            (block.id, block) for block in page.blocks if block.id in sections
        )
        figures.update(
            (figure.block_id, figure)
            for figure in _figures(work, number, contents)
            if figure.block_id in blocks
            and blocks[figure.block_id].kind == "figure"
            and figure.asset == f"figures/{figure.block_id}.png"
        )
    if sections.keys() - blocks.keys():
        raise QuestionsError("tree.json tham chiếu block không có trong OCR.")

    kcs = {}
    if lesson.lesson_type in {"practice", "chapter_review"}:
        for unit in chapter.lessons:
            if unit.lesson_type == "lesson":
                kcs.update(read_kcs(unit.lesson_id))
    elif lesson.lesson_type == "lesson":
        kcs = read_kcs(lesson.lesson_id)

    rows = []
    solution_parts: dict[str, list[str]] = {}
    example_id = None
    for block_id, block in blocks.items():
        text = block.text_md
        if block.kind in QUESTION_KINDS or block.kind == "heading":
            example_id = None
        if example_id is not None:
            if example_id in solution_parts:
                solution_parts[example_id].append(text.strip() or block.alt_text or "")
                continue
            start = text.lstrip()
            if marker := SOLUTION.match(start) or SOLUTION_PREFIX.match(start):
                solution_parts[example_id] = [start[marker.end() :].strip()]
                continue
            example_id = None
        if block.kind not in QUESTION_KINDS | CONTEXT_KINDS:
            continue
        if block.kind == "example":
            if marker := SOLUTION.search(text):
                solution_parts[block_id] = [text[marker.end() :].strip()]
                text = text[: marker.start()].rstrip()
            else:
                example_id = block_id
        rows.append(
            {
                "block_id": block_id,
                "kind": block.kind,
                "section": sections[block_id],
                "label": block.label,
                "text_md": text,
                "alt_text": block.alt_text,
                "asset": figures[block_id].asset if block_id in figures else None,
            }
        )
    solutions = {
        key: solution
        for key, parts in solution_parts.items()
        if (solution := "\n\n".join(filter(None, parts)))
    }
    for row in rows:
        row["book_solution"] = solutions.get(row["block_id"])
    return LessonInput(
        blocks,
        figures,
        solutions,
        set(kcs),
        "\n".join([_tag("blocks", rows), _tag("kcs", kcs)]),
    )


def _read_kcs(work: Path, lesson_id: str) -> dict[str, str]:
    try:
        proposal = KcProposal.model_validate_json(
            (work / "kc" / f"{lesson_id}.json").read_bytes()
        )
        if proposal.lesson_id == lesson_id:
            return {kc.code: kc.name for kc in proposal.kcs}
    except (FileNotFoundError, ValidationError):
        pass
    logger.warning("Thiếu KC hợp lệ cho %s. Tiếp tục với các KC hiện có.", lesson_id)
    return {}


def _split_key_label(text: str) -> tuple[str, str, str] | None:
    cleaned = text.strip().lstrip("*_")
    if match := KEY_LABEL.match(cleaned):
        number, part = match.groups()
        return number, (part or "").lower(), cleaned[match.end() :].lstrip(" \t*_:.)–—")
    return None


def _read_answer_key(
    pages: list[int], read_page: Callable[[int], tuple[OCRArtifact, bytes]]
) -> dict[tuple[str, str], set[str]]:
    answers: dict[tuple[str, str], set[str]] = {}
    for page_no in pages:
        try:
            page, _ = read_page(page_no)
        except QuestionsError as exc:
            logger.warning("%s Bỏ qua trang đáp số này.", exc)
            continue
        for block in page.blocks:
            if block.kind not in {"answer_key", "paragraph", "exercise", "table"}:
                continue
            entries = []
            label = _split_key_label(block.label or "")
            current = label
            for line in block.text_md.splitlines():
                entry = _split_key_label(line)
                if (
                    label
                    and entry
                    and not entry[2]
                    and re.fullmatch(r"[0-9]+\.[0-9]+", line.strip())
                    and entry[:2] != label[:2]
                ):
                    entry = None
                if entry and (not current or entry[:2] != current[:2] or entry[2]):
                    if current:
                        entries.append(current)
                    current = entry
                elif current and not entry:
                    current = (*current[:2], f"{current[2]}\n{line}".strip())
            if current:
                entries.append(current)
            for number, part, text in entries:
                parts = list(KEY_PART.finditer(text))
                if parts:
                    prefix = text[: parts[0].start()].strip()
                    if part and prefix:
                        answers.setdefault((number, part), set()).add(prefix)
                    for index, match in enumerate(parts):
                        end = (
                            parts[index + 1].start()
                            if index + 1 < len(parts)
                            else len(text)
                        )
                        value = text[match.end() : end].strip()
                        if value:
                            answers.setdefault((number, match[1].lower()), set()).add(
                                value
                            )
                elif text:
                    answers.setdefault((number, part), set()).add(text)
    return answers


def _book_key_answer(
    answers: dict[tuple[str, str], set[str]], item: ExtractedQuestion, label: str | None
) -> Answer | None:
    if not (key := _split_key_label(label or "")):
        return None
    number, label_part, _ = key
    values = answers.get((number, item.part or label_part), set())
    if len(values) != 1:
        return None
    value = next(iter(values)).strip()
    if item.type in {"mcq", "numeric"}:
        value = value.rstrip(".;").strip("*_$ ").strip()
    try:
        if item.type == "mcq":
            match = re.fullmatch(r"([A-Z])(?:\s*[.)])?", value)
            if match and match[1] in {choice.key for choice in item.choices}:
                return Answer(kind="choice", value=match[1], tolerance=None)
        elif item.type == "numeric":
            return Answer(kind="numeric", value=value, tolerance=None)
        else:
            return Answer(kind="text", value=value, tolerance=None)
    except ValidationError:
        return None
    return None


def _validate_extraction(source: LessonInput, extraction: Extraction) -> None:
    if not extraction.items and any(
        block.kind in QUESTION_KINDS and block.text_md.strip()
        for block in source.blocks.values()
    ):
        raise ValueError("Cần tách câu hỏi từ các block có đề.")
    groups: dict[str, set[str]] = {}
    for index, item in enumerate(extraction.items, 1):
        block_ids = set(item.block_ids)
        if (
            block_ids - source.blocks.keys()
            or not any(source.blocks[key].kind in QUESTION_KINDS for key in block_ids)
            or any(source.blocks[key].kind == "activity" for key in block_ids)
        ):
            raise ValueError(f"Câu {index} cần block_ids thuộc bài và chứa đề hợp lệ.")
        if source.kc_codes and set(item.kc_codes) - source.kc_codes:
            raise ValueError(f"Câu {index} chứa mã KC ngoài danh sách.")
        if set(item.figure_block_ids) - source.figures.keys():
            raise ValueError(f"Câu {index} tham chiếu hình ngoài danh sách asset.")
        book_solution = "\n\n".join(
            source.solutions[key] for key in item.block_ids if key in source.solutions
        )
        if (
            not item.stem_md.strip()
            or SOLUTION.search(item.stem_md)
            or SOLUTION_PREFIX.search(item.stem_md)
            or ANSWER_IN_STEM.search(item.stem_md)
            or (book_solution and item.stem_md.strip() == book_solution)
        ):
            raise ValueError(f"stem_md của câu {index} chỉ được chứa đề.")
        if item.group is not None or item.part is not None:
            if not item.group or not item.part or not re.fullmatch(r"[a-z]", item.part):
                raise ValueError(f"Câu {index} cần group và chữ cái part hợp lệ.")
            parts = groups.setdefault(item.group, set())
            if item.part in parts:
                raise ValueError(f"Câu {index} bị trùng part trong group.")
            parts.add(item.part)
        check_choices(item.type, item.choices)
        if item.book_answer and item.book_answer.kind != "none" and book_solution:
            check_question_answer(item.type, item.choices, item.book_answer)
        elif book_solution and item.type in {"mcq", "numeric"}:
            raise ValueError(f"Cần đọc đáp án của câu {index} từ phần Giải trong sách.")
    if any(len(parts) < 2 for parts in groups.values()):
        raise ValueError("Mỗi group cần ít nhất hai ý.")


def _questions(
    lesson_id: str,
    source: LessonInput,
    extraction: Extraction,
    answer_key: dict[tuple[str, str], set[str]],
) -> list[QuestionItem]:
    order = {key: index for index, key in enumerate(source.blocks)}
    groups: dict[str, str] = {}
    items = []
    sorted_items = sorted(
        extraction.items,
        key=lambda item: min(
            order[key]
            for key in item.block_ids
            if source.blocks[key].kind in QUESTION_KINDS
        ),
    )
    for number, item in enumerate(sorted_items, 1):
        block_ids = sorted(set(item.block_ids), key=order.__getitem__)
        first = next(
            source.blocks[key]
            for key in block_ids
            if source.blocks[key].kind in QUESTION_KINDS
        )
        label = item.label or first.label
        solution = "\n\n".join(
            source.solutions[key] for key in block_ids if key in source.solutions
        )
        answer = item.book_answer if solution else None
        answer_source = "none"
        if solution:
            if answer is None or answer.kind == "none":
                answer = Answer(kind="text", value=solution, tolerance=None)
            answer_source = "book_solution"
        elif answer := _book_key_answer(
            answer_key, item, label if _split_key_label(label or "") else first.label
        ):
            answer_source = "book_answer_key"
        group_id = None
        if item.group:
            group_id = groups.setdefault(
                item.group, f"{lesson_id}.G{len(groups) + 1:03}"
            )
        if item.part and (key := _split_key_label(label or "")) and not key[1]:
            label = f"{label}{item.part}"
        items.append(
            QuestionItem(
                question_id=f"{lesson_id}.Q{number:03}",
                group_id=group_id,
                lesson_id=lesson_id,
                source=Source(
                    kind=first.kind,
                    page_no=int(first.id[1:5]),
                    block_ids=block_ids,
                    label=label,
                ),
                type=item.type,
                stem_md=item.stem_md.strip(),
                choices=item.choices,
                answer=answer or NO_ANSWER,
                solution_md=solution or None,
                answer_source=answer_source,
                needs_verification=False,
                kc_codes=list(dict.fromkeys(item.kc_codes)) if source.kc_codes else [],
                difficulty=item.difficulty,
                figure_assets=list(
                    dict.fromkeys(
                        source.figures[key].asset for key in item.figure_block_ids
                    )
                ),
            )
        )
    return items


def _solved_type(item: QuestionItem, answer: Answer) -> QuestionType:
    if item.type == "numeric" and answer.kind in {"expression", "text"}:
        return "short"
    return item.type


def _validate_solution(item: QuestionItem, solution: Solution) -> None:
    if solution.answer.kind == "none" or not solution.solution_md.strip():
        raise ValueError("Cần đáp án và lời giải từng bước.")
    check_question_answer(
        _solved_type(item, solution.answer), item.choices, solution.answer
    )


def _solve_parts(
    work: Path, source: LessonInput, item: QuestionItem
) -> list[llm.TextPart | llm.ImagePart]:
    figures = [
        figure
        for figure in source.figures.values()
        if figure.asset in item.figure_assets
    ]
    problem = item.model_dump(include={"type", "stem_md", "choices"})
    problem["figures"] = [
        {"asset": figure.asset, "alt_text": source.blocks[figure.block_id].alt_text}
        for figure in figures
    ]
    parts: list[llm.TextPart | llm.ImagePart] = [
        llm.TextPart(_tag("question", problem))
    ]
    for figure in figures:
        try:
            contents = (work / figure.asset).read_bytes()
        except FileNotFoundError:
            contents = None
        if contents is None or sha256(contents).hexdigest() != figure.sha256:
            logger.warning(
                "Thiếu ảnh hợp lệ cho câu %s: %s.", item.question_id, figure.asset
            )
            continue
        parts.append(llm.ImagePart("image/png", b64encode(contents).decode("ascii")))
    return parts


@dataclass(frozen=True)
class Task[Output: BaseModel]:
    name: Literal["question_extract", "question_solve"]
    prompt: str
    effort: Effort
    model: type[Output]
    version: str


def _task[Output: BaseModel](
    name: Literal["question_extract", "question_solve"], model: type[Output]
) -> Task[Output]:
    prompt = (
        files("lms.content")
        .joinpath("prompts", f"{name}_vi.md")
        .read_text(encoding="utf-8")
    )
    effort = get_settings().effort_for(name)
    version = _digest([prompt, model.model_json_schema(), effort])
    return Task(name, prompt, effort, model, version)


def _digest(data: object) -> str:
    return sha256(_json(data).encode()).hexdigest()


@dataclass(frozen=True)
class Job[Output: BaseModel]:
    parts: list[llm.TextPart | llm.ImagePart]
    check: Callable[[Output], None]


@dataclass(frozen=True)
class JobFailure:
    reason: str
    invalid_output: bool


class SavedResult(BaseModel):
    attempt: Literal[1, 2]
    output: dict | None = None
    error: str | None = None
    retryable: bool = False


def _cache_path(work: Path, task: str, digest: str) -> Path:
    return work / STEP / "cache" / task / f"{digest}.json"


def _read_result(path: Path) -> SavedResult | None:
    try:
        return SavedResult.model_validate_json(path.read_bytes())
    except (FileNotFoundError, ValidationError):
        return None


def _save_result(path: Path, result: SavedResult) -> None:
    write_atomic(path, (result.model_dump_json() + "\n").encode())


def _record(path: Path, attempt: Literal[1, 2], parse: Callable[[], BaseModel]) -> None:
    try:
        output = parse()
    except (llm.LLMParseError, ValidationError):
        result = SavedResult(
            attempt=attempt,
            error="Kết quả sai kiểu dữ liệu hoặc thiếu trường bắt buộc.",
            retryable=True,
        )
    except llm.LLMError as exc:
        reason = type(exc).__name__
        if isinstance(exc, llm.LLMBatchItemNotCompleted):
            reason = f"{reason} ({exc.status})"
        result = SavedResult(attempt=attempt, error=f"Lỗi LLM: {reason}.")
    else:
        result = SavedResult(attempt=attempt, output=output.model_dump(mode="json"))
    _save_result(path, result)


@dataclass
class Checkpoint:
    path: Path
    manifest: Manifest
    timeout: float
    interval: float

    def finish_batch(self) -> None:
        batch = self.manifest.questions_batch
        if batch is None:
            return
        if not batch.results_saved:
            deadline = monotonic() + self.timeout
            while True:
                try:
                    results = llm.batch_results(batch.batch_id)
                    break
                except llm.LLMBatchPending:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise QuestionsError(
                            f"Hết thời gian chờ batch {batch.batch_id}. Chạy lại questions để tiếp tục."
                        ) from None
                    sleep(min(self.interval, remaining))
            if results.keys() != {item.custom_id for item in batch.items}:
                raise QuestionsError(
                    f"Kết quả batch {batch.batch_id} không khớp manifest."
                )
            model = Extraction if batch.task == EXTRACT else Solution
            for item in batch.items:
                path = _cache_path(self.path.parent, batch.task, item.input_sha256)
                if (saved := _read_result(path)) and saved.attempt >= item.attempt:
                    continue
                _record(
                    path,
                    item.attempt,
                    partial(llm.parse_batch_result, results[item.custom_id], model),
                )
            batch.results_saved = True
            write_manifest(self.path, self.manifest)
        llm.batch_cleanup(batch.batch_id)
        self.manifest.questions_batch = None
        write_manifest(self.path, self.manifest)

    def run[Output: BaseModel](
        self, task: Task[Output], jobs: dict[str, Job[Output]], *, sync: bool
    ) -> tuple[dict[str, Output], dict[str, JobFailure]]:
        outputs = {}
        errors = {}
        digests = {
            ref: _digest(
                [
                    task.version,
                    ref,
                    [
                        part.text if isinstance(part, llm.TextPart) else part.data_b64
                        for part in job.parts
                    ],
                ]
            )
            for ref, job in jobs.items()
        }
        pending = dict(jobs)
        while pending:
            requests = []
            entries = []
            for ref, job in list(pending.items()):
                digest = digests[ref]
                path = _cache_path(self.path.parent, task.name, digest)
                feedback = None
                attempt: Literal[1, 2] = 1
                if saved := _read_result(path):
                    feedback = saved.error
                    retryable = saved.retryable
                    if saved.output is not None:
                        try:
                            output = task.model.model_validate(saved.output)
                            job.check(output)
                        except ValueError as exc:
                            feedback = (
                                "Kết quả không hợp lệ theo schema."
                                if isinstance(exc, ValidationError)
                                else str(exc)
                            )
                            retryable = True
                        else:
                            outputs[ref] = output
                            pending.pop(ref)
                            continue
                    if saved.attempt == 2 or not retryable:
                        errors[ref] = JobFailure(
                            reason=feedback or "Không nhận được kết quả.",
                            invalid_output=retryable,
                        )
                        if task.name != SOLVE or not retryable:
                            path.unlink(missing_ok=True)
                        pending.pop(ref)
                        continue
                    attempt = 2
                parts = list(job.parts)
                if feedback:
                    parts.append(
                        llm.TextPart(f"Lỗi kiểm tra cần sửa:\n{escape(feedback)}")
                    )
                messages = [llm.Message("user", parts)]
                if sync:
                    _record(
                        path,
                        attempt,
                        partial(
                            llm.parse,
                            task.name,
                            system=task.prompt,
                            messages=messages,
                            output_model=task.model,
                            effort=task.effort,
                            ref=ref,
                        ),
                    )
                else:
                    custom_id = f"{task.name}_{sha1(ref.encode(), usedforsecurity=False).hexdigest()[:16]}"
                    requests.append(
                        llm.BatchRequest(
                            custom_id=custom_id,
                            system=task.prompt,
                            messages=messages,
                            output_model=task.model,
                            effort=task.effort,
                            ref=ref,
                        )
                    )
                    entries.append(
                        QuestionsBatchItem(
                            custom_id=custom_id, input_sha256=digest, attempt=attempt
                        )
                    )
            if requests:
                batch_id = llm.batch_submit(task.name, requests)
                self.manifest.questions_batch = QuestionsBatch(
                    batch_id=batch_id, task=task.name, items=entries
                )
                write_manifest(self.path, self.manifest)
                self.finish_batch()
        return outputs, errors


def _load_tree(work: Path, book_id: str) -> BookTree:
    try:
        tree = BookTree.model_validate_json(
            (work / "structure" / "tree.json").read_bytes()
        )
    except (FileNotFoundError, ValidationError) as exc:
        raise QuestionsError(
            "Thiếu tree.json hợp lệ. Hãy chạy bước structure trước."
        ) from exc
    if tree.book_id != book_id:
        raise QuestionsError(f"tree.json không thuộc sách {book_id}.")
    lesson_ids = [
        lesson.lesson_id for chapter in tree.chapters for lesson in chapter.lessons
    ]
    if len(set(lesson_ids)) != len(lesson_ids) or any(
        not re.fullmatch(
            rf"{re.escape(book_id)}\.(?:C[0-9]+\.(?:[LP][0-9]+|R)|X[0-9]+)", ref
        )
        for ref in lesson_ids
    ):
        raise QuestionsError("Mã bài học trong tree.json không hợp lệ hoặc bị trùng.")
    return tree


def run_questions(
    book: BookConfig,
    data_dir: Path,
    *,
    lesson_id: str | None = None,
    sync: bool = False,
    timeout: float = DEFAULT_BATCH_TIMEOUT,
    interval: float = DEFAULT_POLL_INTERVAL,
) -> dict[str, QuestionsLesson]:
    """Publish complete question lists while retaining completed calls for resume."""
    path = book_manifest_path(data_dir, book.book_id)
    work = path.parent
    with _lock_book(work):
        tree = _load_tree(work, book.book_id)
        selected = [
            (chapter, lesson)
            for chapter in tree.chapters
            for lesson in chapter.lessons
            if lesson_id is None or lesson_id == lesson.lesson_id
        ]
        if not selected:
            if lesson_id is not None:
                raise QuestionsError(f"Không tìm thấy bài học {lesson_id}.")
            return {}
        manifest = read_manifest(path, book.book_id) or Manifest(
            book_id=book.book_id, page_count=max(unit.page_end for _, unit in selected)
        )
        checkpoint = Checkpoint(path, manifest, timeout, interval)
        checkpoint.finish_batch()

        read_page = cache(partial(_read_page, work))
        read_kcs = cache(partial(_read_kcs, work))
        extract_task = _task(EXTRACT, Extraction)
        solve_task = _task(SOLVE, Solution)
        sources = {}
        extract_jobs = {}
        errors = {}
        for chapter, lesson in selected:
            ref = lesson.lesson_id
            try:
                source = _lesson_input(work, chapter, lesson, read_page, read_kcs)
            except QuestionsError as exc:
                errors[ref] = str(exc)
                continue
            sources[ref] = source
            if any(block.kind in QUESTION_KINDS for block in source.blocks.values()):
                extract_jobs[ref] = Job(
                    [llm.TextPart(source.message)],
                    partial(_validate_extraction, source),
                )
        extracted, extract_errors = checkpoint.run(
            extract_task, extract_jobs, sync=sync
        )
        errors.update((ref, failure.reason) for ref, failure in extract_errors.items())
        answer_key = (
            _read_answer_key(book.answer_key_pages or [], read_page)
            if extracted
            else {}
        )
        questions = {
            ref: _questions(
                ref, source, extracted.get(ref, Extraction(items=[])), answer_key
            )
            for ref, source in sources.items()
            if ref not in errors
        }
        solve_jobs = {
            item.question_id: Job(
                _solve_parts(work, sources[ref], item),
                partial(_validate_solution, item),
            )
            for ref, items in questions.items()
            for item in items
            if item.answer.kind == "none"
        }
        solved, solve_errors = checkpoint.run(solve_task, solve_jobs, sync=sync)
        for question_id, failure in solve_errors.items():
            if not failure.invalid_output:
                ref = question_id.rsplit(".", 1)[0]
                errors[ref] = f"{question_id}: {failure.reason}"

        processed = {}
        for _, lesson in selected:
            ref = lesson.lesson_id
            output = work / STEP / f"{ref}.json"
            if error := errors.get(ref):
                output.unlink(missing_ok=True)
                record = QuestionsLesson(steps={STEP: "failed"}, error=error)
            else:
                items = questions[ref]
                warnings = []
                for item in items:
                    if failure := solve_errors.get(item.question_id):
                        item.needs_verification = True
                        warnings.append(
                            QuestionWarning(
                                question_id=item.question_id,
                                reason=f"Lời giải không hợp lệ sau lần thử lại. {failure.reason}",
                            )
                        )
                    elif solution := solved.get(item.question_id):
                        if _solved_type(item, solution.answer) != item.type:
                            item.type = "short"
                            warnings.append(
                                QuestionWarning(
                                    question_id=item.question_id,
                                    reason=(
                                        "Đổi loại từ numeric sang short vì lời giải "
                                        f"trả đáp án {solution.answer.kind}."
                                    ),
                                )
                            )
                        item.answer = solution.answer
                        item.solution_md = solution.solution_md.strip()
                        item.answer_source = "ai_generated"
                        item.needs_verification = True
                contents = QUESTION_LIST.dump_json(items, indent=2) + b"\n"
                if not output.is_file() or output.read_bytes() != contents:
                    write_atomic(output, contents)
                record = QuestionsLesson(
                    steps={STEP: "done"},
                    warnings=warnings,
                    type_counts=Counter(item.type for item in items),
                    answer_source_counts=Counter(item.answer_source for item in items),
                )
            processed[ref] = manifest.questions[ref] = record
        write_manifest(path, manifest)
        return processed
