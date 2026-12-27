"""Propose knowledge components for textbook lessons in book order."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from graphlib import CycleError, TopologicalSorter
from hashlib import sha1, sha256
from html import escape
from importlib.resources import files
from itertools import pairwise
from pathlib import Path
from time import monotonic, sleep

from pydantic import ValidationError

from lms.content.books import BookConfig
from lms.content.latex import LatexRepair, repair_kc_proposal, repair_latex_escapes
from lms.content.manifest import (
    KcBatch,
    LatexWarning,
    Manifest,
    ManifestLesson,
    read_manifest,
    write_atomic,
    write_manifest,
)
from lms.content.pages import _lock_book, book_manifest_path
from lms.content.schemas import BookTree, KcProposal, Lesson
from lms.content.telemetry import BatchMetrics, cache_hit, content_batch
from lms.core import llm
from lms.core.config import Effort, get_settings

TASK = "kc_extract"
STEP = "kc"
DEFAULT_BATCH_TIMEOUT = 86_400
DEFAULT_POLL_INTERVAL = 30


class KcError(Exception):
    """KC extraction could not proceed or finish in this invocation."""


@dataclass(frozen=True)
class LessonInput:
    lesson: Lesson
    code_prefix: str
    goals: list[str]
    prior_codes: frozenset[str]
    message: str
    digest: str


def _table_cells(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip())
    if cells[0] == "":
        cells.pop(0)
    if cells and cells[-1] == "":
        cells.pop()
    return [cell.strip().replace(r"\|", "|") for cell in cells]


def extract_goals(markdown: str) -> list[str]:
    """Read the knowledge and skills column from the first goals table."""
    lines = markdown.splitlines()
    for index, (header, separator) in enumerate(pairwise(lines)):
        columns = [
            re.sub(r"[*_\s]+", " ", cell.casefold()).strip().replace("kỹ", "kĩ")
            for cell in _table_cells(header)
        ]
        if sorted(columns) != ["khái niệm, thuật ngữ", "kiến thức, kĩ năng"]:
            continue
        delimiters = _table_cells(separator)
        if len(delimiters) != 2 or not all(
            re.fullmatch(r":?-{3,}:?", delimiter) for delimiter in delimiters
        ):
            continue

        goal_column = columns.index("kiến thức, kĩ năng")
        goals = []
        for row in lines[index + 2 :]:
            cells = _table_cells(row)
            if len(cells) != 2:
                break
            for part in re.split(
                r"<br\s*/?>|•", cells[goal_column], flags=re.IGNORECASE
            ):
                goal = re.sub(r"^-\s+", "", part.strip()).strip()
                if goal:
                    goals.append(goal)
        return goals
    return _theory_goals(lines)


def _theory_goals(lines: list[str]) -> list[str]:
    """Use list items and table rows from the theory recap."""
    in_recap = False
    table_width = 0
    goals = []
    for index, line in enumerate(lines):
        if line.startswith("## "):
            title = line[3:].split(" {#", 1)[0].strip().rstrip(":").casefold()
            in_recap = title == "kiến thức cần nhớ"
            table_width = 0
        if not in_recap:
            continue
        if match := re.match(r"^\s*(?:[-*+•]|[0-9]+[.)])\s+(.+)$", line):
            table_width = 0
            goals.append(match[1].strip())
        elif "|" in line:
            cells = _table_cells(line)
            if not cells or all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                continue
            following = _table_cells(lines[index + 1]) if index + 1 < len(lines) else []
            if len(following) == len(cells) and all(
                re.fullmatch(r":?-{3,}:?", cell) for cell in following
            ):
                table_width = len(cells)
                continue
            if any(cells) and (
                len(cells) == table_width or line.lstrip().startswith("|")
            ):
                goals.append(" | ".join(cells))
        else:
            table_width = 0
    if len(goals) <= 8:
        return goals
    return [
        "\n".join(goals[index * len(goals) // 8 : (index + 1) * len(goals) // 8])
        for index in range(8)
    ]


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _lesson_input(
    work: Path,
    lesson: Lesson,
    grade: int,
    chapter_no: int,
    prior: dict[str, str],
    version: str,
) -> LessonInput:
    try:
        source = (work / "lessons" / lesson.lesson_id / "lesson.md").read_bytes()
        markdown = source.decode("utf-8")
    except (FileNotFoundError, UnicodeError) as exc:
        raise KcError("Thiếu lesson.md hợp lệ. Hãy chạy lại bước structure.") from exc
    code_prefix = f"G{grade}.C{chapter_no}.L{lesson.lesson_no}.K"
    goals = extract_goals(markdown)
    sections = [section.model_dump() for section in lesson.sections]
    metadata = {
        "lesson_id": lesson.lesson_id,
        "kc_codes": [f"{code_prefix}{number}" for number in range(1, 9)],
        "sections": sections,
    }
    goal_items = [
        {"goal_index": index, "text": goal} for index, goal in enumerate(goals, 1)
    ]
    prior_items = [{"code": code, "name": name} for code, name in prior.items()]
    message = "\n".join(
        [
            f"<lesson_metadata>{escape(_json(metadata), quote=False)}</lesson_metadata>",
            f"<lesson_goals>{escape(_json(goal_items), quote=False)}</lesson_goals>",
            f"<lesson>\n{escape(markdown, quote=False)}\n</lesson>",
            f"<prior_kcs>{escape(_json(prior_items), quote=False)}</prior_kcs>",
        ]
    )
    digest = sha256(_json([version, message]).encode()).hexdigest()
    return LessonInput(lesson, code_prefix, goals, frozenset(prior), message, digest)


def validate_proposal(proposal: KcProposal, source: LessonInput) -> list[str]:
    """Check references and constraints that the provider schema cannot express."""
    errors = []
    if proposal.lesson_id != source.lesson.lesson_id:
        errors.append(f"lesson_id phải là {source.lesson.lesson_id}.")
    if not 3 <= len(proposal.kcs) <= 8:
        errors.append("Mỗi bài cần 3–8 KC.")
    codes = {kc.code for kc in proposal.kcs}
    expected_codes = {
        f"{source.code_prefix}{number}" for number in range(1, len(proposal.kcs) + 1)
    }
    if codes != expected_codes or len(codes) != len(proposal.kcs):
        errors.append(f"Mã KC phải duy nhất, liên tục từ {source.code_prefix}1.")

    anchors = {section.anchor for section in source.lesson.sections}
    block_ids = {
        block_id for section in source.lesson.sections for block_id in section.block_ids
    }
    known_codes = codes | source.prior_codes
    for index, kc in enumerate(proposal.kcs, 1):
        item = f"KC thứ {index}"
        if not 1 <= len(kc.name.split()) <= 12:
            errors.append(f"{item}: name phải có 1–12 từ.")
        sentences = re.split(r"(?<=[.!?…])\s+", kc.description.strip())
        if not kc.description.strip() or len(sentences) > 2:
            errors.append(f"{item}: description phải có 1–2 câu.")
        if not kc.section_anchors or set(kc.section_anchors) - anchors:
            errors.append(f"{item}: section_anchors phải chứa anchor có trong bài.")
        if set(kc.example_block_ids) - block_ids:
            errors.append(f"{item}: example_block_ids chứa block không có trong bài.")
        if set(kc.prerequisites) - known_codes:
            errors.append(f"{item}: prerequisites chứa mã KC không tồn tại.")
        if not kc.common_mistakes or any(
            not mistake.strip() for mistake in kc.common_mistakes
        ):
            errors.append(f"{item}: common_mistakes cần nêu lỗi sai cụ thể.")

    graph = {kc.code: codes.intersection(kc.prerequisites) for kc in proposal.kcs}
    try:
        TopologicalSorter(graph).prepare()
    except CycleError:
        errors.append("Quan hệ tiên quyết có vòng lặp.")

    indices = [item.goal_index for item in proposal.goal_coverage]
    expected_indices = list(range(1, len(source.goals) + 1))
    if sorted(indices) != expected_indices:
        errors.append(
            f"goal_coverage phải có đúng một mục cho mỗi chỉ số {expected_indices}."
        )
    for item in proposal.goal_coverage:
        if not item.kc_codes or set(item.kc_codes) - codes:
            errors.append(
                f"Mục tiêu {item.goal_index}: kc_codes phải chứa mã KC của bài."
            )
    return errors


def _output_path(work: Path, lesson_id: str) -> Path:
    return work / "kc" / f"{lesson_id}.json"


def _cache_path(work: Path, source: LessonInput) -> Path:
    return work / "kc" / "cache" / source.digest / f"{source.lesson.lesson_id}.json"


def _cached(work: Path, source: LessonInput) -> KcProposal | None:
    try:
        proposal = KcProposal.model_validate(
            repair_latex_escapes(json.loads(_cache_path(work, source).read_bytes()))
        )
    except (FileNotFoundError, ValueError):
        return None
    return None if validate_proposal(proposal, source) else proposal


def _publish(work: Path, source: LessonInput, proposal: KcProposal) -> ManifestLesson:
    repaired, flagged = repair_kc_proposal(
        proposal.model_dump(mode="json"), LatexRepair()
    )
    proposal = KcProposal.model_validate(repaired)
    contents = (proposal.model_dump_json(indent=2) + "\n").encode()
    output = _output_path(work, source.lesson.lesson_id)
    if not output.is_file() or output.read_bytes() != contents:
        write_atomic(output, contents)
    return ManifestLesson(
        steps={STEP: "done"},
        input_sha256=source.digest,
        kc_latex_warnings=[LatexWarning(item_id=item_id) for item_id in flagged],
    )


def _record(
    work: Path,
    source: LessonInput,
    feedback: str | None,
    propose: Callable[[], KcProposal],
) -> ManifestLesson:
    try:
        proposal = KcProposal.model_validate(
            repair_latex_escapes(propose().model_dump(mode="json"))
        )
    except (llm.LLMParseError, ValidationError):
        errors = ["Kết quả sai kiểu dữ liệu hoặc thiếu trường trong KcProposal."]
    except llm.LLMError as exc:
        reason = type(exc).__name__
        if isinstance(exc, llm.LLMBatchItemNotCompleted):
            reason = f"{reason} ({exc.status})"
        return _failed(
            work, source.lesson.lesson_id, source.digest, f"Lỗi LLM: {reason}."
        )
    else:
        errors = validate_proposal(proposal, source)
        if not errors:
            write_atomic(
                _cache_path(work, source),
                (proposal.model_dump_json(indent=2) + "\n").encode(),
            )
            return _publish(work, source, proposal)

    error = "\n".join(f"- {item}" for item in errors)
    if feedback:
        return _failed(work, source.lesson.lesson_id, source.digest, error)
    return ManifestLesson(
        steps={STEP: "pending"}, input_sha256=source.digest, error=error
    )


def _failed(
    work: Path, lesson_id: str, digest: str | None, error: str
) -> ManifestLesson:
    _output_path(work, lesson_id).unlink(missing_ok=True)
    return ManifestLesson(steps={STEP: "failed"}, input_sha256=digest, error=error)


def _feedback(manifest: Manifest, source: LessonInput) -> str | None:
    record = manifest.lessons.get(source.lesson.lesson_id)
    if (
        record
        and record.input_sha256 == source.digest
        and record.steps.get(STEP) == "pending"
    ):
        return record.error
    return None


def _poll_batch(
    batch_id: str, timeout: float, interval: float
) -> dict[str, llm.BatchItemResult]:
    deadline = monotonic() + timeout
    while True:
        try:
            return llm.batch_results(batch_id)
        except llm.LLMBatchPending:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise KcError(
                    f"Hết thời gian chờ batch {batch_id}. Chạy lại lệnh kc để tiếp tục."
                ) from None
            sleep(min(interval, remaining))


def _finish_batch(
    path: Path,
    manifest: Manifest,
    batch: KcBatch,
    source: LessonInput | None,
    timeout: float,
    interval: float,
    metrics: BatchMetrics,
) -> None:
    if not batch.results_saved:
        if source is not None and source.digest != batch.input_sha256:
            source = None
        cached = _cached(path.parent, source) if source is not None else None
        if source is not None and cached is not None:
            metrics.skipped_cached = 1
            manifest.lessons[batch.lesson_id] = _publish(path.parent, source, cached)
        else:
            results = _poll_batch(batch.batch_id, timeout, interval)
            if results.keys() != {batch.custom_id}:
                raise KcError(f"Kết quả batch {batch.batch_id} không khớp manifest.")
            if source is not None:
                manifest.lessons[batch.lesson_id] = _record(
                    path.parent,
                    source,
                    _feedback(manifest, source),
                    partial(
                        llm.parse_batch_result, results[batch.custom_id], KcProposal
                    ),
                )
                metrics.record(
                    ok=manifest.lessons[batch.lesson_id].steps[STEP] == "done"
                )
            else:
                result = results[batch.custom_id]
                metrics.record(ok=result.status == "succeeded" and result.error is None)
        batch.results_saved = True
        write_manifest(path, manifest)
    else:
        metrics.skipped_cached = 1
    llm.batch_cleanup(batch.batch_id)
    manifest.kc_batch = None
    write_manifest(path, manifest)


def _run_lesson(
    path: Path,
    manifest: Manifest,
    source: LessonInput,
    prompt: str,
    effort: Effort,
    sync: bool,
    timeout: float,
    interval: float,
) -> None:
    ref = source.lesson.lesson_id
    while True:
        feedback = _feedback(manifest, source)
        parts = [llm.TextPart(source.message)]
        if feedback:
            safe_feedback = escape(feedback, quote=False)
            parts.append(llm.TextPart(f"Lỗi kiểm tra cần sửa:\n{safe_feedback}"))
        messages = [llm.Message("user", parts)]
        if sync:
            manifest.lessons[ref] = _record(
                path.parent,
                source,
                feedback,
                partial(
                    llm.parse,
                    task=TASK,
                    system=prompt,
                    messages=messages,
                    output_model=KcProposal,
                    effort=effort,
                    ref=ref,
                ),
            )
            write_manifest(path, manifest)
        else:
            custom_id = (
                f"kc_{sha1(ref.encode(), usedforsecurity=False).hexdigest()[:16]}"
            )
            request = llm.BatchRequest(
                custom_id=custom_id,
                system=prompt,
                messages=messages,
                output_model=KcProposal,
                effort=effort,
                ref=ref,
            )
            with content_batch(1, 1) as metrics:
                batch = KcBatch(
                    batch_id=llm.batch_submit(TASK, [request]),
                    lesson_id=ref,
                    custom_id=custom_id,
                    input_sha256=source.digest,
                )
                manifest.kc_batch = batch
                write_manifest(path, manifest)
                _finish_batch(path, manifest, batch, source, timeout, interval, metrics)
        if manifest.lessons[ref].steps[STEP] != "pending":
            return


def _resume_batch(
    path: Path,
    manifest: Manifest,
    batch: KcBatch,
    lessons: list[tuple[int, Lesson]],
    grade: int,
    version: str,
    timeout: float,
    interval: float,
) -> LessonInput | None:
    source = None
    if any(unit.lesson_id == batch.lesson_id for _, unit in lessons):
        prior = {}
        for chapter_no, lesson in lessons:
            try:
                candidate = _lesson_input(
                    path.parent, lesson, grade, chapter_no, prior, version
                )
            except KcError:
                candidate = None
            if lesson.lesson_id == batch.lesson_id:
                if candidate is not None and candidate.digest == batch.input_sha256:
                    source = candidate
                break
            if candidate and (proposal := _cached(path.parent, candidate)):
                prior.update((kc.code, kc.name) for kc in proposal.kcs)
    with content_batch(1, 1) as metrics:
        _finish_batch(path, manifest, batch, source, timeout, interval, metrics)
    return source


def run_kc(
    book: BookConfig,
    data_dir: Path,
    *,
    lesson_id: str | None = None,
    sync: bool = False,
    timeout: float = DEFAULT_BATCH_TIMEOUT,
    interval: float = DEFAULT_POLL_INTERVAL,
) -> dict[str, ManifestLesson]:
    """Use only validated proposals from earlier lessons as prerequisite context."""
    if book.kind == "exercises":
        raise KcError(f"Hãy chạy kc với sách lý thuyết {book.pair}.")
    path = book_manifest_path(data_dir, book.book_id)
    work = path.parent
    with _lock_book(work):
        try:
            tree = BookTree.model_validate_json(
                (work / "structure" / "tree.json").read_bytes()
            )
        except (FileNotFoundError, ValidationError) as exc:
            raise KcError(
                "Thiếu tree.json hợp lệ. Hãy chạy bước structure trước."
            ) from exc
        if tree.book_id != book.book_id:
            raise KcError(f"tree.json không thuộc sách {book.book_id}.")
        lessons = sorted(
            (
                (chapter.chapter_no, lesson)
                for chapter in tree.chapters
                for lesson in chapter.lessons
                if lesson.lesson_type == "lesson"
            ),
            key=lambda item: (item[0], item[1].lesson_no),
        )
        lesson_ids = {lesson.lesson_id for _, lesson in lessons}
        if len(lesson_ids) != len(lessons) or any(
            chapter_no < 1
            or lesson.lesson_no < 1
            or lesson.lesson_id != f"{book.book_id}.C{chapter_no}.L{lesson.lesson_no}"
            for chapter_no, lesson in lessons
        ):
            raise KcError("Mã bài học trong tree.json không hợp lệ hoặc bị trùng.")
        if lesson_id is not None and lesson_id not in lesson_ids:
            raise KcError(f"Không tìm thấy bài học thường có mã {lesson_id}.")
        manifest = read_manifest(path, book.book_id)
        if manifest is None:
            if not lessons:
                return {}
            manifest = Manifest(
                book_id=book.book_id,
                page_count=max(
                    unit.page_end
                    for chapter in tree.chapters
                    for unit in chapter.lessons
                ),
            )
        prompt = (
            files("lms.content")
            .joinpath("prompts", "kc_vi.md")
            .read_text(encoding="utf-8")
        )
        effort = get_settings().effort_for(TASK)
        version = sha256(
            _json([prompt, KcProposal.model_json_schema(), effort]).encode()
        ).hexdigest()

        resumed = manifest.kc_batch
        resumed_source = None
        if resumed:
            resumed_source = _resume_batch(
                path, manifest, resumed, lessons, book.grade, version, timeout, interval
            )
            if resumed_source is not None and _feedback(manifest, resumed_source):
                _run_lesson(
                    path,
                    manifest,
                    resumed_source,
                    prompt,
                    effort,
                    sync,
                    timeout,
                    interval,
                )
        prior = {}
        processed = {}
        for chapter_no, lesson in lessons:
            ref = lesson.lesson_id
            selected = lesson_id is None or ref == lesson_id
            try:
                source = _lesson_input(
                    work, lesson, book.grade, chapter_no, prior, version
                )
            except KcError as exc:
                if selected:
                    processed[ref] = manifest.lessons[ref] = _failed(
                        work, ref, None, str(exc)
                    )
                    write_manifest(path, manifest)
            else:
                proposal = _cached(work, source)
                if selected:
                    previous = manifest.lessons.get(ref)
                    if proposal is not None:
                        if (
                            resumed_source is None
                            or resumed_source.digest != source.digest
                        ):
                            cache_hit()
                        restored = _publish(work, source, proposal)
                        if previous != restored:
                            manifest.lessons[ref] = restored
                            write_manifest(path, manifest)
                    elif not (
                        resumed
                        and resumed.lesson_id == ref
                        and previous
                        and previous.input_sha256
                        == resumed.input_sha256
                        == source.digest
                        and previous.steps.get(STEP) == "failed"
                    ):
                        _run_lesson(
                            path,
                            manifest,
                            source,
                            prompt,
                            effort,
                            sync,
                            timeout,
                            interval,
                        )
                        proposal = _cached(work, source)
                    processed[ref] = manifest.lessons[ref]
                if proposal is not None:
                    prior.update((kc.code, kc.name) for kc in proposal.kcs)
            if ref == lesson_id:
                break
        return processed
