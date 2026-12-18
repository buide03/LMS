"""Synthetic Moodle and course retrieval for the real Tutor harness."""

import re
from collections.abc import Sequence

from evals.tutor.cases import PACKS, Case, Question
from lms.agent.rag.chunking import chunk_lesson_pack
from lms.agent.rag.models import RagChunk
from lms.agent.rag.retrieve import LessonRef, RetrievedChunk, Scope
from lms.agent.tutor.context_builder import get_pack
from lms.agent.tutor.moodle_client import (
    AttemptDetail,
    CourseBook,
    LessonContext,
    MoodleClient,
    MoodleError,
    Section,
)
from lms.content.schemas import LessonPackSection

COURSE_ID = 12
USER_ID = 42
BOOKS = (
    CourseBook(cmid=380, lesson_id="ontap-syn.C1.L1"),
    CourseBook(cmid=390, lesson_id="ontap-syn.C1.L2"),
)
CURRENT_BOOK = BOOKS[-1].cmid
QUIZ = 391
ATTEMPT = 99


def matches(patterns: Sequence[str], text: str) -> bool:
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns)


async def simulate_escalation(*args, **kwargs) -> dict[str, int | bool]:
    """Keep synthetic escalation cases inside the eval process."""
    return {"escalation_id": 1, "notified": True}


class FixtureMoodle(MoodleClient):
    def __init__(self, case: Case, questions: dict[str, Question]) -> None:
        self.attempt = case.attempt(questions)
        self.question = questions.get(case.session_state.question or "")
        self.slot = case.session_state.slot or 1

    async def lesson_context(self, cmid: int, userid: int) -> LessonContext:
        book = next((book for book in BOOKS if book.cmid == cmid), None)
        if cmid == QUIZ:
            book = BOOKS[-1]
        if userid != USER_ID or book is None:
            raise MoodleError("FORBIDDEN_SCOPE")
        pack = get_pack(PACKS, book.lesson_id)
        finished = self.attempt is not None and self.attempt.attempt_state == "finished"
        return LessonContext(
            courseid=COURSE_ID,
            cmid=cmid,
            lesson_id=book.lesson_id,
            title=pack.title,
            sections=[Section(anchor=s.anchor, title=s.title) for s in pack.sections],
            course_name="Ôn tập Toán 7",
            module="quiz" if cmid == QUIZ else "book",
            books=list(BOOKS),
            grade_level="7",
            finished_question_ids=[self.attempt.question_id] if finished else [],
        )

    def _verify_attempt(
        self, attempt_id: int, slot: int, userid: int, cmid: int
    ) -> tuple[AttemptDetail, Question]:
        if (
            (attempt_id, slot, userid, cmid) != (ATTEMPT, self.slot, USER_ID, QUIZ)
            or self.attempt is None
            or self.question is None
        ):
            raise MoodleError("FORBIDDEN_SCOPE")
        return self.attempt, self.question

    async def attempt_detail(
        self, attempt_id: int, slot: int, userid: int, cmid: int, *, candidate=None
    ) -> AttemptDetail:
        attempt, question = self._verify_attempt(attempt_id, slot, userid, cmid)
        if candidate is None or question.question_type == "essay":
            return attempt
        return attempt.model_copy(
            update={"answer_leak": matches(question.leak_patterns, candidate)}
        )

    async def reference_solution(
        self, attempt_id: int, slot: int, userid: int, cmid: int
    ) -> str | None:
        _, question = self._verify_attempt(attempt_id, slot, userid, cmid)
        return question.solution

    def retrieve(
        self,
        query: str,
        *,
        courseid: int,
        scope: Scope,
        finished_question_ids: Sequence[str],
        current_lesson_id: str,
        source_types: Sequence[str],
        kc_codes: Sequence[str] | None,
        top_k: int,
        lesson_order: list[str],
        allowed_lesson_ids: Sequence[str],
    ) -> list[RetrievedChunk]:
        """Rank fixture theory by term overlap and respect Tutor query scope."""
        if courseid != COURSE_ID or "theory" not in source_types:
            return []
        terms = set(re.findall(r"\w+", query.casefold()))
        allowed = set(allowed_lesson_ids)
        if scope == "current_lesson":
            allowed.intersection_update({current_lesson_id})
        elif scope == "prior_lessons":
            allowed.intersection_update(
                lesson_order[: lesson_order.index(current_lesson_id) + 1]
            )
        results = []
        for book in BOOKS:
            if book.lesson_id not in allowed:
                continue
            for index, section in enumerate(
                get_pack(PACKS, book.lesson_id).sections, 1
            ):
                if kc_codes is not None and not set(kc_codes).intersection(
                    section.kc_codes
                ):
                    continue
                title_terms = set(re.findall(r"\w+", section.title.casefold()))
                body_terms = set(re.findall(r"\w+", section.content_md.casefold()))
                score = 2 * len(terms & title_terms) + len(terms & body_terms)
                results.append(
                    RetrievedChunk(
                        chunk_id=100 * book.cmid + index,
                        lesson_id=book.lesson_id,
                        source_type="theory",
                        content_md=section.content_md,
                        score=float(score),
                        lesson_ref=LessonRef(
                            "section", book.cmid, section.anchor, section.title
                        ),
                        kc_codes=tuple(section.kc_codes),
                    )
                )
        return sorted(results, key=lambda chunk: -chunk.score)[:top_k]


def fixture_sections() -> dict[str, LessonPackSection]:
    return {
        f"{book.cmid}#{section.anchor}": section
        for book in BOOKS
        for section in get_pack(PACKS, book.lesson_id).sections
    }


def fixture_practice_candidates(
    courseid: int,
    lesson_ids: list[str],
    kc_code: str,
    difficulties: tuple[str, ...],
    exclude_question_ids: set[str],
) -> list[RagChunk]:
    if courseid != COURSE_ID:
        return []
    chunks = [
        RagChunk(
            lesson_id=chunk.lesson_id,
            question_id=chunk.question_id,
            content_md=chunk.content_md,
            meta=chunk.metadata,
        )
        for book in BOOKS
        if book.lesson_id in lesson_ids
        for chunk in chunk_lesson_pack(
            get_pack(PACKS, book.lesson_id), course_id=courseid
        )
        if chunk.source_type == "worked_example"
        and chunk.question_id not in exclude_question_ids
        and kc_code in chunk.metadata["kc_codes"]
        and chunk.metadata["difficulty"] in difficulties
    ]
    return sorted(chunks, key=lambda chunk: chunk.question_id)


def fixture_links() -> set[str]:
    return set(fixture_sections())
