"""Collect redacted Tutor events for best-effort persistence after SSE."""

import json
import logging
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from lms.agent.guards.input_guard import redact_pii
from lms.agent.memory.validator import redact_memory_pii
from lms.agent.tutor.auth import Claims
from lms.core.db import get_session
from lms.core.models import AgentSpan, AgentTrace, ChatMessage, GuardEvent, ToolCallLog
from lms.core.tracing import Trace

logger = logging.getLogger(__name__)


def _redact_json(value):
    if isinstance(value, dict):
        return {redact_pii(key): _redact_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_json(item) for item in value]
    if isinstance(value, str):
        return redact_memory_pii(value)
    if type(value) is int:
        redacted = redact_pii(str(value))
        return value if redacted == str(value) else redacted
    return value


class TurnAudit:
    def __init__(
        self, claims: Claims | None, client_session_id: str, trace: Trace | None = None
    ) -> None:
        self.trace = trace
        self.scope = (
            {}
            if claims is None
            else {
                "userid": claims.userid,
                "courseid": claims.courseid,
                "cmid": claims.cmid,
            }
        )
        self.rows: list[ChatMessage | GuardEvent | ToolCallLog] = []
        self.bind_session(client_session_id)

    def bind_session(self, key: str, *, memory: bool = False) -> None:
        self.session_id = (
            sha256(json.dumps([*self.scope.values(), key]).encode()).hexdigest()
            if self.scope
            else None
        )
        if self.trace is not None:
            self.trace.fields.update(self.scope, session_id=self.session_id)
            if memory:
                self.trace.fields["memory_session"] = True

    @property
    def trace_id(self) -> UUID | None:
        return self.trace.trace_id if self.trace else None

    @property
    def fallback_flags(self) -> list[str]:
        return [
            row.rule
            for row in self.rows
            if isinstance(row, GuardEvent) and row.action == "fallback"
        ]

    def chat(self, role: str, content: str, flags: list[str]) -> None:
        self.rows.append(
            ChatMessage(
                session_id=self.session_id,
                trace_id=self.trace_id,
                role=role,
                content=redact_memory_pii(content),
                guard_flags=flags,
                created_at=datetime.now(UTC),
            )
        )

    def guard(self, layer: str, rule: str, action: str, **details: object) -> None:
        self.rows.append(
            GuardEvent(
                session_id=self.session_id,
                trace_id=self.trace_id,
                layer=layer,
                rule=rule,
                action=action,
                details={**self.scope, **_redact_json(details)},
                created_at=datetime.now(UTC),
            )
        )

    def tool(
        self, name: str, arguments: dict, error_code: str | None, latency_ms: int
    ) -> None:
        if self.trace and error_code == "ANSWER_HIDDEN_ATTEMPT_IN_PROGRESS":
            self.trace.answer_seeking_blocked = True
        self.rows.append(
            ToolCallLog(
                session_id=self.session_id,
                trace_id=self.trace_id,
                tool=name,
                input_json=_redact_json(arguments),
                ok=error_code is None,
                error_code=error_code,
                latency_ms=latency_ms,
                created_at=datetime.now(UTC),
            )
        )

    def persist(self) -> None:
        if self.trace:
            self.trace.finish()
            logger.info(
                "tutor_turn_finished trace_id=%s status=%s duration_ms=%s",
                self.trace_id,
                self.trace.status,
                self.trace.fields["duration_ms"],
            )
        if self.rows or self.trace:
            try:
                with get_session() as session, session.begin():
                    if (
                        self.trace
                        and (
                            self.trace.collect_spans
                            or self.trace.fields.get("memory_session")
                        )
                        and not self.persist_trace(session)
                    ):
                        return
                    session.add_all(self.rows)
            except Exception as exc:  # noqa: BLE001 - Persistence is best effort after delivery.
                logger.warning(
                    "tutor_audit_write_failed type=%s trace_id=%s",
                    type(exc).__name__,
                    self.trace_id,
                )

    def persist_trace(self, session: Session) -> bool:
        trace = self.trace
        assert trace is not None
        tools = [row for row in self.rows if isinstance(row, ToolCallLog)]
        statement = (
            pg_insert(AgentTrace)
            .values(
                **trace.fields,
                trace_id=trace.trace_id,
                agent=trace.agent,
                started_at=trace.started_at,
                ended_at=trace.ended_at,
                ttfb_ms=trace.ttfb_ms,
                status=trace.status,
                error_type=trace.error_type,
                llm_rounds=trace.llm_rounds,
                tool_calls=len(tools),
                input_tokens=trace.input_tokens,
                output_tokens=trace.output_tokens,
                cache_read_tokens=trace.cache_read_tokens,
                cost_usd_est=trace.cost_usd_est,
                guard_flags=sorted(
                    {row.rule for row in self.rows if isinstance(row, GuardEvent)}
                ),
                kc_codes=sorted(trace.kc_codes),
                answer_seeking_blocked=trace.answer_seeking_blocked,
                escalated=any(row.tool == "escalate_to_teacher" for row in tools),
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
