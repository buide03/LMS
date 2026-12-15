"""Authenticated internal course summary endpoint for Moodle teacher reports."""

import hmac
import re
from collections import defaultdict
from datetime import UTC, datetime
from statistics import mean
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, PositiveInt, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from lms.agent.memory.models import KcMastery, StudentMemory, TutorSession
from lms.core.config import Settings, get_settings
from lms.core.db import get_session
from lms.core.models import AgentTrace

router = APIRouter()
_SIGNATURE_CONTEXT = b"aitutor:course_report:v1\n"
_MAX_BODY = 16_384
_MAX_CLOCK_SKEW_S = 300
_MAX_RECENT_SESSIONS = 10


class CourseReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    courseid: PositiveInt
    timestamp: PositiveInt
    userid: PositiveInt | None = None


def sign_payload(body: bytes, secret: str) -> str:
    """Return the hex HMAC-SHA256 signature for a course report request body."""
    return hmac.digest(secret.encode(), _SIGNATURE_CONTEXT + body, "sha256").hex()


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    return hmac.compare_digest(sign_payload(body, secret), signature)


def _epoch(value: datetime) -> int:
    if value.tzinfo is None:
        return int(value.replace(tzinfo=UTC).timestamp())
    return int(value.timestamp())


def build_course_summary(
    db: Session,
    courseid: int,
    *,
    now: datetime,
    userid: int | None = None,
) -> dict:
    """Aggregate structured Tutor, session, mastery, and misconception metrics."""
    trace_where = [
        AgentTrace.agent == "tutor",
        AgentTrace.courseid == courseid,
        AgentTrace.userid.is_not(None),
    ]
    mastery_where = [KcMastery.courseid == courseid]
    memory_where = [
        StudentMemory.courseid == courseid,
        StudentMemory.type == "misconception",
        StudentMemory.status == "open",
        StudentMemory.expires_at.is_(None) | (StudentMemory.expires_at > now),
    ]
    session_where = [TutorSession.courseid == courseid]
    if userid is not None:
        trace_where.append(AgentTrace.userid == userid)
        mastery_where.append(KcMastery.userid == userid)
        memory_where.append(StudentMemory.userid == userid)
        session_where.append(TutorSession.userid == userid)

    students: dict[int, dict] = defaultdict(
        lambda: {
            "tutor_turns": 0,
            "tutor_sessions": 0,
            "max_hint_level": 0,
            "answer_seeking_blocked": 0,
            "last_tutor_at": 0,
            "avg_mastery_pct": None,
            "weak_kc_count": 0,
            "mastery_items": [],
            "open_misconceptions": [],
            "recent_sessions": [],
        }
    )
    session_sets: dict[int, set[str]] = defaultdict(set)

    trace_rows = db.execute(
        select(
            AgentTrace.userid,
            AgentTrace.session_id,
            AgentTrace.started_at,
            AgentTrace.hint_level,
            AgentTrace.answer_seeking_blocked,
        ).where(*trace_where)
    ).all()
    for row in trace_rows:
        uid = int(row.userid)
        entry = students[uid]
        entry["tutor_turns"] += 1
        if row.session_id:
            session_sets[uid].add(row.session_id)
        entry["max_hint_level"] = max(entry["max_hint_level"], int(row.hint_level or 0))
        entry["answer_seeking_blocked"] += int(bool(row.answer_seeking_blocked))
        entry["last_tutor_at"] = max(entry["last_tutor_at"], _epoch(row.started_at))

    mastery_rows = db.scalars(
        select(KcMastery)
        .where(*mastery_where)
        .order_by(KcMastery.p_mastery.asc(), KcMastery.kc_code.asc())
    ).all()
    mastery_by_user: dict[int, list[float]] = defaultdict(list)
    for row in mastery_rows:
        uid = int(row.userid)
        entry = students[uid]
        mastery_by_user[uid].append(float(row.p_mastery))
        if row.p_mastery < 0.5:
            entry["weak_kc_count"] += 1
        entry["mastery_items"].append(
            {
                "kc_code": row.kc_code,
                "mastery_pct": round(float(row.p_mastery) * 100, 1),
                "attempts": int(row.attempts),
                "correct": int(row.correct),
                "trend_7d": round(float(row.trend_7d) * 100, 1),
            }
        )
    for uid, scores in mastery_by_user.items():
        students[uid]["avg_mastery_pct"] = round(mean(scores) * 100, 1)

    memory_rows = db.scalars(
        select(StudentMemory)
        .where(*memory_where)
        .order_by(StudentMemory.last_seen_at.desc(), StudentMemory.id.desc())
    ).all()
    for row in memory_rows:
        uid = int(row.userid)
        students[uid]["open_misconceptions"].append(
            {
                "kc_code": row.kc_code or "",
                "content": row.content,
                "last_seen_at": _epoch(row.last_seen_at),
            }
        )

    session_rows = db.scalars(
        select(TutorSession)
        .where(*session_where)
        .order_by(TutorSession.ended_at.desc(), TutorSession.session_id.asc())
    ).all()
    for row in session_rows:
        uid = int(row.userid)
        session_sets[uid].add(row.session_id)
        entry = students[uid]
        if len(entry["recent_sessions"]) >= _MAX_RECENT_SESSIONS:
            continue
        attention = row.needs_teacher_attention or {}
        reason = (
            attention.get("reason_code")
            if attention.get("flag") is True and attention.get("reason_code") != "none"
            else None
        )
        topics = [
            {
                "kc_code": str(topic.get("kc_code") or ""),
                "understanding": str(topic.get("understanding") or "unknown"),
                "asked_about": (
                    str(topic["asked_about"])
                    if isinstance(topic.get("asked_about"), str)
                    and topic["asked_about"]
                    else None
                ),
            }
            for topic in (row.topics or [])
            if isinstance(topic, dict) and topic.get("kc_code")
        ]
        entry["recent_sessions"].append(
            {
                "ended_at": _epoch(row.ended_at),
                "turns": int(row.turns),
                "max_hint_level": int(row.max_hint_level),
                "summary": row.summary,
                "topics": topics,
                "attention_reason": reason,
            }
        )

    for uid, ids in session_sets.items():
        students[uid]["tutor_sessions"] = len(ids)

    return {
        "courseid": courseid,
        "students": {str(uid): data for uid, data in sorted(students.items())},
    }


def _query(req: CourseReportRequest, now: datetime) -> dict:
    with get_session() as db:
        return build_course_summary(db, req.courseid, now=now, userid=req.userid)


@router.post("/reports/course_summary")
async def course_summary(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    signature: Annotated[str, Header(alias="X-AITutor-Signature")] = "",
) -> dict:
    secret = settings.aitutor_jwt_secret
    if not secret or not signature:
        raise HTTPException(401, "Chữ ký báo cáo không hợp lệ.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_BODY:
            raise HTTPException(413, "Yêu cầu vượt quá kích thước cho phép.")
        body.extend(chunk)
    encoded = bytes(body)
    if not verify_signature(encoded, signature, secret.get_secret_value()):
        raise HTTPException(401, "Chữ ký báo cáo không hợp lệ.")
    try:
        payload = CourseReportRequest.model_validate_json(encoded)
    except ValidationError:
        raise HTTPException(422, "Tham số báo cáo không hợp lệ.") from None
    now = datetime.now(UTC)
    if abs(int(now.timestamp()) - payload.timestamp) > _MAX_CLOCK_SKEW_S:
        raise HTTPException(401, "Yêu cầu báo cáo đã hết hạn.")
    try:
        return await run_in_threadpool(_query, payload, now)
    except SQLAlchemyError:
        raise HTTPException(
            503, "Tạm thời không đọc được số liệu Trợ giảng AI."
        ) from None
