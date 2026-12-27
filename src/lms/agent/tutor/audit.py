"""Collect redacted Tutor events for best-effort persistence after SSE."""

import json
import logging
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from lms.agent.guards.input_guard import redact_pii
from lms.agent.guards.output_guard import lesson_citations
from lms.agent.memory.validator import redact_memory_pii
from lms.agent.tutor.auth import Claims
from lms.agent.tutor.trace_payload import (
    MAX_ROWS_PER_KIND,
    PayloadKind,
    bounded_payload,
)
from lms.core.db import get_session
from lms.core.models import (
    AgentSpan,
    AgentTrace,
    AgentTracePayload,
    ChatMessage,
    GuardEvent,
    ToolCallLog,
)
from lms.core.tracing import Trace, current_span
from lms.core.tracing.otlp import ExportPayload, export_trace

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
        self,
        claims: Claims | None,
        client_session_id: str,
        trace: Trace | None = None,
        *,
        capture_content: bool = False,
    ) -> None:
        self.trace = trace
        self.capture_content = bool(capture_content and trace and trace.collect_spans)
        self.protect_content = True
        self.teacher_alert_sent = False
        self._payloads: list[dict] = []
        self._payload_counts: Counter[str] = Counter()
        self._payload_spans: dict[int, UUID] = {}
        self._citations: set[str] = set()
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

    def record_teacher_notification(self, result: dict[str, int | str | bool]) -> None:
        if result.get("notified") is True:
            self.teacher_alert_sent = True

    @property
    def fallback_flags(self) -> list[str]:
        return [
            row.rule
            for row in self.rows
            if isinstance(row, GuardEvent) and row.action == "fallback"
        ]

    def chat(self, role: str, content: str, flags: list[str]) -> None:
        if self.capture_content and role == "assistant":
            self._citations = lesson_citations(content)
            self.payload(
                "answer",
                {"withheld": True} if self.protect_content else {"text": content},
            )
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
        self.payload(
            "guard", {"layer": layer, "rule": rule, "action": action, **details}
        )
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

    def draft(self, round_no: int, rules: list[str], text: str) -> None:
        self.payload(
            "draft",
            {"withheld": True}
            if self.protect_content
            else {"round": round_no, "rules": rules, "text": text},
        )

    def payload(self, kind: PayloadKind, data: dict) -> None:
        if not self.capture_content:
            return
        if self._payload_counts[kind] >= MAX_ROWS_PER_KIND:
            self.trace.truncated = True
            return
        try:
            payload = bounded_payload(kind, data)
            if payload.get("truncated"):
                self.trace.truncated = True
            if (
                kind in ("tool_io", "retrieval")
                and (step := current_span())
                and step.trace is self.trace
                and step.name.startswith("tool.")
            ):
                self._payload_spans[len(self._payloads)] = step.span_id
            self._payloads.append(
                {"trace_id": self.trace_id, "kind": kind, "payload": payload}
            )
            self._payload_counts[kind] += 1
        except (TypeError, ValueError, RecursionError) as exc:
            logger.warning(
                "tutor_payload_capture_failed type=%s trace_id=%s",
                type(exc).__name__,
                self.trace_id,
            )

    def _export_payloads(self) -> Iterator[ExportPayload]:
        for row in self.rows:
            if isinstance(row, ChatMessage) and row.role == "user":
                yield "input", None, bounded_payload("prompt", {"text": row.content})
                break
        for index, row in enumerate(self._payloads):
            yield row["kind"], self._payload_spans.get(index), row["payload"]

    def export_trace(self) -> None:
        if self.trace is not None:
            content = (
                self._export_payloads
                if self.capture_content and not self.protect_content
                else None
            )
            export_trace(self.trace, content)

    def _persist_payloads(self, session: Session) -> None:
        for row in self._payloads:
            payload = row["payload"]
            if row["kind"] == "retrieval" and "cited" in payload:
                payload["cited"] = (
                    f"{payload['cmid']}#{payload['anchor']}" in self._citations
                )
        if self._payloads:
            try:
                with session.begin_nested():
                    session.execute(insert(AgentTracePayload), self._payloads)
            except Exception as exc:  # noqa: BLE001 - Keep the trace and audit if optional content fails.
                logger.warning(
                    "tutor_payload_write_failed type=%s trace_id=%s",
                    type(exc).__name__,
                    self.trace_id,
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

    def persist(self) -> bool:
        """Persist the audit and report whether the trace was committed."""
        if self.trace:
            self.trace.finish()
            self.export_trace()
            logger.info(
                "tutor_turn_finished trace_id=%s status=%s duration_ms=%s",
                self.trace_id,
                self.trace.status,
                self.trace.fields["duration_ms"],
            )
        write_trace = self.trace is not None and (
            self.trace.collect_spans or bool(self.trace.fields.get("memory_session"))
        )
        if self.rows or self.trace:
            try:
                with get_session() as session, session.begin():
                    if write_trace and not self.persist_trace(session):
                        return False
                    session.add_all(self.rows)
            except Exception as exc:  # noqa: BLE001 - Audit failure must not break chat.
                logger.warning(
                    "tutor_audit_write_failed type=%s trace_id=%s",
                    type(exc).__name__,
                    self.trace_id,
                )
                return False
        return write_trace

    def persist_trace(self, session: Session) -> bool:
        trace = self.trace
        assert trace is not None
        if self.capture_content:
            for step in trace.spans:
                if step.name in (
                    "input_guard",
                    "output_guard",
                    "leak_judge",
                    "citation_check",
                ):
                    self.payload(
                        "guard",
                        {"stage": step.name, "status": step.status, **step.attrs},
                    )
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
        self._persist_payloads(session)
        return True
