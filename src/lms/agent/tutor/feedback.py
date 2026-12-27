"""Validate, store and report ratings for completed Tutor turns."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Date, Text, cast, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from lms.agent.analytics.domain import VIETNAM, midnight
from lms.agent.tutor.auth import Claims
from lms.agent.tutor.trace_payload import redact_payload_text
from lms.core.db import get_session
from lms.core.models import AgentTrace, TutorFeedback
from lms.core.tracing.otlp import export_student_feedback


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    # FastAPI decodes JSON before validation, so a wire-format UUID is a string here.
    trace_id: UUID = Field(strict=False)
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=500)


def save_feedback(request: FeedbackRequest, claims: Claims) -> bool:
    """Atomically validate scope and upsert the rating, then queue its label."""
    now = datetime.now(UTC)
    comment = (
        redact_payload_text(request.comment)[:500]
        if request.comment is not None
        else None
    )
    eligible = (
        select(
            AgentTrace.trace_id,
            AgentTrace.userid,
            literal(request.rating),
            literal(comment, Text),
        )
        .where(
            AgentTrace.trace_id == request.trace_id,
            AgentTrace.userid == claims.userid,
            AgentTrace.courseid == claims.courseid,
            AgentTrace.agent == "tutor",
            AgentTrace.started_at >= now - timedelta(days=7),
        )
        .with_for_update(read=True, key_share=True, of=AgentTrace)
    )
    statement = (
        insert(TutorFeedback)
        .from_select(["trace_id", "userid", "rating", "comment"], eligible)
        .on_conflict_do_update(
            index_elements=[TutorFeedback.trace_id, TutorFeedback.userid],
            set_={
                "rating": request.rating,
                "comment": comment,
                "updated_at": func.clock_timestamp(),
            },
        )
        .returning(TutorFeedback.trace_id)
    )
    with get_session() as db, db.begin():
        trace_id = db.scalar(statement)
    if trace_id is None:
        return False
    export_student_feedback(trace_id, request.rating, now)
    return True


@dataclass(frozen=True)
class FeedbackDay:
    day: date
    up: int
    down: int

    @property
    def up_rate(self) -> float:
        return self.up / (self.up + self.down)


def feedback_days(db: Session, now: datetime, days: int) -> list[FeedbackDay]:
    """Count current votes by the Tutor turn's Vietnam start date."""
    today = now.astimezone(VIETNAM).date()
    day = cast(func.timezone(str(VIETNAM), AgentTrace.started_at), Date)
    rows = db.execute(
        select(
            day,
            func.count().filter(TutorFeedback.rating == "up"),
            func.count().filter(TutorFeedback.rating == "down"),
        )
        .select_from(TutorFeedback)
        .join(AgentTrace)
        .where(
            AgentTrace.started_at >= midnight(today - timedelta(days=days - 1)),
            AgentTrace.started_at <= now,
            TutorFeedback.created_at <= now,
        )
        .group_by(day)
    )
    return [FeedbackDay(*row) for row in rows]
