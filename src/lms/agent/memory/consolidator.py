"""Archive stale memories and merge equivalent open notes."""

import asyncio
import logging
import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from lms.agent.memory.models import StudentMemory
from lms.agent.memory.validator import DUPLICATE_DISTANCE, PREFERENCE_TTL, lock_scope
from lms.core.db import get_session

logger = logging.getLogger(__name__)


def is_stale(row: StudentMemory, now: datetime) -> bool:
    if row.expires_at is not None and row.expires_at <= now:
        return True
    match row.type:
        case "preference":
            return now - row.last_seen_at >= PREFERENCE_TTL
        case "session_summary":
            return now - row.created_at > timedelta(days=30)
        case "misconception" if row.status == "open":
            return now - row.last_seen_at > timedelta(days=60)
        case _:
            return False


def cosine(left: list[float], right: list[float]) -> float:
    norm = math.hypot(*left) * math.hypot(*right)
    return sum(a * b for a, b in zip(left, right, strict=True)) / norm if norm else 0.0


def merge_open_rows(rows: list[StudentMemory], now: datetime) -> int:
    representatives = defaultdict(list)
    changed = 0
    for row in sorted(
        rows, key=lambda item: (item.last_seen_at, item.id), reverse=True
    ):
        matches = representatives[row.type, row.kc_code]
        duplicate = row.status == "open" and any(
            cosine(row.embedding, other.embedding) > 1 - DUPLICATE_DISTANCE
            for other in matches
        )
        if is_stale(row, now) or duplicate:
            row.status = "archived"
            changed += 1
        elif row.status == "open":
            matches.append(row)
    return changed


def consolidate(*, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    with get_session() as db:
        scopes = db.execute(
            select(StudentMemory.userid, StudentMemory.courseid)
            .where(StudentMemory.status != "archived")
            .distinct()
        ).all()
    changed = 0
    for userid, courseid in scopes:
        with get_session() as db, db.begin():
            lock_scope(db, "student_memory", f"{userid}:{courseid}")
            rows = db.scalars(
                select(StudentMemory).where(
                    StudentMemory.userid == userid,
                    StudentMemory.courseid == courseid,
                    StudentMemory.status != "archived",
                )
            ).all()
            changed += merge_open_rows(rows, now)
    return changed


async def consolidate_weekly() -> None:
    while True:
        try:
            await run_in_threadpool(consolidate)
        except SQLAlchemyError as exc:
            logger.warning("memory_consolidate_failed type=%s", type(exc).__name__)
            await asyncio.sleep(60)
        else:
            await asyncio.sleep(timedelta(days=7).total_seconds())
