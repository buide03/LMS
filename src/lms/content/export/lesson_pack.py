"""Publish lesson packs and question banks from a consistent review snapshot."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from typing import cast

from pydantic import TypeAdapter, ValidationError

from lms.content.books import BookId
from lms.content.export.assets import ExportError, LessonAssets
from lms.content.export.moodle_xml import moodle_xml
from lms.content.manifest import write_atomic
from lms.content.ocr import OCRArtifact
from lms.content.review.loader import ReviewSources, page_id
from lms.content.review.readiness import Decisions, effective_tree, evaluate_readiness
from lms.content.review.store import ReviewStore
from lms.content.schemas import (
    Answer,
    Block,
    BookTree,
    Chapter,
    KcProposal,
    Lesson,
    LessonPack,
    LessonPackChapter,
    LessonPackSection,
    QuestionItem,
    Section,
    SolutionApproval,
    SolutionItem,
    WorkedExample,
    best_kc_section,
)
from lms.content.structure import (
    _labelled_text,
    _section_title,
    _sentence_case,
    _with_label,
)

ANCHOR = re.compile(r"^#{2,3} [^\n]+ \{#([^}\n]+)\}[ \t]*$", re.MULTILINE)
SOLUTIONS = TypeAdapter(list[SolutionItem])


@dataclass(frozen=True)
class ExportResult:
    exported: list[str]
    skipped: dict[str, list[str]]


def _markdown_sections(path: Path) -> dict[str, str]:
    try:
        markdown = path.read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeError) as exc:
        raise ExportError(
            f"Không đọc được lesson.md của bài {path.parent.name}."
        ) from exc
    headings = list(ANCHOR.finditer(markdown))
    sections = {
        heading[1]: markdown[heading.end() : following.start()].strip()
        for heading, following in pairwise(headings)
    }
    if headings:
        first, last = headings[0], headings[-1]
        sections[last[1]] = markdown[last.end() :].strip()
        preamble = markdown[: first.start()].split("\n", 1)[-1].strip()
        sections[first[1]] = "\n\n".join(filter(None, (preamble, sections[first[1]])))
    return sections


def _reviewed_body(
    section: Section,
    original: Section | None,
    original_blocks: dict[str, Block],
    reviewed_blocks: dict[str, Block],
    assets: LessonAssets,
    lesson: Lesson,
) -> str:
    title_block = None
    if original:
        for ref in original.block_ids:
            block = original_blocks.get(ref)
            if block is None or block.kind != "heading":
                continue
            title = _section_title(block, review=lesson.lesson_type == "chapter_review")
            if (title or _sentence_case(_with_label(block))) in (
                original.title,
                original.title.split(" / ", 1)[-1],
            ):
                title_block = ref
                break

    parts = []
    for ref in section.block_ids:
        block = reviewed_blocks.get(ref)
        if block is None:
            raise ExportError(
                f"Không tìm thấy khối {ref} trong bài {lesson.lesson_id}."
            )
        if block.kind == "heading" and ref == title_block:
            continue
        if block.kind == "figure":
            name = f"{ref}.png"
            alt = (block.alt_text or "Hình minh họa").replace("\\", "\\\\")
            alt = alt.replace("[", "\\[").replace("]", "\\]")
            if (assets.lesson_dir / "assets" / name).is_file():
                path = f"assets/{name}"
            elif (assets.work / "figures" / name).is_file():
                path = f"figures/{name}"
            else:
                path = ""
            parts.append(f"![{alt}]({path})")
        text = _labelled_text(block)
        if text:
            parts.append(f"### {text}" if block.kind == "heading" else text)
    return "\n\n".join(parts)


def _sections(
    store: ReviewStore,
    snapshot: Decisions,
    original: Lesson,
    lesson: Lesson,
    kc_set: KcProposal | None,
    assets: LessonAssets,
) -> list[LessonPackSection]:
    sources = store.sources
    markdown = _markdown_sections(assets.lesson_dir / "lesson.md")
    original_sections = {section.anchor: section for section in original.sections}
    original_blocks = {
        block.id: block
        for page in range(original.page_start, original.page_end + 1)
        if (artifact := sources.pages.get(page)) is not None
        for block in artifact.blocks
    }
    reviewed_blocks = {}
    for page in range(lesson.page_start, lesson.page_end + 1):
        artifact = cast(
            OCRArtifact,
            store.effective("page", page_id(sources.book_id, page), snapshot=snapshot),
        )
        reviewed_blocks.update((block.id, block) for block in artifact.blocks)

    sections = []
    for section in lesson.sections:
        baseline = original_sections.get(section.anchor)
        if (
            baseline is not None
            and baseline.block_ids == section.block_ids
            and all(
                ref in reviewed_blocks
                and original_blocks.get(ref) == reviewed_blocks[ref]
                for ref in section.block_ids
            )
        ):
            if section.anchor not in markdown:
                raise ExportError(
                    f"Không tìm thấy mục {section.anchor} trong lesson.md của bài {lesson.lesson_id}."
                )
            body = markdown[section.anchor]
        else:
            body = _reviewed_body(
                section, baseline, original_blocks, reviewed_blocks, assets, lesson
            )
        body, images = assets.rewrite(body)
        sections.append(
            LessonPackSection(
                anchor=section.anchor,
                title=section.title,
                content_md=body,
                assets=images,
                kc_codes=[
                    kc.code for kc in kc_set.kcs if section.anchor in kc.section_anchors
                ]
                if kc_set
                else [],
            )
        )
    return sections


def _pack(
    store: ReviewStore,
    snapshot: Decisions,
    tree: BookTree,
    chapter: Chapter,
    original: Lesson,
    lesson: Lesson,
    questions: list[QuestionItem],
    assets: LessonAssets,
    section_by_block: dict[str, str],
) -> LessonPack:
    ref = lesson.lesson_id
    approvals = [snapshot["lesson_tree", ref]]
    kc_set = None
    if (
        kc_approval := snapshot.get(("kc_set", ref))
    ) and kc_approval.status == "approved":
        approvals.append(kc_approval)
        kc_set = cast(KcProposal, store.effective("kc_set", ref, snapshot=snapshot))
    approvals.extend(
        snapshot["question", question.question_id] for question in questions
    )
    latest = max(approvals, key=lambda item: datetime.fromisoformat(item.updated_at))

    examples, practice = [], []
    for question in questions:
        if question.source.kind != "example":
            practice.append(question.question_id)
            continue
        stem, images = assets.rewrite(question.stem_md)
        for reference in question.figure_assets:
            name = assets.add(reference)
            path = f"assets/{name}"
            if path not in images:
                target = f"<{path}>" if re.search(r"[\s()]", name) else path
                stem += f"\n\n![Hình minh họa]({target})"
                images.append(path)
        solution, _ = assets.rewrite(question.solution_md or "")
        examples.append(
            WorkedExample(
                question_id=question.question_id,
                stem_md=stem,
                solution_md=solution,
                kc_codes=question.kc_codes,
                anchor=_source_anchor(question, tree.book_id, section_by_block),
                difficulty=question.difficulty,
                label=question.source.label,
            )
        )

    pack = LessonPack(
        lesson_id=ref,
        book_id=tree.book_id,
        grade=tree.grade,
        chapter=LessonPackChapter(no=chapter.chapter_no, title=chapter.title),
        title=lesson.title,
        sections=_sections(store, snapshot, original, lesson, kc_set, assets),
        kcs=kc_set.kcs if kc_set else [],
        worked_examples=examples,
        practice_question_ids=practice,
        approved_by=latest.reviewer,
        approved_at=datetime.fromisoformat(latest.updated_at),
        content_hash="",
    )
    canonical = json.dumps(
        pack.model_dump(mode="json", exclude={"content_hash"}),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    pack.content_hash = f"sha256:{sha256(canonical).hexdigest()}"
    return pack


def _source_anchor(
    question: QuestionItem, book_id: str, section_by_block: dict[str, str]
) -> str | None:
    if question.source.book_id not in (None, book_id):
        return None  # Block IDs are local to each source book.
    return next(
        (
            section_by_block[block]
            for block in question.source.block_ids
            if block in section_by_block
        ),
        None,
    )


def _write_if_changed(path: Path, contents: bytes) -> None:
    try:
        if path.read_bytes() == contents:
            return
    except FileNotFoundError:
        pass
    write_atomic(path, contents)


def _retained_solutions(path: Path, lesson_id: str) -> list[SolutionItem]:
    try:
        solutions = SOLUTIONS.validate_json(path.read_bytes())
    except FileNotFoundError:
        return []
    except ValidationError as exc:
        raise ExportError("Tệp solutions.json hiện tại không đúng định dạng.") from exc
    return [
        item
        for item in solutions
        if item.approval is not None
        and item.approval.trusted
        and item.lesson_id != lesson_id
        and not item.question_id.startswith(f"{lesson_id}.Q")
    ]


def _without_answer(question: QuestionItem) -> QuestionItem:
    stem = "\n\n".join(
        [
            question.stem_md,
            *(f"{choice.key}. {choice.text_md}" for choice in question.choices),
        ]
    )
    return question.model_copy(
        update={
            "type": "essay",
            "grading": "manual",
            "stem_md": stem,
            "choices": [],
            "answer": Answer(kind="none", value=None, tolerance=None),
            "answer_source": "none",
            "solution_md": None,
        }
    )


def run_export(
    data_dir: Path, book_id: str, *, lesson_id: str | None = None
) -> ExportResult:
    try:
        TypeAdapter(BookId).validate_python(book_id)
    except ValidationError as exc:
        raise ExportError(f"Mã sách không hợp lệ: {book_id}.") from exc
    sources = ReviewSources(data_dir / "work" / book_id)
    if sources.tree is None:
        raise ExportError(f"Chưa có cấu trúc cho sách {book_id}.")
    if lesson_id is not None and ("lesson_tree", lesson_id) not in sources.generated:
        raise ExportError(f"Không tìm thấy bài {lesson_id} trong sách {book_id}.")

    output = data_dir / "export" / book_id
    store = ReviewStore(data_dir / "review" / "review.sqlite", sources)
    with store.locked_snapshot() as snapshot:
        return _publish(store, snapshot, output, lesson_id)


def _publish(
    store: ReviewStore, snapshot: Decisions, output: Path, lesson_id: str | None
) -> ExportResult:
    sources = store.sources
    original_tree = cast(BookTree, sources.tree)
    tree = effective_tree(original_tree, snapshot)
    original_lessons = {
        lesson.lesson_id: lesson
        for chapter in original_tree.chapters
        for lesson in chapter.lessons
    }
    readiness = evaluate_readiness(sources, snapshot)
    exported = []
    skipped = {}
    files: dict[Path, bytes] = {}
    figures: dict[str, bytes] = {}
    solutions_path = output / "solutions.json"
    solutions = (
        _retained_solutions(solutions_path, lesson_id) if lesson_id is not None else []
    )

    for chapter in tree.chapters:
        for lesson in chapter.lessons:
            ref = lesson.lesson_id
            if lesson_id is not None and ref != lesson_id:
                continue
            if not readiness[ref].ready:
                skipped[ref] = readiness[ref].reasons
                continue
            questions = []
            approvals = {}
            for original in sources.questions[ref]:
                qid = original.question_id
                decision = snapshot.get(("question", qid))
                if decision is None or decision.status != "approved":
                    continue
                question = cast(QuestionItem, decision.payload)
                check = sources.question_checks.get(qid)
                same_solution = (
                    question.stem_md,
                    question.choices,
                    question.answer,
                    question.solution_md,
                ) == (
                    original.stem_md,
                    original.choices,
                    original.answer,
                    original.solution_md,
                )
                approval = SolutionApproval(
                    answer_source=question.answer_source,
                    answer_checked=decision.answer_checked,
                    cross_check_agree=check.agree if check and same_solution else None,
                )
                if approval.trusted:
                    approvals[qid] = approval
                else:
                    question = _without_answer(question)
                questions.append(question)
            assets = LessonAssets(
                sources.work,
                sources.work / "lessons" / ref,
                source_books=frozenset(
                    item.source.book_id
                    for item in sources.questions[ref]
                    if item.source.book_id is not None
                    and item.source.book_id != tree.book_id
                ),
            )
            section_by_block = {
                block: section.anchor
                for section in lesson.sections
                for block in section.block_ids
            }
            pack = _pack(
                store,
                snapshot,
                tree,
                chapter,
                original_lessons[ref],
                lesson,
                questions,
                assets,
                section_by_block,
            )
            files[output / "lesson_packs" / f"{ref}.json"] = (
                pack.model_dump_json(indent=2) + "\n"
            ).encode("utf-8")
            files[output / "moodle" / f"{ref}.xml"] = moodle_xml(
                tree.book_id, ref, questions, assets
            )
            for question in questions:
                if (
                    question.source.kind != "example"
                    and question.solution_md
                    and question.solution_md.strip()
                ):
                    solution, _ = assets.rewrite(question.solution_md)
                    anchor = _source_anchor(question, tree.book_id, section_by_block)
                    if anchor is None:
                        section = best_kc_section(pack.sections, question.kc_codes)
                        if section is not None:
                            anchor = section.anchor
                    solutions.append(
                        SolutionItem(
                            question_id=question.question_id,
                            lesson_id=ref,
                            solution_md=solution,
                            kc_codes=question.kc_codes,
                            approval=approvals[question.question_id],
                            anchor=anchor,
                            difficulty=question.difficulty,
                        )
                    )
            for name, contents in assets.files.items():
                if name in figures and figures[name] != contents:
                    raise ExportError(
                        f"Hai hình có cùng tên nhưng khác nội dung: {name}."
                    )
                figures[name] = contents
            exported.append(ref)

    for name, contents in figures.items():
        _write_if_changed(output / "assets" / name, contents)
    files[solutions_path] = (
        SOLUTIONS.dump_json(
            sorted(solutions, key=lambda item: item.question_id), indent=2
        )
        + b"\n"
    )
    for path, contents in files.items():
        _write_if_changed(path, contents)
    for folder, suffix in (("lesson_packs", ".json"), ("moodle", ".xml")):
        paths = (
            (output / folder).glob(f"{tree.book_id}.*{suffix}")
            if lesson_id is None
            else [output / folder / f"{lesson_id}{suffix}"]
        )
        for path in paths:
            if path not in files:
                path.unlink(missing_ok=True)
    return ExportResult(exported, skipped)
