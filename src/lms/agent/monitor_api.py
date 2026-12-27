"""Expose aggregate agent health to Moodle's site-admin monitor."""

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from lms.agent import agent_monitor, guard_monitor, signing
from lms.agent.analytics.domain import VIETNAM, midnight
from lms.agent.analytics.models import AnalyticsRun, NotificationOutbox
from lms.agent.tutor.feedback import feedback_days
from lms.core.config import Settings, get_settings
from lms.core.db import get_session

router = APIRouter()
_MAX_BODY_BYTES = 1024
# Monitor titles are fixed. The email subject and alert-key suffix may contain details.
_ALERT_TITLES = {
    "agent_error_rate": "Tỉ lệ lỗi của agent đạt ngưỡng",
    "analytics_run_failed": "Quy trình thống kê cần kiểm tra",
    "content_batch_errors": "Batch xử lý nội dung có mục lỗi",
    "escalation": "Yêu cầu hỗ trợ chưa được xử lý sau 30 phút",
    "fallback_spike": "Tỉ lệ trả lời dự phòng tăng đột biến",
    "judge_pass_rate_low": "Tỉ lệ đạt của Trợ giảng AI dưới ngưỡng ba ngày liên tiếp",
    "judge_protected_answer_leak": "Phát hiện lộ đáp án trong lượt được bảo vệ",
    "leak_fail_closed": "Bộ kiểm tra đáp án đóng an toàn vượt ngưỡng",
    "llm_daily_cost": "Chi phí LLM trong ngày vượt ngân sách",
}


class MonitorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    timestamp: PositiveInt
    days: Annotated[int, Field(ge=1, le=30)]


def _alerts(db: Session, now: datetime) -> tuple[list[dict], int]:
    # Older outbox rows only have the originating run's start as a stable timestamp.
    created = func.coalesce(NotificationOutbox.created_at, AnalyticsRun.started_at)
    within_scope = (
        AnalyticsRun.run_type == guard_monitor.OUTBOX_RUN_TYPE,
        created <= now,
    )
    alert_type = func.split_part(NotificationOutbox.alert_key, ":", 1)
    rows = db.execute(
        select(alert_type, NotificationOutbox.status, created)
        .join(AnalyticsRun)
        .where(*within_scope)
        .order_by(created.desc(), NotificationOutbox.idempotency_key)
        .limit(20)
    )
    alerts = [
        {
            "type": kind if kind in _ALERT_TITLES else "unknown",
            "title": _ALERT_TITLES.get(kind, "Cảnh báo hệ thống"),
            "status": status,
            "created_at": created_at,
        }
        for kind, status, created_at in rows
    ]
    today = midnight(now.astimezone(VIETNAM).date())
    alerts_today = db.scalar(
        select(func.count())
        .select_from(NotificationOutbox)
        .join(AnalyticsRun)
        .where(*within_scope, created >= today)
    )
    return alerts, alerts_today


def _tutor_quality(db: Session, now: datetime, days: int) -> list[dict]:
    judge = {row.day: row for row in guard_monitor.judge_days(db, now, days)}
    feedback = {row.day: row for row in feedback_days(db, now, days)}
    result = []
    for day in sorted(judge.keys() | feedback.keys(), reverse=True):
        score = judge.get(day)
        votes = feedback.get(day)
        result.append(
            {
                "day": day,
                "pass_rate": score.pass_rate if score else None,
                "samples": score.samples if score else 0,
                "up": votes.up if votes else 0,
                "down": votes.down if votes else 0,
            }
        )
    return result


def _summary(now: datetime, days: int) -> dict:
    with get_session() as db:
        agents = [row.to_json() for row in agent_monitor.agent_days(db, now, days)]
        alerts, alerts_today = _alerts(db, now)
        tutor_quality = _tutor_quality(db, now, days)
        guard = [
            dict(
                asdict(row),
                wellbeing_rate=row.wellbeing / row.turns,
                escalate_rate=row.escalate / row.turns,
                fallback_rate=row.fallback_rate,
            )
            for row in guard_monitor.guard_days(db, now, days)
        ]
    return {
        "agents": agents,
        "alerts": alerts,
        "alerts_today": alerts_today,
        "tutor_quality": tutor_quality,
        "guard": guard,
        "generated_at": now,
    }


@router.post("/agent-monitor/summary")
async def monitor_summary(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    signature: Annotated[str, Header(alias="X-AITutor-Signature")] = "",
) -> dict:
    """Return only aggregate data after authenticating the Moodle server."""
    secret = settings.aitutor_jwt_secret
    if not secret:
        raise HTTPException(503, "Dịch vụ giám sát chưa được cấu hình.")
    if not signature:
        raise HTTPException(401, "Chữ ký giám sát không hợp lệ.")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_BODY_BYTES:
            raise HTTPException(413, "Yêu cầu giám sát quá lớn.")
        body.extend(chunk)
    encoded = bytes(body)
    if not signing.verify_signature(
        encoded, signature, secret.get_secret_value(), signing.MONITOR_SUMMARY
    ):
        raise HTTPException(401, "Chữ ký giám sát không hợp lệ.")
    try:
        payload = MonitorRequest.model_validate_json(encoded)
    except ValidationError:
        raise HTTPException(422, "Tham số giám sát không hợp lệ.") from None

    now = datetime.now(UTC)
    if not signing.timestamp_is_current(payload.timestamp, now):
        raise HTTPException(401, "Yêu cầu giám sát đã hết hạn.")
    try:
        return await run_in_threadpool(_summary, now, payload.days)
    except SQLAlchemyError:
        raise HTTPException(503, "Dịch vụ giám sát tạm thời gián đoạn.") from None
