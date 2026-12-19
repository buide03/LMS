"""Create idempotent runs and resume from their last durable checkpoint."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

from redis import Redis, RedisError
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from lms.agent.analytics.domain import (
    STEPS,
    VIETNAM,
    Deferred,
    GateError,
    Mode,
    RunType,
)
from lms.agent.analytics.models import (
    AnalyticsRun,
    AnalyticsRunStep,
    NotificationOutbox,
    RunPseudonym,
)
from lms.agent.analytics.pipeline import Pipeline, postgres_lock
from lms.agent.tutor.audit import TurnAudit
from lms.core.tracing import sample_trace, span, trace_context

logger = logging.getLogger(__name__)
_SOURCE_QUALITY_ERRORS = {
    "stale_moodle_log",
    "enrolment_coverage",
    "duplicate_module",
    "duplicate_attempt",
    "orphan_activity",
    "activity_timestamp",
    "tutor_daily_mismatch",
}


@contextmanager
def redis_lock(redis: Redis, courseid: int) -> Iterator[None]:
    lock = redis.lock(f"analytics:course:{courseid}", timeout=3600, blocking=False)
    if not lock.acquire():
        raise GateError("run_locked")
    try:
        yield
    finally:
        try:
            lock.release()
        except RedisError:
            logger.warning("analytics_redis_release_failed courseid=%s", courseid)


@dataclass(frozen=True)
class RunSpec:
    course: int
    date: date
    type: RunType
    mode: Mode
    days: int
    student: int | None = None


class Workflow:
    def __init__(self, pipeline: Pipeline, redis: Redis):
        self.pipeline = pipeline
        self.db = pipeline.db
        self.clock = pipeline.clock
        self.redis = redis

    async def run(self, spec: RunSpec) -> AnalyticsRun:
        if (
            spec.course < 1
            or spec.date > self.clock().astimezone(VIETNAM).date()
            or not 1 <= spec.days <= 365
            or (spec.type == RunType.STUDENT) != (spec.student is not None)
            or (spec.student is not None and spec.student < 1)
        ):
            raise GateError("invalid_run_scope")
        with (
            redis_lock(self.redis, spec.course),
            postgres_lock(self.db, f"analytics:course:{spec.course}"),
        ):
            run = self.db.scalar(
                select(AnalyticsRun).where(
                    AnalyticsRun.courseid == spec.course,
                    AnalyticsRun.run_date == spec.date,
                    AnalyticsRun.run_type == spec.type,
                )
            )
            if run:
                if (run.student_id, run.mode, run.days) != (
                    spec.student,
                    spec.mode,
                    spec.days,
                ):
                    raise GateError("run_key_conflict")
                return run
            run = AnalyticsRun(
                id=uuid4(),
                courseid=spec.course,
                run_date=spec.date,
                run_type=spec.type,
                mode=spec.mode,
                days=spec.days,
                student_id=spec.student,
                status="running",
                started_at=self.clock(),
            )
            self.db.add(run)
            self.db.flush()
            self.db.add_all(
                [
                    AnalyticsRunStep(
                        run_id=run.id, step_no=index, name=name, status="pending"
                    )
                    for index, name in enumerate(STEPS, 1)
                ]
            )
            self.db.commit()
            return await self._execute(run)

    async def resume(self, run_id: UUID) -> AnalyticsRun:
        courseid = self.db.scalar(
            select(AnalyticsRun.courseid).where(AnalyticsRun.id == run_id)
        )
        self.db.rollback()
        if courseid is None:
            raise GateError("run_not_found")
        with (
            redis_lock(self.redis, courseid),
            postgres_lock(self.db, f"analytics:course:{courseid}"),
        ):
            run = self.db.get(AnalyticsRun, run_id)
            if run is None:
                raise GateError("run_not_found")
            if run.status == "completed":
                return run
            if run.error in _SOURCE_QUALITY_ERRORS:
                self.db.execute(
                    delete(RunPseudonym).where(RunPseudonym.run_id == run.id)
                )
                for checkpoint in self.steps(run.id)[1:3]:
                    checkpoint.status = "pending"
                    checkpoint.output_ref = None
                self.db.commit()
            return await self._execute(run)

    def steps(self, run_id: UUID) -> list[AnalyticsRunStep]:
        return list(
            self.db.scalars(
                select(AnalyticsRunStep)
                .where(
                    AnalyticsRunStep.run_id == run_id,
                )
                .order_by(AnalyticsRunStep.step_no)
            )
        )

    async def _execute(self, run: AnalyticsRun) -> AnalyticsRun:
        settings = self.pipeline.settings
        with trace_context():
            trace = sample_trace(
                "analytics",
                enabled=settings.trace_enabled,
                sample_rate=settings.trace_sample_rate,
                courseid=run.courseid,
                mode=run.mode,
            )
            try:
                await self._run_steps(run)
            finally:
                if trace:
                    trace.finish()
                    audit = TurnAudit(None, "", trace)
                    trace.fields["session_id"] = str(run.id)
                    audit.export_trace()
                    try:
                        audit.persist_trace(self.db)
                        self.db.commit()
                    except SQLAlchemyError as exc:
                        self.db.rollback()
                        logger.warning(
                            "analytics_trace_failed type=%s", type(exc).__name__
                        )
        return run

    async def _run_steps(self, run: AnalyticsRun) -> None:
        state = {}
        checkpoints = self.steps(run.id)
        if tuple(item.name for item in checkpoints) != STEPS:
            raise GateError("invalid_checkpoints")
        run.status, run.finished_at, run.error = "running", None, None
        self.db.commit()
        for step in checkpoints:
            if step.status == "done":
                state[step.name] = step.output_ref
                continue
            step.status, step.started_at, step.finished_at = (
                "running",
                self.clock(),
                None,
            )
            step.error = None
            self.db.commit()
            with span(f"analytics.{step.name}", step_no=step.step_no) as trace_step:
                try:
                    operation = getattr(self.pipeline, step.name)
                    output = await operation(run, state)
                    step.status, step.output_ref, step.finished_at = (
                        "done",
                        output,
                        self.clock(),
                    )
                    if step.name == "record":
                        run.status, run.finished_at = "completed", self.clock()
                    self.db.commit()
                    state[step.name] = output
                except Deferred:
                    self.db.rollback()
                    step.status, step.finished_at = "pending", self.clock()
                    run.status = "waiting"
                    self.db.commit()
                    if trace_step:
                        trace_step.status = trace_step.trace.status = "blocked"
                    return
                except Exception as exc:  # noqa: BLE001 - Persist every gate failure.
                    if trace_step:
                        trace_step.status, trace_step.error_type = (
                            "error",
                            type(exc).__name__,
                        )
                        trace_step.trace.fail(exc)
                    self._record_failure(run, step, exc)
                    return

    def _record_failure(
        self, run: AnalyticsRun, step: AnalyticsRunStep, exc: Exception
    ) -> None:
        self.db.rollback()
        error = str(exc) if isinstance(exc, GateError) else type(exc).__name__
        step.status, step.finished_at, step.error = "failed", self.clock(), error
        run.status, run.finished_at, run.error = "failed", self.clock(), error
        if step.name == "deliver":
            self.db.execute(
                delete(NotificationOutbox).where(
                    NotificationOutbox.run_id == run.id,
                    NotificationOutbox.attempts == 0,
                    NotificationOutbox.status == "queued",
                )
            )
        self.db.commit()
        logger.error(
            "analytics_run_failed run=%s step=%s code=%s", run.id, step.name, error
        )
        try:
            self.pipeline.notify_admin(run, step.name, error)
        except Exception as failure:  # noqa: BLE001 - Admin email is best effort.
            logger.warning(
                "analytics_admin_notification_failed type=%s", type(failure).__name__
            )
