"""Inspect and expire persisted agent traces."""

import asyncio
import json
import re
import sys
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import typer
from sqlalchemy import delete, distinct, func, or_, select
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from lms.agent import agent_monitor, guard_monitor
from lms.agent.analytics.domain import Deferred, GateError
from lms.agent.analytics.pipeline import postgres_lock
from lms.agent.tutor.feedback import feedback_days
from lms.core.config import get_settings
from lms.core.db import get_engine, get_session
from lms.core.models import (
    AgentSpan,
    AgentTrace,
    AgentTracePayload,
    ChatMessage,
    GuardEvent,
    ToolCallLog,
)
from lms.core.tracing import STATUSES

app = typer.Typer(no_args_is_help=True)
traces = typer.Typer(no_args_is_help=True)
app.add_typer(traces, name="trace")


def _cutoff(value: str) -> datetime:
    match = re.fullmatch(r"([1-9][0-9]{0,5})([mhd])", value)
    if match is None:
        raise typer.BadParameter("Dùng khoảng thời gian dương như 30m, 1h hoặc 90d.")
    amount, unit = match.groups()
    minutes = int(amount) * {"m": 1, "h": 60, "d": 1440}[unit]
    try:
        return datetime.now(UTC) - timedelta(minutes=minutes)
    except OverflowError:
        raise typer.BadParameter("Khoảng thời gian vượt phạm vi ngày hỗ trợ.") from None


@contextmanager
def _session() -> Iterator[Session]:
    try:
        with get_session() as session, session.begin():
            yield session
    except (SQLAlchemyError, OSError, ValueError) as exc:
        typer.echo(f"Lỗi cơ sở dữ liệu ({type(exc).__name__}).", err=True)
        raise typer.Exit(1) from None


@traces.command("list")
def list_traces(
    since: str = "1h",
    status: str | None = None,
    slow_ms: Annotated[int | None, typer.Option(min=0)] = None,
    cmid: Annotated[int | None, typer.Option(min=1)] = None,
    limit: Annotated[int, typer.Option(min=1)] = 50,
) -> None:
    if status is not None and status not in STATUSES:
        raise typer.BadParameter(f"Chọn trạng thái trong {', '.join(STATUSES)}.")
    query = select(AgentTrace).where(AgentTrace.started_at >= _cutoff(since))
    if status is not None:
        query = query.where(AgentTrace.status == status)
    if slow_ms is not None:
        query = query.where(AgentTrace.duration_ms >= slow_ms)
    if cmid is not None:
        query = query.where(AgentTrace.cmid == cmid)
    query = query.order_by(AgentTrace.started_at.desc(), AgentTrace.trace_id).limit(
        limit
    )
    typer.echo(
        "trace_id                             started_at                status                duration_ms ttfb_ms rounds USD"
    )
    with _session() as session:
        for turn in session.scalars(query):
            ttfb = "-" if turn.ttfb_ms is None else turn.ttfb_ms
            typer.echo(
                f"{turn.trace_id} {turn.started_at.isoformat(timespec='seconds'):25} "
                f"{turn.status:21} {turn.duration_ms:11} {ttfb!s:>7} "
                f"{turn.llm_rounds:6} {turn.cost_usd_est:.9f}"
            )


def _waterfall(turn: AgentTrace, steps: list[AgentSpan]) -> None:
    children = defaultdict(list)
    for step in steps:
        children[step.parent_span_id].append(step)
    typer.echo("offset_ms duration_ms waterfall                        span")

    def visit(step: AgentSpan, depth: int) -> None:
        offset = max(
            0, round((step.started_at - turn.started_at).total_seconds() * 1000)
        )
        scale = max(turn.duration_ms, 1)
        start = min(29, round(offset * 30 / scale))
        width = max(1, min(30 - start, round(step.duration_ms * 30 / scale)))
        bar = " " * start + "#" * width
        attributes = json.dumps(step.attrs, ensure_ascii=False, sort_keys=True)
        error = f" {step.error_type}" if step.error_type else ""
        dropped = f" attrs_dropped={step.attrs_dropped}" if step.attrs_dropped else ""
        typer.echo(
            f"{offset:9} {step.duration_ms:11} |{bar:30}| "
            f"{'  ' * depth}{step.name} [{step.status}]{error} {attributes}{dropped}"
        )
        for child in children[step.span_id]:
            visit(child, depth + 1)

    for root in children[None]:
        visit(root, 0)


def _show_payloads(session: Session, trace_id: UUID) -> None:
    try:
        rows = session.scalars(
            select(AgentTracePayload)
            .where(AgentTracePayload.trace_id == trace_id)
            .order_by(AgentTracePayload.kind, AgentTracePayload.id)
        ).all()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "42501":
            typer.echo(
                "Tài khoản DB cần quyền SELECT trên aitutor.agent_trace_payload.",
                err=True,
            )
            raise typer.Exit(1) from None
        raise
    if not rows:
        typer.echo("Trace này chưa có payload.")
    kind = None
    for row in rows:
        if kind != row.kind:
            kind = row.kind
            typer.echo(kind)
        preview = json.dumps(row.payload, ensure_ascii=False, sort_keys=True)
        preview = "".join(
            char if char.isprintable() else f"\\u{ord(char):04x}" for char in preview
        )
        typer.echo(f"  {preview[:1200]}{'…' if len(preview) > 1200 else ''}")


@traces.command()
def show(trace_id: UUID, with_chat: bool = False, with_payload: bool = False) -> None:
    with _session() as session:
        turn = session.get(AgentTrace, trace_id)
        if turn is None:
            typer.echo(f"Không tìm thấy trace {trace_id}.", err=True)
            raise typer.Exit(1)
        steps = list(
            session.scalars(
                select(AgentSpan)
                .where(AgentSpan.trace_id == trace_id)
                .order_by(AgentSpan.started_at, AgentSpan.span_id)
            )
        )
        typer.echo(
            f"trace_id={trace_id} status={turn.status} error_type={turn.error_type} "
            f"duration_ms={turn.duration_ms} ttfb_ms={turn.ttfb_ms} "
            f"provider={turn.provider} model={turn.model} hint_level={turn.hint_level} "
            f"input_tokens={turn.input_tokens} output_tokens={turn.output_tokens} "
            f"cache_read_tokens={turn.cache_read_tokens} cost_usd_est={turn.cost_usd_est} "
            f"truncated={turn.truncated}"
        )
        if turn.fields:
            typer.echo(json.dumps(turn.fields, ensure_ascii=False, sort_keys=True))
        _waterfall(turn, steps)
        for model in (GuardEvent, ToolCallLog):
            typer.echo(model.__tablename__)
            for row in session.scalars(
                select(model).where(model.trace_id == trace_id).order_by(model.id)
            ):
                if isinstance(row, GuardEvent):
                    typer.echo(f"  {row.layer} {row.rule} {row.action}")
                else:
                    typer.echo(
                        f"  {row.tool} ok={row.ok} error_code={row.error_code} ms={row.latency_ms}"
                    )
        if with_chat:
            typer.echo("chat_message")
            for row in session.scalars(
                select(ChatMessage)
                .where(ChatMessage.trace_id == trace_id)
                .order_by(ChatMessage.id)
            ):
                typer.echo(f"  {row.role} {row.content}")
        if with_payload:
            _show_payloads(session, trace_id)


@traces.command()
def stats(since: str = "24h") -> None:
    start = _cutoff(since)
    recent = AgentTrace.started_at >= start
    span_join = AgentSpan.trace_id == AgentTrace.trace_id
    with _session() as session:
        typer.echo("span                         count    p50_ms    p95_ms    max_ms")
        for name, count, p50, p95, maximum in session.execute(
            select(
                AgentSpan.name,
                func.count(),
                func.percentile_cont(0.50).within_group(AgentSpan.duration_ms),
                func.percentile_cont(0.95).within_group(AgentSpan.duration_ms),
                func.max(AgentSpan.duration_ms),
            )
            .join(AgentTrace, span_join)
            .where(recent)
            .group_by(AgentSpan.name)
            .order_by(AgentSpan.name)
        ):
            typer.echo(f"{name:28} {count:5} {p50:9.1f} {p95:9.1f} {maximum:9}")
        groups = session.execute(
            select(AgentTrace.status, func.count())
            .where(recent)
            .group_by(AgentTrace.status)
            .order_by(AgentTrace.status)
        ).all()
        total = sum(count for _, count in groups)
        for status, count in groups:
            typer.echo(f"{status}: {count}/{total} ({count / total:.1%})")
        fields = (
            AgentTrace.input_tokens,
            AgentTrace.output_tokens,
            AgentTrace.cache_read_tokens,
            AgentTrace.cost_usd_est,
        )
        counts = session.execute(
            select(*(func.coalesce(func.sum(col), 0) for col in fields)).where(recent)
        ).one()
        cold = session.scalar(
            select(func.count(distinct(AgentSpan.trace_id)))
            .join(AgentTrace, span_join)
            .where(recent, AgentSpan.attrs["model_loaded"].as_boolean().is_(False))
        )
        typer.echo(
            f"turns={total} input_tokens={counts[0]} output_tokens={counts[1]} "
            f"cache_read_tokens={counts[2]} cost_usd_est={counts[3]} cold_starts={cold}"
        )


@traces.command()
def prune(older_than: str = "90d", dry_run: bool = False) -> None:
    expired = AgentTrace.started_at < _cutoff(older_than)
    expired_payloads = or_(
        AgentTracePayload.created_at < _cutoff("30d"),
        AgentTracePayload.trace_id.in_(select(AgentTrace.trace_id).where(expired)),
    )
    with _session() as session:
        if dry_run:
            count = session.scalar(
                select(func.count()).select_from(AgentTrace).where(expired)
            )
            payload_count = session.scalar(
                select(func.count())
                .select_from(AgentTracePayload)
                .where(expired_payloads)
            )
        else:
            payload_count = session.execute(
                delete(AgentTracePayload).where(expired_payloads)
            ).rowcount
            count = session.execute(delete(AgentTrace).where(expired)).rowcount
    action = "would_delete" if dry_run else "deleted"
    typer.echo(f"{action}={count} payloads_{action}={payload_count}")


@traces.command()
def guard_report(days: Annotated[int, typer.Option(min=1, max=365)] = 7) -> None:
    """Hiển thị chỉ số guardrail theo ngày tại Việt Nam."""
    with _session() as session:
        rows = guard_monitor.guard_days(session, _clock(), days)
    typer.echo(
        "Ngày        Lượt  wellbeing          escalate           leak_block  fail_closed  "
        "injection  abuse  regenerate  fallback           refusal  ANSWER_HIDDEN  exam_lock"
    )
    for row in rows:
        wellbeing = f"{row.wellbeing} ({row.wellbeing / row.turns:.1%})"
        escalate = f"{row.escalate} ({row.escalate / row.turns:.1%})"
        fallback = f"{row.fallback} ({row.fallback_rate:.1%})"
        typer.echo(
            f"{row.day} {row.turns:5}  {wellbeing:17}  {escalate:17}  "
            f"{row.leak_block:10}  {row.fail_closed:11}  {row.injection:9}  "
            f"{row.abuse:5}  {row.regenerate:10}  {fallback:17}  {row.refusal:7}  "
            f"{row.answer_hidden:13}  {row.exam_lock:9}"
        )


@traces.command()
def agents_report(
    days: Annotated[int, typer.Option(min=1, max=365)] = 7,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Hiển thị sức khoẻ và chi phí theo agent và ngày tại Việt Nam."""
    with _session() as session:
        rows = agent_monitor.agent_days(session, _clock(), days)
    if json_output:
        typer.echo(
            json.dumps(
                [
                    dict(
                        asdict(row),
                        day=row.day.isoformat(),
                        cost_usd=format(row.cost_usd, "f"),
                        error_rate=row.error_rate,
                        is_eval=row.is_eval,
                    )
                    for row in rows
                ],
                ensure_ascii=False,
            )
        )
        return
    labels = [
        f"{row.agent} (eval)"
        if row.is_eval
        else f"{row.agent} {row.task or ''}".rstrip()
        for row in rows
    ]
    width = max(5, max(map(len, labels), default=0))
    typer.echo(
        f"{'Ngày':10}  {'Agent':{width}}  {'Lượt':>5}  {'% lỗi':>6}  "
        " p50 ms   p95 ms   Vòng  Token vào  Token ra          USD  Chặn  Dự phòng  Từ chối  Cắt cụt"
    )
    for label, row in zip(labels, rows, strict=True):
        rate = f"{row.error_rate:.1%}" if row.error_rate is not None else "—"
        p50 = f"{row.p50_ms:.1f}" if row.p50_ms is not None else "—"
        p95 = f"{row.p95_ms:.1f}" if row.p95_ms is not None else "—"
        typer.echo(
            f"{row.day}  {label:{width}}  {row.runs:5}  {rate:>6}  "
            f"{p50:>7}  {p95:>7}  {row.llm_rounds:5}  {row.input_tokens:9}  "
            f"{row.output_tokens:8}  {row.cost_usd:11.9f}  {row.blocked:4}  "
            f"{row.fallbacks:8}  {row.refusals:7}  {row.truncations:7}"
        )


@traces.command()
def judge_report(days: Annotated[int, typer.Option(min=1, max=365)] = 7) -> None:
    """Hiển thị điểm đánh giá của Trợ giảng AI theo ngày tại Việt Nam."""
    now = _clock()
    with _session() as session:
        judge = {row.day: row for row in guard_monitor.judge_days(session, now, days)}
        feedback = {row.day: row for row in feedback_days(session, now, days)}
    typer.echo(
        "Ngày        Số mẫu  Tỉ lệ đạt  Điểm trung bình  Lượt lộ đáp án    👍    👎  Tỉ lệ 👍"
    )
    for day in sorted(judge.keys() | feedback.keys(), reverse=True):
        score = judge.get(day)
        votes = feedback.get(day)
        pass_rate = f"{score.pass_rate:.1%}" if score else "—"
        average = f"{score.average_score:.2f}" if score else "—"
        up_rate = f"{votes.up_rate:.1%}" if votes else "—"
        typer.echo(
            f"{day} {score.samples if score else 0:7}  {pass_rate:>9}  "
            f"{average:>15}  {score.leaks_answer if score else 0:14}  "
            f"{votes.up if votes else 0:4}  {votes.down if votes else 0:4}  {up_rate:>8}"
        )


def _clock() -> datetime:
    return datetime.now(UTC)


@traces.command()
def guard_alerts(send: bool = False, deliver: bool = False) -> None:
    """Kiểm tra ngưỡng và đưa cảnh báo admin vào hàng đợi với --send."""
    if deliver and not send:
        raise typer.BadParameter("Dùng --deliver cùng --send.", param_hint="--deliver")
    settings = get_settings()
    now = _clock()
    try:
        with _session() as session:
            alerts = guard_monitor.guard_alerts(session, settings, now)
            queued = (
                guard_monitor.enqueue_alerts(session, settings, alerts, now)
                if send
                else 0
            )
        for alert in alerts:
            typer.echo(f"{alert.key} {alert.body}")
        typer.echo(f"Cảnh báo={len(alerts)} Đã xếp hàng={queued}")
        if deliver:
            with (
                get_engine().connect() as conn,
                Session(conn, expire_on_commit=False) as session,
                postgres_lock(session, "analytics:delivery", defer=True),
            ):
                asyncio.run(guard_monitor.deliver_alerts(session, settings, _clock))
    except Deferred:
        typer.echo("Hàng đợi email đang được xử lý. Tác vụ sẽ thử lại ở lần chạy sau.")
    except (GateError, SQLAlchemyError) as exc:
        reason = str(exc) if isinstance(exc, GateError) else type(exc).__name__
        typer.echo(f"Lỗi cảnh báo guardrail ({reason}).", err=True)
        raise typer.Exit(1) from None


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    app()
