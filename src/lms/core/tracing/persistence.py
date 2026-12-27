"""Persist trace metadata and spans in the caller's transaction."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from lms.core.config import Settings
from lms.core.db import get_session
from lms.core.models import AgentSpan, AgentTrace
from lms.core.tracing import Trace, sample_trace, trace_context
from lms.core.tracing.otlp import export_trace

logger = logging.getLogger(__name__)


def persist_trace(
    session: Session,
    trace: Trace,
    *,
    tool_calls: int = 0,
    guard_flags: list[str] | None = None,
    escalated: bool = False,
) -> bool:
    fields = trace.fields.copy()
    metadata = {key: fields.pop(key) for key in ("book", "step") if key in fields}
    if metadata:
        fields["fields"] = metadata
    statement = (
        pg_insert(AgentTrace)
        .values(
            **fields,
            trace_id=trace.trace_id,
            agent=trace.agent,
            started_at=trace.started_at,
            ended_at=trace.ended_at,
            ttfb_ms=trace.ttfb_ms,
            status=trace.status,
            error_type=trace.error_type,
            llm_rounds=trace.llm_rounds,
            tool_calls=tool_calls,
            input_tokens=trace.input_tokens,
            output_tokens=trace.output_tokens,
            cache_read_tokens=trace.cache_read_tokens,
            cost_usd_est=trace.cost_usd_est,
            guard_flags=guard_flags or [],
            kc_codes=sorted(trace.kc_codes),
            answer_seeking_blocked=trace.answer_seeking_blocked,
            escalated=escalated,
            truncated=trace.truncated,
        )
        .on_conflict_do_nothing(index_elements=[AgentTrace.trace_id])
        .returning(AgentTrace.trace_id)
    )
    if session.scalar(statement) is None:
        return False
    if trace.spans:
        session.execute(
            insert(AgentSpan),
            [
                {
                    "span_id": step.span_id,
                    "trace_id": trace.trace_id,
                    "parent_span_id": step.parent_span_id,
                    "name": step.name,
                    "started_at": step.started_at,
                    "duration_ms": step.duration_ms,
                    "status": step.status,
                    "error_type": step.error_type,
                    "attrs": step.attrs,
                    "attrs_dropped": step.attrs_dropped,
                }
                for step in trace.spans
            ],
        )
    return True


@contextmanager
def traced_run(
    settings: Settings, agent: str, **fields: object
) -> Iterator[Trace | None]:
    """Record a command in an independent, best-effort telemetry transaction."""
    with trace_context():
        trace = sample_trace(
            agent,
            enabled=settings.trace_enabled,
            sample_rate=settings.trace_sample_rate,
            **fields,
        )
        try:
            yield trace
        except BaseException as exc:
            if trace:
                trace.fail(exc)
            raise
        finally:
            if trace:
                trace.finish()
                export_trace(trace)
                try:
                    with get_session() as session, session.begin():
                        persist_trace(session, trace)
                except Exception as exc:  # noqa: BLE001 - CLI telemetry is best effort.
                    logger.warning(
                        "agent_trace_write_failed type=%s trace_id=%s",
                        type(exc).__name__,
                        trace.trace_id,
                    )
