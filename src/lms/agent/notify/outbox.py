"""Durable, rate-limited delivery with a reservation before transport I/O."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from lms.agent.analytics.domain import VIETNAM, Deferred, GateError, midnight
from lms.agent.analytics.models import NotificationOutbox
from lms.agent.notify.email import Channel, DeliveryError, UncertainDelivery

BACKOFF = (1, 5, 15)


@dataclass(frozen=True)
class DeliveryPolicy:
    maximum: int | None = 5
    quiet: tuple[time, time] | None = None


def message_key(*parts: object) -> str:
    return sha256("|".join(map(str, parts)).encode()).hexdigest()


def enqueue(
    db: Session,
    run_id: UUID,
    payloads: list[dict],
    now: datetime,
    *,
    alert_key: str = "digest",
    dedupe_scope: str | None = None,
) -> int:
    queued = 0
    for payload in payloads:
        teacher_id = payload["teacher_id"]
        inserted = db.scalar(
            insert(NotificationOutbox)
            .values(
                idempotency_key=message_key(
                    dedupe_scope or run_id, teacher_id, "email", alert_key
                ),
                run_id=run_id,
                teacher_id=teacher_id,
                channel="email",
                alert_key=alert_key,
                payload=payload,
                created_at=now,
                next_attempt_at=now,
            )
            .on_conflict_do_nothing()
            .returning(NotificationOutbox.idempotency_key)
        )
        queued += inserted is not None
    return queued


def _quiet_end(now: datetime, start: time, end: time) -> datetime | None:
    current = now.time()
    if start < end and start <= current < end:
        return datetime.combine(now.date(), end, VIETNAM)
    if start > end and (current >= start or current < end):
        day = now.date() + timedelta(days=current >= start)
        return datetime.combine(day, end, VIETNAM)
    return None


def quiet_until(
    now: datetime, policy: DeliveryPolicy, severity: str
) -> datetime | None:
    if severity == "critical":
        return None
    local = now.astimezone(VIETNAM)
    ends = [_quiet_end(local, time(21), time(6))]
    if policy.quiet:
        ends.append(_quiet_end(local, *policy.quiet))
    return max((end for end in ends if end), default=None)


def _daily_count(db: Session, teacher: int, now: datetime) -> int:
    day = now.astimezone(VIETNAM).date()
    return db.scalar(
        select(func.count())
        .select_from(NotificationOutbox)
        .where(
            NotificationOutbox.teacher_id == teacher,
            NotificationOutbox.status.in_(("sent", "sending", "uncertain")),
            NotificationOutbox.sent_at >= midnight(day),
            NotificationOutbox.sent_at < midnight(day + timedelta(days=1)),
        )
    )


async def deliver(
    db: Session,
    rows: list[NotificationOutbox],
    channel: Channel,
    check: Callable[[list[NotificationOutbox]], Awaitable[dict[int, DeliveryPolicy]]],
    now: Callable[[], datetime],
    *,
    retry_failed: bool = False,
) -> None:
    """The caller holds the delivery lock through all budget checks and sends."""
    pending = [row for row in rows if row.status not in ("sent", "suppressed")]
    if not pending:
        return
    await check(pending)
    if any(
        row.status == "uncertain"
        or (row.status == "sending" and not row.payload.get("replay_safe", False))
        for row in pending
    ):
        raise GateError("mail_delivery_uncertain")
    waiting = False
    for row in pending:
        if row.status == "failed":
            if not retry_failed:
                raise GateError("mail_retries_exhausted")
            row.attempts = 0
            row.next_attempt_at = now()
            row.status = "queued"
        if row.status == "sending":
            if not channel.replay_safe:
                raise GateError("mail_backend_changed")
            # The filename is the idempotency key. A retry returns the existing file.
            row.status = "queued"
            row.sent_at = None
        current = now()
        if row.next_attempt_at > current:
            waiting = True
            continue
        policies = await check([row])
        policy = policies[row.teacher_id]
        current = now()
        until = quiet_until(current, policy, row.payload["severity"])
        if until:
            row.next_attempt_at = until
            waiting = True
            db.commit()
            continue
        if policy.maximum is not None and _daily_count(
            db, row.teacher_id, current
        ) >= min(5, policy.maximum):
            row.status = "suppressed"
            row.last_error = "daily_limit"
            db.commit()
            continue
        row.attempts += 1
        row.payload = {**row.payload, "replay_safe": channel.replay_safe}
        row.status = "sending"
        row.sent_at = current
        db.commit()
        try:
            channel.send(row.idempotency_key, row.payload)
        except UncertainDelivery:
            row.status = "uncertain"
            row.last_error = "mail_delivery_uncertain"
            db.commit()
            raise GateError("mail_delivery_uncertain") from None
        except DeliveryError:
            row.sent_at = None
            row.last_error = "mail_transport_failed"
            if row.attempts > len(BACKOFF):
                row.status = "failed"
                db.commit()
                raise GateError("mail_retries_exhausted") from None
            row.status = "queued"
            row.next_attempt_at = now() + timedelta(minutes=BACKOFF[row.attempts - 1])
            waiting = True
        else:
            row.status = "sent"
            row.last_error = None
        db.commit()
    if waiting:
        raise Deferred
