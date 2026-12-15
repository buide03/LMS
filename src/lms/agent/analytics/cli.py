"""Run, resume, and inspect the analytics pipeline."""

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from uuid import UUID

import httpx
import typer
from redis import Redis, RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from lms.agent.analytics.domain import VIETNAM, GateError, Mode, RunType
from lms.agent.analytics.models import (
    AnalyticsRun,
    AnalyticsRunStep,
    NotificationOutbox,
)
from lms.agent.analytics.pipeline import Pipeline
from lms.agent.analytics.snapshot import AnalyticsMoodle
from lms.agent.analytics.workflow import RunSpec, Workflow
from lms.agent.notify.email import email_channel
from lms.core.config import get_settings
from lms.core.db import get_engine, get_session

app = typer.Typer(add_completion=False, help="Tổng hợp hoạt động học tập trên Moodle.")


def clock() -> datetime:
    return datetime.now(UTC)


@asynccontextmanager
async def runtime(
    *, approve_critical: bool = False, retry_failed: bool = False
) -> AsyncIterator[Workflow]:
    settings = get_settings()
    token = settings.moodle_ws_token
    with (
        get_engine().connect() as conn,
        Session(bind=conn, expire_on_commit=False) as db,
        Redis.from_url(
            settings.redis_url, socket_connect_timeout=2, socket_timeout=5
        ) as redis,
    ):
        async with httpx.AsyncClient() as http:
            moodle = AnalyticsMoodle(
                http,
                settings.moodle_url,
                token.get_secret_value() if token else "",
                ws_url=settings.moodle_ws_url,
            )
            yield Workflow(
                Pipeline(
                    db,
                    moodle,
                    email_channel(settings),
                    settings,
                    clock,
                    approve_critical=approve_critical,
                    retry_failed=retry_failed,
                ),
                redis,
            )


def summary(run: AnalyticsRun) -> dict:
    return {
        "id": str(run.id),
        "course": run.courseid,
        "date": run.run_date.isoformat(),
        "type": run.run_type,
        "mode": run.mode,
        "status": run.status,
        "error": run.error,
    }


def _print(payload: dict) -> None:
    typer.echo(json.dumps(payload, ensure_ascii=False))


def _run_date(value: str | None, *, previous_day: bool = False) -> date:
    try:
        return (
            date.fromisoformat(value)
            if value
            else clock().astimezone(VIETNAM).date() - timedelta(days=previous_day)
        )
    except ValueError:
        raise typer.BadParameter(
            "Ngày phải theo định dạng YYYY-MM-DD.", param_hint="--date"
        ) from None


def _execute(coro) -> None:
    try:
        failures = asyncio.run(coro)
    except (GateError, SQLAlchemyError, RedisError) as exc:
        error = str(exc) if isinstance(exc, GateError) else type(exc).__name__
        _print({"status": "failed", "error": error})
        raise typer.Exit(1) from None
    if failures:
        raise typer.Exit(1)


async def _start(spec: RunSpec) -> bool:
    async with runtime() as workflow:
        run = await workflow.run(spec)
        _print(summary(run))
        return run.status == "failed"


@app.command("run")
def run_command(
    course: Annotated[int, typer.Option(min=1)],
    kind: Annotated[RunType, typer.Option("--type")],
    mode: Annotated[Mode, typer.Option()] = Mode.SHADOW,
    day: Annotated[str | None, typer.Option("--date")] = None,
) -> None:
    """Chạy báo cáo lớp theo ngày hoặc tuần."""
    if kind == RunType.STUDENT:
        raise typer.BadParameter(
            "Dùng lệnh student cho báo cáo cá nhân.", param_hint="--type"
        )
    _execute(
        _start(
            RunSpec(
                course,
                _run_date(day, previous_day=True),
                kind,
                mode,
                7 if kind == RunType.WEEKLY else 1,
            )
        )
    )


@app.command()
def student(
    course: Annotated[int, typer.Option(min=1)],
    student: Annotated[int, typer.Option(min=1)],
    days: Annotated[int, typer.Option(min=1, max=365)] = 30,
    mode: Annotated[Mode, typer.Option()] = Mode.SHADOW,
    day: Annotated[str | None, typer.Option("--date")] = None,
) -> None:
    """Tổng hợp tiến bộ của một học sinh."""
    _execute(
        _start(RunSpec(course, _run_date(day), RunType.STUDENT, mode, days, student))
    )


async def _resume(
    run_id: UUID | None, *, approve_critical: bool, retry_failed: bool
) -> bool:
    async with runtime(
        approve_critical=approve_critical, retry_failed=retry_failed
    ) as workflow:
        if run_id:
            ids = [run_id]
        else:
            ids = list(
                workflow.db.scalars(
                    select(AnalyticsRun.id)
                    .where(
                        AnalyticsRun.status == "waiting",
                        select(NotificationOutbox.run_id)
                        .where(
                            NotificationOutbox.run_id == AnalyticsRun.id,
                            NotificationOutbox.status == "queued",
                            NotificationOutbox.next_attempt_at <= clock(),
                        )
                        .exists(),
                    )
                    .order_by(AnalyticsRun.started_at)
                )
            )
            workflow.db.rollback()
        failed = False
        for uid in ids:
            try:
                run = await workflow.resume(uid)
            except GateError as exc:
                if run_id or str(exc) != "run_locked":
                    raise
                continue
            _print(summary(run))
            failed |= run.status == "failed"
        return failed


@app.command()
def resume(
    run_id: Annotated[UUID | None, typer.Option("--run")] = None,
    due: Annotated[bool, typer.Option()] = False,
    approve_critical: Annotated[bool, typer.Option()] = False,
    retry_failed: Annotated[bool, typer.Option()] = False,
) -> None:
    """Tiếp tục một lượt chạy hoặc giao các email đã đến giờ."""
    if bool(run_id) == due or (due and (approve_critical or retry_failed)):
        raise typer.BadParameter(
            "Chọn --run hoặc --due. Phê duyệt và thử lại cần --run."
        )
    _execute(
        _resume(run_id, approve_critical=approve_critical, retry_failed=retry_failed)
    )


@app.command()
def status(run_id: Annotated[UUID, typer.Option("--run")]) -> None:
    """Xem trạng thái và mã lỗi của từng bước."""
    try:
        with get_session() as db:
            run = db.get(AnalyticsRun, run_id)
            if run is None:
                _print({"error": "run_not_found"})
                raise typer.Exit(1)
            steps = db.scalars(
                select(AnalyticsRunStep)
                .where(
                    AnalyticsRunStep.run_id == run.id,
                )
                .order_by(AnalyticsRunStep.step_no)
            )
            rows = db.scalars(
                select(NotificationOutbox).where(NotificationOutbox.run_id == run.id)
            )
            _print(
                {
                    **summary(run),
                    "steps": [
                        {"name": step.name, "status": step.status, "error": step.error}
                        for step in steps
                    ],
                    "outbox": [
                        {
                            "status": row.status,
                            "attempts": row.attempts,
                            "error": row.last_error,
                        }
                        for row in rows
                    ],
                }
            )
    except SQLAlchemyError as exc:
        _print({"error": type(exc).__name__})
        raise typer.Exit(1) from None


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    app()


if __name__ == "__main__":
    main()
