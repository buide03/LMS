"""Compute lesson readiness using a single snapshot of review decisions."""

from dataclasses import dataclass
from typing import cast

from lms.content.review.loader import ItemType, ReviewSources, lessons, page_id
from lms.content.review.store import ReviewItem
from lms.content.schemas import BookTree, Lesson

Decisions = dict[tuple[ItemType, str], ReviewItem]


@dataclass(frozen=True)
class LessonReadiness:
    approved_pages: int
    total_pages: int
    approved_questions: int
    total_questions: int
    reasons: list[str]

    @property
    def ready(self) -> bool:
        return not self.reasons


def effective_tree(tree: BookTree, decisions: Decisions) -> BookTree:
    """Apply only the lesson named by each BookTree snapshot."""
    replacements = {}
    for lesson in lessons(tree):
        ref = lesson.lesson_id
        if (item := decisions.get(("lesson_tree", ref))) and item.status != "stale":
            saved = cast(BookTree, item.payload)
            replacements[ref] = next(
                lesson for lesson in lessons(saved) if lesson.lesson_id == ref
            )
    return tree.model_copy(
        update={
            "chapters": [
                chapter.model_copy(
                    update={
                        "lessons": [
                            replacements.get(lesson.lesson_id, lesson)
                            for lesson in chapter.lessons
                        ]
                    }
                )
                for chapter in tree.chapters
            ],
        }
    )


def _approved(decisions: Decisions, item_type: ItemType, ref: str) -> bool:
    item = decisions.get((item_type, ref))
    return item is not None and item.status == "approved"


def _lesson_readiness(
    sources: ReviewSources, lesson: Lesson, decisions: Decisions
) -> LessonReadiness:
    ref = lesson.lesson_id
    pages = range(lesson.page_start, lesson.page_end + 1)
    questions = sources.questions[ref]
    reasons = []
    pending_pages = [
        str(page)
        for page in pages
        if not _approved(decisions, "page", page_id(sources.book_id, page))
    ]
    if pending_pages:
        reasons.append(f"Trang chưa duyệt: {', '.join(pending_pages)}.")
    if not _approved(decisions, "lesson_tree", ref):
        reasons.append("Cấu trúc bài chưa được duyệt.")
    if lesson.lesson_type not in {"practice", "chapter_review"} and not _approved(
        decisions, "kc_set", ref
    ):
        reasons.append("Bộ KC chưa được duyệt.")

    approved_questions = sum(
        _approved(decisions, "question", question.question_id) for question in questions
    )
    if not approved_questions:
        reasons.append("Chưa có câu hỏi được duyệt.")
    return LessonReadiness(
        len(pages) - len(pending_pages),
        len(pages),
        approved_questions,
        len(questions),
        reasons,
    )


def evaluate_readiness(
    sources: ReviewSources, decisions: Decisions
) -> dict[str, LessonReadiness]:
    if sources.tree is None:
        return {}
    tree = effective_tree(sources.tree, decisions)
    return {
        lesson.lesson_id: _lesson_readiness(sources, lesson, decisions)
        for lesson in lessons(tree)
    }
