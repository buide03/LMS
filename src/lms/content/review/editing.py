"""Transform review candidates before SQLite validates and stores them."""

from dataclasses import dataclass
from typing import Literal

from lms.content.ocr import OCRArtifact
from lms.content.review.loader import ReviewSources
from lms.content.review.store import ReviewError
from lms.content.schemas import (
    Answer,
    BlockKind,
    BookTree,
    Difficulty,
    Kc,
    KcProposal,
    Lesson,
    QuestionItem,
    Section,
)


def edit_page(page: OCRArtifact, edits: list[tuple[str, BlockKind]]) -> OCRArtifact:
    blocks = []
    for block, (text, kind) in zip(page.blocks, edits, strict=True):
        level = (block.heading_level or 3) if kind == "heading" else None
        blocks.append(
            block.model_copy(
                update={"text_md": text, "kind": kind, "heading_level": level}
            )
        )
    return page.model_copy(update={"blocks": blocks})


@dataclass(frozen=True)
class SectionEdit:
    action: Literal["merge", "split"]
    index: int
    split_before: str = ""
    new_title: str = ""


def _edit_sections(sections: list[Section], change: SectionEdit) -> None:
    limit = len(sections) - (1 if change.action == "merge" else 0)
    if not 0 <= change.index < limit:
        raise ReviewError("Hãy chọn một mục hợp lệ.")
    section = sections[change.index]
    if change.action == "merge":
        following = sections.pop(change.index + 1)
        section.block_ids = list(dict.fromkeys(section.block_ids + following.block_ids))
        return

    if change.split_before not in section.block_ids[1:] or not change.new_title.strip():
        raise ReviewError("Hãy chọn vị trí tách và nhập tiêu đề cho mục mới.")
    cut = section.block_ids.index(change.split_before)
    anchors = {item.anchor for item in sections}
    suffix = 1
    while f"{section.anchor}-split-{suffix}" in anchors:
        suffix += 1
    sections.insert(
        change.index + 1,
        Section(
            title=change.new_title.strip(),
            anchor=f"{section.anchor}-split-{suffix}",
            block_ids=section.block_ids[cut:],
        ),
    )
    section.block_ids = section.block_ids[:cut]


def edit_structure(
    sources: ReviewSources,
    tree: BookTree,
    lesson: Lesson,
    *,
    title: str,
    section_titles: list[str],
    page_start: int,
    page_end: int,
    section_edit: SectionEdit | None = None,
) -> BookTree:
    if not 1 <= page_start <= page_end <= 9999:
        raise ReviewError(
            "Trang đầu và trang cuối phải nằm trong khoảng 1–9999 và theo thứ tự tăng."
        )
    if not title.strip() or any(not label.strip() for label in section_titles):
        raise ReviewError("Hãy nhập tiêu đề bài và tiêu đề cho từng mục.")
    sections = [
        section.model_copy(deep=True, update={"title": label.strip()})
        for section, label in zip(lesson.sections, section_titles, strict=True)
    ]
    if section_edit:
        _edit_sections(sections, section_edit)
    if (page_start, page_end) != (lesson.page_start, lesson.page_end):
        pages = range(page_start, page_end + 1)
        for section in sections:
            section.block_ids = [
                ref for ref in section.block_ids if int(ref[1:5]) in pages
            ]
        if not sections:
            sections.append(Section(anchor="s1", title=title.strip(), block_ids=[]))
        before, after = [], []
        for number in pages:
            page = sources.pages.get(number)
            if page is None or page.page_type != "content":
                continue
            if number < lesson.page_start:
                before.extend(block.id for block in page.blocks)
            elif number > lesson.page_end:
                after.extend(block.id for block in page.blocks)
        sections[0].block_ids[:0] = before
        sections[-1].block_ids.extend(after)

    updated = lesson.model_copy(
        update={
            "title": title.strip(),
            "sections": sections,
            "page_start": page_start,
            "page_end": page_end,
        }
    )
    return tree.model_copy(
        update={
            "chapters": [
                chapter.model_copy(
                    update={
                        "lessons": [
                            updated if entry.lesson_id == lesson.lesson_id else entry
                            for entry in chapter.lessons
                        ]
                    }
                )
                for chapter in tree.chapters
            ],
        }
    )


def edit_kcs(proposal: KcProposal, code: str | None, edit: Kc | None) -> KcProposal:
    if edit is not None and (not edit.code.strip() or not edit.name.strip()):
        raise ReviewError("Hãy nhập mã và tên cho KC.")
    if code is None:
        if edit is None:
            raise ReviewError("Hãy nhập nội dung KC mới.")
        return proposal.model_copy(update={"kcs": [*proposal.kcs, edit]})
    if edit is not None:
        return proposal.model_copy(
            update={
                "kcs": [edit if item.code == code else item for item in proposal.kcs]
            }
        )

    return proposal.model_copy(
        update={
            "kcs": [
                item.model_copy(
                    update={
                        "prerequisites": [
                            ref for ref in item.prerequisites if ref != code
                        ]
                    }
                )
                for item in proposal.kcs
                if item.code != code
            ],
            "goal_coverage": [
                goal.model_copy(
                    update={"kc_codes": [ref for ref in goal.kc_codes if ref != code]}
                )
                for goal in proposal.goal_coverage
            ],
        }
    )


def edit_question(
    question: QuestionItem,
    *,
    stem: str,
    value: str | None,
    tolerance: float | None,
    solution: str,
    codes: list[str],
    difficulty: Difficulty,
    confirm_solution: bool = False,
) -> QuestionItem:
    if not stem.strip():
        raise ReviewError("Hãy nhập đề bài.")
    kind = question.answer.kind
    source = question.answer_source
    if kind == "none":
        value = (value or "").strip() or None
        if value is not None:
            kind = {"mcq": "choice", "numeric": "numeric"}.get(question.type, "text")
            source = "teacher_review"
        else:
            tolerance = None
    elif source == "ai_generated" and (
        confirm_solution
        or (value, tolerance, solution.strip())
        != (
            question.answer.value,
            question.answer.tolerance,
            (question.solution_md or "").strip(),
        )
    ):
        source = "teacher_review"
    return question.model_copy(
        update={
            "stem_md": stem,
            "answer": Answer(kind=kind, value=value, tolerance=tolerance),
            "answer_source": source,
            "solution_md": solution or None,
            "kc_codes": codes,
            "difficulty": difficulty,
        }
    )
