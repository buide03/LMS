"""Collect redacted Tutor events for best-effort persistence after SSE."""

import json
import logging
from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy.exc import SQLAlchemyError

from lms.agent.guards.input_guard import redact_pii
from lms.agent.tutor.auth import Claims
from lms.core.db import get_session
from lms.core.models import ChatMessage, GuardEvent, ToolCallLog

logger = logging.getLogger(__name__)


def _redact_json(value):
    if isinstance(value, dict):
        return {redact_pii(key): _redact_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_json(item) for item in value]
    if isinstance(value, str):
        return redact_pii(value)
    if type(value) is int:
        redacted = redact_pii(str(value))
        return value if redacted == str(value) else redacted
    return value


class TurnAudit:
    def __init__(self, claims: Claims, client_session_id: str) -> None:
        self.scope = {
            "userid": claims.userid,
            "courseid": claims.courseid,
            "cmid": claims.cmid,
        }
        self.session_id = sha256(
            json.dumps([*self.scope.values(), client_session_id]).encode()
        ).hexdigest()
        self.rows: list[ChatMessage | GuardEvent | ToolCallLog] = []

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
                role=role,
                content=redact_pii(content),
                guard_flags=flags,
                created_at=datetime.now(UTC),
            )
        )

    def guard(self, layer: str, rule: str, action: str, **details: object) -> None:
        self.rows.append(
            GuardEvent(
                session_id=self.session_id,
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
        self.rows.append(
            ToolCallLog(
                session_id=self.session_id,
                tool=name,
                input_json=_redact_json(arguments),
                ok=error_code is None,
                error_code=error_code,
                latency_ms=latency_ms,
                created_at=datetime.now(UTC),
            )
        )

    def persist(self) -> None:
        if self.rows:
            try:
                with get_session() as session, session.begin():
                    session.add_all(self.rows)
            except (SQLAlchemyError, OSError, ValueError) as exc:
                logger.warning("tutor_audit_write_failed type=%s", type(exc).__name__)
