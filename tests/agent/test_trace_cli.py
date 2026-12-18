from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from sqlalchemy.exc import DBAPIError, OperationalError
from typer.testing import CliRunner

from lms.agent import cli
from lms.core.models import (
    AgentSpan,
    AgentTrace,
    AgentTracePayload,
    ChatMessage,
    GuardEvent,
    ToolCallLog,
)


def test_trace_commands(monkeypatch):
    trace_id = uuid4()
    now = datetime.now(UTC)
    turn = AgentTrace(
        trace_id=trace_id,
        status="ok",
        duration_ms=400,
        ttfb_ms=250,
        llm_rounds=2,
        cost_usd_est=Decimal("0.42"),
        started_at=now,
        provider="anthropic",
        model="fake",
        input_tokens=10,
        output_tokens=5,
        cache_read_tokens=2,
        truncated=False,
    )
    parent = AgentSpan(
        span_id=uuid4(),
        name="stream",
        attrs={"deltas": 2},
        attrs_dropped=0,
        started_at=now,
        duration_ms=400,
        status="ok",
    )
    child = AgentSpan(
        span_id=uuid4(),
        parent_span_id=parent.span_id,
        name="tool.unknown",
        attrs={"ok": False},
        attrs_dropped=1,
        started_at=now + timedelta(milliseconds=50),
        duration_ms=100,
        status="error",
        error_type="ValueError",
    )
    session = MagicMock()
    session.__enter__.return_value = session
    monkeypatch.setattr(cli, "get_session", lambda: session)
    runner = CliRunner()

    def run(*args):
        result = runner.invoke(cli.app, ["trace", *args])
        assert result.exit_code == 0, (result.output, result.exception)
        return result.output

    session.scalars.return_value = [turn]
    assert str(trace_id) in run(
        "list",
        "--since",
        "2h",
        "--status",
        "ok",
        "--slow-ms",
        "350",
        "--cmid",
        "42",
        "--limit",
        "1",
    )
    assert "ORDER BY" in str(session.scalars.call_args.args[0])
    session.get.return_value = turn
    rows = [
        [parent, child],
        [GuardEvent(layer="G4", rule="latex", action="retry")],
        [
            ToolCallLog(
                tool="unknown", ok=False, error_code="INVALID_ARGUMENT", latency_ms=30
            )
        ],
    ]
    session.scalars.side_effect = rows
    output = run("show", str(trace_id))
    assert "  tool.unknown [error] ValueError" in output and "attrs_dropped=1" in output
    assert "G4 latex retry" in output and "INVALID_ARGUMENT" in output
    assert "chat_message" not in output
    session.scalars.side_effect = [
        *rows,
        [ChatMessage(role="user", content="redacted")],
    ]
    assert "user redacted" in run("show", str(trace_id), "--with-chat")
    payloads = MagicMock()
    payloads.all.return_value = [
        AgentTracePayload(kind="answer", payload={"text": "Câu trả lời cuối."}),
        AgentTracePayload(
            kind="draft",
            payload={
                "round": 1,
                "rules": ["lesson_link"],
                "text": "lesson:40#unmapped",
            },
        ),
        AgentTracePayload(kind="draft", payload={"withheld": True}),
    ]
    session.scalars.side_effect = [*rows, payloads]
    output = run("show", str(trace_id), "--with-payload")
    assert output.count("\ndraft\n") == 1
    assert '"rules": ["lesson_link"], "text": "lesson:40#unmapped"' in output
    assert '  {"withheld": true}' in output

    summary = MagicMock()
    summary.one.return_value = (10, 5, 2, Decimal("0.42"))
    groups = MagicMock()
    groups.all.return_value = [("ok", 1)]
    session.execute.side_effect = [[("stream", 1, 400.0, 400.0, 400)], groups, summary]
    session.scalar.return_value = 1
    output = run("stats")
    assert (
        "p95_ms" in output
        and "ok: 1/1 (100.0%)" in output
        and "cold_starts=1" in output
    )
    assert "would_delete=1" in run("prune", "--older-than", "90d", "--dry-run")
    session.execute.side_effect = None
    session.execute.return_value.rowcount = 2
    assert "deleted=2" in run("prune")
    session.execute.return_value.rowcount = 0
    assert "deleted=0" in run("prune")


def test_trace_cli_validation_and_db_failure(monkeypatch):
    runner = CliRunner()
    for args in (["stats", "--since", "wrong"], ["list", "--status", "bad"]):
        assert runner.invoke(cli.app, ["trace", *args]).exit_code == 2
    session = MagicMock()
    session.__enter__.return_value = session
    session.get.return_value = None
    monkeypatch.setattr(cli, "get_session", lambda: session)
    missing = runner.invoke(cli.app, ["trace", "show", str(uuid4())])
    assert missing.exit_code == 1 and "Không tìm thấy" in missing.output

    def unavailable():
        raise OperationalError(None, None, RuntimeError("secret connection string"))

    monkeypatch.setattr(cli, "get_session", unavailable)
    result = runner.invoke(cli.app, ["trace", "list"])
    assert result.exit_code == 1 and "OperationalError" in result.output
    assert "secret connection string" not in result.output


def test_show_payload_reports_missing_database_privilege(monkeypatch):
    session = MagicMock()
    session.__enter__.return_value = session
    session.get.return_value = AgentTrace(
        started_at=datetime.now(UTC), duration_ms=1, status="ok"
    )
    session.scalars.side_effect = [
        [],
        [],
        [],
        DBAPIError(None, None, SimpleNamespace(sqlstate="42501")),
    ]
    monkeypatch.setattr(cli, "get_session", lambda: session)
    result = CliRunner().invoke(
        cli.app, ["trace", "show", str(uuid4()), "--with-payload"]
    )
    assert result.exit_code == 1
    assert "quyền SELECT trên aitutor.agent_trace_payload" in result.output
