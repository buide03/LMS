"""Validate evidence-backed memory and merge semantically similar notes."""

import re
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Float, func, or_, select
from sqlalchemy.orm import Session

from lms.agent.guards.input_guard import redact_pii
from lms.agent.memory.models import StudentMemory
from lms.agent.rag.inference import model_slots
from lms.agent.rag.models import RagChunk
from lms.agent.rag.retrieve import _EMBEDDER
from lms.core.tracing import span

MemoryType = Literal["misconception", "preference", "goal", "session_summary"]
PREFERENCE_TTL = timedelta(days=90)
DUPLICATE_DISTANCE = 0.1
_NAME = re.compile(
    r"(?i:\b(?:(?:họ và tên|tên(?: của)? (?:em|mình|tôi))\s*(?:là|:)\s*"
    r"|(?:em|mình|tôi)\s+tên\s+là\s+))"
    r"[^\W\d_]+(?:[ \t]+[^\W\d_]+){0,3}"
    r"|(?i:\b(?:bạn|thầy|cô|học sinh)\s+)"
    r"[A-ZÀ-ỸĐ][^\W\d_]*(?:[ \t]+[A-ZÀ-ỸĐ][^\W\d_]*){0,4}"
    r"|\b(?:Nguyễn|Trần|Lê|Phạm|Hoàng|Huỳnh|Phan|Vũ|Võ|Đặng|Bùi|Đỗ|Hồ|Ngô|Dương|Trương)"
    r"(?:[ \t]+[A-ZÀ-ỸĐ][^\W\d_]*){1,4}"
)
_REDACTION = re.compile(r"\[đã ẩn [^\]]+\]")


class MemoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    type: Literal["misconception", "preference", "goal"]
    kc_code: str | None
    content: str = Field(description="≤ 300 ký tự, mô tả khách quan.")
    evidence: str = Field(
        description="Dẫn chứng trong phiên, ví dụ: 'sai dấu khi chuyển vế ở câu 3 và câu 5'."
    )
    confidence: Literal["low", "medium", "high"]


class MemoryRejected(ValueError):
    """A rejected write with a content-free reason and tool error code."""

    def __init__(self, reason: str, code: str = "INVALID_ARGUMENT"):
        super().__init__(reason)
        self.reason = reason
        self.code = code


def redact_memory_pii(value: str) -> str:
    return _NAME.sub("[đã ẩn tên]", redact_pii(value))


def validate_text(value: str, *, limit: int = 300) -> None:
    if not value.strip():
        raise MemoryRejected("missing_text")
    if len(value) > limit or "\x00" in value:
        raise MemoryRejected("invalid_length")
    if redact_memory_pii(value) != value or _REDACTION.search(value):
        raise MemoryRejected("pii")


def validate_codes(codes: Collection[str], allowed: Collection[str]) -> None:
    if any(code not in allowed for code in codes):
        raise MemoryRejected("unknown_kc", "FORBIDDEN_SCOPE")


def indexed_course_codes(db: Session, courseid: int) -> set[str]:
    """Read KC identifiers from the course's indexed teaching and question content."""
    code = func.jsonb_array_elements_text(RagChunk.meta["kc_codes"])
    return set(db.scalars(select(code).where(RagChunk.courseid == courseid).distinct()))


def lock_scope(db: Session, namespace: str, identifier: str) -> None:
    db.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtextextended(f"{namespace}:{identifier}", 0)
            )
        )
    )


def unexpired(now: datetime):
    return or_(StudentMemory.expires_at.is_(None), StudentMemory.expires_at > now)


def save_memory(
    db: Session,
    userid: int,
    courseid: int,
    proposal: MemoryInput,
    allowed: Collection[str],
    *,
    now: datetime | None = None,
) -> tuple[int, bool]:
    now = now or datetime.now(UTC)
    with span("memory.write", type=proposal.type, accepted=False) as step:
        try:
            if proposal.kc_code is not None:
                validate_codes([proposal.kc_code], allowed)
                if step:
                    step.set(kc_code=proposal.kc_code)
            validate_text(proposal.content)
            validate_text(proposal.evidence, limit=1000)
        except MemoryRejected as exc:
            if step:
                step.set(reject_reason=exc.reason)
            raise

        with model_slots:
            (embedding,) = _EMBEDDER.embed([proposal.content])
        lock_scope(db, "student_memory", f"{userid}:{courseid}")
        distance = StudentMemory.embedding.op("<=>", return_type=Float)(embedding)
        existing = db.scalar(
            select(StudentMemory)
            .where(
                StudentMemory.userid == userid,
                StudentMemory.courseid == courseid,
                StudentMemory.status == "open",
                StudentMemory.type == proposal.type,
                StudentMemory.kc_code == proposal.kc_code,
                unexpired(now),
                distance < DUPLICATE_DISTANCE,
            )
            .order_by(distance, StudentMemory.id)
            .limit(1)
        )
        expires = now + PREFERENCE_TTL if proposal.type == "preference" else None
        if existing:
            if existing.last_seen_at < now:
                existing.last_seen_at = now
                existing.expires_at = expires
            memory_id = existing.id
        else:
            row = StudentMemory(
                userid=userid,
                courseid=courseid,
                **proposal.model_dump(),
                embedding=embedding,
                created_at=now,
                last_seen_at=now,
                expires_at=expires,
                source="model",
                status="open",
            )
            db.add(row)
            db.flush()
            memory_id = row.id
        if step:
            step.set(accepted=True)
        return memory_id, existing is not None


def resolve_memory(
    db: Session, userid: int, courseid: int, memory_id: int, evidence: str
) -> None:
    with span("memory.write", type="misconception", accepted=False) as step:
        try:
            validate_text(evidence, limit=1000)
            lock_scope(db, "student_memory", f"{userid}:{courseid}")
            row = db.get(StudentMemory, memory_id)
            if (
                row is None
                or (row.userid, row.courseid) != (userid, courseid)
                or row.type != "misconception"
                or row.status == "archived"
            ):
                raise MemoryRejected("unknown_memory", "NOT_FOUND")
        except MemoryRejected as exc:
            if step:
                step.set(reject_reason=exc.reason)
            raise
        if row.status == "open":
            row.status = "resolved"
            row.last_seen_at = datetime.now(UTC)
            row.evidence = evidence
        if step:
            step.set(kc_code=row.kc_code, accepted=True)
