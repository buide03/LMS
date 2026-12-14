"""Compute and persist course-scoped EWMA from signed quiz outcomes."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Annotated

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from lms.agent.memory.models import KcMastery, QuizAttemptResult
from lms.agent.memory.validator import lock_scope

ALPHA = 0.3
PRIOR = 0.5
KcCode = Annotated[str, StringConstraints(min_length=1, max_length=100)]


class QuestionOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    slot: PositiveInt
    kc_codes: list[KcCode] = Field(min_length=1)
    correct: bool


class QuizAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    attempt_id: PositiveInt
    userid: PositiveInt
    courseid: PositiveInt
    submitted_at: AwareDatetime
    questions: list[QuestionOutcome]

    @model_validator(mode="after")
    def unique_slots(self):
        if len({question.slot for question in self.questions}) != len(self.questions):
            raise ValueError("Quiz result contains duplicate slots")
        return self


def ewma(previous: float, correct: bool) -> float:
    return (1 - ALPHA) * previous + ALPHA * int(correct)


def mastery_values(outcomes: Sequence[tuple[datetime, bool]]) -> dict:
    """Fold ordered outcomes and compare with the estimate before the latest week."""
    latest = outcomes[-1][0]
    cutoff = latest - timedelta(days=7)
    score = before = PRIOR
    for submitted, correct in outcomes:
        score = ewma(score, correct)
        if submitted < cutoff:
            before = score
    return {
        "p_mastery": score,
        "attempts": len(outcomes),
        "correct": sum(correct for _, correct in outcomes),
        "last_attempt_at": latest,
        "trend_7d": score - before,
    }


def record_attempt(db: Session, event: QuizAttempt) -> bool:
    """Apply an attempt once and preserve chronological EWMA on late delivery."""
    lock_scope(db, "quiz_attempt", f"{event.userid}:{event.courseid}")
    statement = insert(QuizAttemptResult).values(**event.model_dump())
    inserted = db.scalar(
        statement.on_conflict_do_nothing().returning(QuizAttemptResult.attempt_id)
    )
    if inserted is None:
        return False
    affected = {code for question in event.questions for code in question.kc_codes}
    if not affected:
        return True
    attempts = db.scalars(
        select(QuizAttemptResult)
        .where(
            QuizAttemptResult.userid == event.userid,
            QuizAttemptResult.courseid == event.courseid,
        )
        .order_by(QuizAttemptResult.submitted_at, QuizAttemptResult.attempt_id)
    )
    histories = defaultdict(list)
    for attempt in attempts:
        for question in sorted(attempt.questions, key=lambda q: q["slot"]):
            for code in affected.intersection(question["kc_codes"]):
                histories[code].append((attempt.submitted_at, question["correct"]))

    for code, outcomes in histories.items():
        values = mastery_values(outcomes)
        statement = insert(KcMastery).values(
            userid=event.userid, courseid=event.courseid, kc_code=code, **values
        )
        db.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    KcMastery.userid,
                    KcMastery.courseid,
                    KcMastery.kc_code,
                ],
                set_=values,
            )
        )
    return True


def read_mastery(
    db: Session, userid: int, courseid: int, codes: Sequence[str]
) -> list[dict]:
    rows = db.scalars(
        select(KcMastery)
        .where(
            KcMastery.userid == userid,
            KcMastery.courseid == courseid,
            KcMastery.kc_code.in_(codes),
        )
        .order_by(KcMastery.kc_code)
    )
    return [
        {
            "kc_code": row.kc_code,
            "p_mastery": row.p_mastery,
            "attempts": row.attempts,
            "correct": row.correct,
            "trend_7d": row.trend_7d,
        }
        for row in rows
    ]
