"""Deliver Tutor escalations and retry pending Moodle notifications."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from lms.agent.guards.input_guard import redact_pii
from lms.agent.tutor.auth import Claims
from lms.agent.tutor.moodle_client import (
    EscalationReason,
    EscalationSource,
    EscalationUrgency,
    MoodleClient,
    MoodleError,
    TeacherNotification,
)
from lms.core.db import get_session
from lms.core.models import EscalationOutbox
from lms.core.tracing import current_trace_id

logger = logging.getLogger(__name__)
RETRY_INTERVAL = 5
type SubmitEscalation = Callable[..., Awaitable[dict[str, int | str | bool] | None]]


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(900, 10 * 2 ** min(attempts - 1, 7)))


def _enqueue(event_id: UUID, payload: dict) -> None:
    with get_session() as session, session.begin():
        session.add(
            EscalationOutbox(
                id=event_id,
                payload=payload,
                attempts=1,
                next_attempt_at=datetime.now(UTC) + _backoff(1),
            )
        )


def _claim_due(now: datetime) -> list[tuple[UUID, dict]]:
    with get_session() as session, session.begin():
        rows = session.scalars(
            select(EscalationOutbox)
            .where(EscalationOutbox.next_attempt_at <= now)
            .order_by(EscalationOutbox.next_attempt_at, EscalationOutbox.id)
            .limit(16)
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            row.attempts += 1
            # Reserve the next attempt before I/O so a worker crash can be retried.
            row.next_attempt_at = now + _backoff(row.attempts)
        return [(row.id, row.payload) for row in rows]


def _remove_delivered(event_ids: list[UUID]) -> None:
    with get_session() as session, session.begin():
        session.execute(
            delete(EscalationOutbox).where(EscalationOutbox.id.in_(event_ids))
        )


def _defer(event_id: UUID, retryat: int) -> None:
    with get_session() as session, session.begin():
        session.execute(
            update(EscalationOutbox)
            .where(EscalationOutbox.id == event_id)
            .values(next_attempt_at=datetime.fromtimestamp(retryat, UTC))
        )


async def _deliver(
    moodle: MoodleClient, event_id: UUID, payload: dict
) -> TeacherNotification | None:
    try:
        async with asyncio.timeout(8):
            result = await moodle.notify_teachers(**payload, requestid=event_id.hex)
    except (MoodleError, TimeoutError) as exc:
        logger.error(
            "escalation_delivery_failed event_id=%s trace_id=%s code=%s",
            event_id,
            current_trace_id(),
            exc.code if isinstance(exc, MoodleError) else "TIMEOUT",
        )
        return None
    if not result.notified and not result.retryat:
        logger.error("escalation_delivery_incomplete event_id=%s", event_id)
    return result


async def escalate(
    moodle: MoodleClient,
    claims: Claims,
    *,
    reason: EscalationReason,
    urgency: EscalationUrgency,
    summary: str,
    excerpt: str,
    source: EscalationSource,
) -> dict[str, int | str | bool] | None:
    """Return Moodle confirmation or a durable outbox receipt."""
    event_id = uuid4()
    payload = {
        "courseid": claims.courseid,
        "userid": claims.userid,
        "cmid": claims.cmid,
        "reason": reason,
        "urgency": "high" if reason == "wellbeing_concern" else urgency,
        "summary": redact_pii(summary.replace("\x00", ""))[:500],
        "excerpt": redact_pii(excerpt.replace("\x00", ""))[:500],
        "occurredat": int(datetime.now(UTC).timestamp()),
        "source": source,
    }
    queued = False
    try:
        # Commit before I/O so the report survives a disconnected chat or agent restart.
        await run_in_threadpool(_enqueue, event_id, payload)
        queued = True
    except SQLAlchemyError as exc:
        logger.critical(
            "escalation_outbox_write_failed event_id=%s trace_id=%s type=%s",
            event_id,
            current_trace_id(),
            type(exc).__name__,
        )
    result = await _deliver(moodle, event_id, payload)
    if result is not None and queued:
        try:
            if result.notified:
                await run_in_threadpool(_remove_delivered, [event_id])
            elif result.retryat:
                await run_in_threadpool(_defer, event_id, result.retryat)
        except SQLAlchemyError as exc:
            logger.error(
                "escalation_outbox_update_failed event_id=%s type=%s",
                event_id,
                type(exc).__name__,
            )
    if result is not None and result.notified:
        return {"escalation_id": result.escalation_id, "notified": True}
    if not queued:
        return None
    return {
        "escalation_id": result.escalation_id if result else str(event_id),
        "notified": False,
    }


async def retry_pending(moodle: MoodleClient) -> None:
    """Try one batch and remove only confirmed deliveries."""
    pending = await run_in_threadpool(_claim_due, datetime.now(UTC))
    results = await asyncio.gather(
        *(_deliver(moodle, event_id, payload) for event_id, payload in pending)
    )
    delivered = [
        event_id
        for (event_id, _), result in zip(pending, results, strict=True)
        if result is not None and result.notified
    ]
    if delivered:
        await run_in_threadpool(_remove_delivered, delivered)
    for (event_id, _), result in zip(pending, results, strict=True):
        if result is not None and not result.notified and result.retryat:
            await run_in_threadpool(_defer, event_id, result.retryat)


async def sweep_escalations(moodle: MoodleClient) -> None:
    """Poll the durable outbox until the agent shuts down."""
    while True:
        try:
            await retry_pending(moodle)
        except SQLAlchemyError as exc:
            logger.error("escalation_outbox_retry_failed type=%s", type(exc).__name__)
        await asyncio.sleep(RETRY_INTERVAL)
