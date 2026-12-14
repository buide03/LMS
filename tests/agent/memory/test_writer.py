"""Exercise session accounting, writer failure handling, and automatic expiry."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError

from lms.agent.memory import profile, validator, writer
from lms.agent.memory.models import StudentMemory, TutorSession
from lms.agent.memory.validator import MemoryRejected
from lms.core import llm
from lms.core.models import AgentTrace, ChatMessage

NOW = datetime(2026, 12, 14, 3, tzinfo=UTC)


def turn(number, **changes):
    return AgentTrace(
        **(
            {
                "trace_id": uuid4(),
                "userid": 42,
                "courseid": 12,
                "cmid": 390,
                "lesson_id": "L1",
                "started_at": NOW + timedelta(minutes=number),
                "ended_at": NOW + timedelta(minutes=number, seconds=10),
                "hint_level": number,
                "guard_flags": [],
                "escalated": False,
                "answer_seeking_blocked": False,
            }
            | changes
        )
    )


@pytest.fixture
def stubs(monkeypatch):
    db = MagicMock()
    db.__enter__.return_value = db
    traces = [
        turn(0),
        turn(2, guard_flags=["off_topic"], escalated=True, answer_seeking_blocked=True),
    ]
    chat = [
        ChatMessage(
            role="user",
            content="Email em là learner@example.invalid. Em hỏi về phân số.",
        )
    ]
    db.scalars.side_effect = [Mock(all=Mock(return_value=traces)), chat]
    db.get.return_value = None
    monkeypatch.setattr(writer, "get_session", lambda: db)
    monkeypatch.setattr(writer, "indexed_course_codes", lambda *_: {"KC.1"})
    monkeypatch.setattr(writer, "get_pack", lambda *_: Mock(kcs=[]))
    monkeypatch.setattr(writer.TurnAudit, "persist_trace", lambda *_: True)
    return db, traces


def response():
    return writer.SessionOutput.model_validate(
        {
            "summary": "Liên hệ learner@example.invalid. " + " nhớ" * 90,
            "topics": [
                {
                    "kc_code": "KC.1",
                    "asked_about": "Số 0987654321 " + "a" * 150,
                    "understanding": "partial",
                },
                {
                    "kc_code": "KC.2",
                    "asked_about": "Mã không thuộc khóa",
                    "understanding": "understood",
                },
                {"kc_code": "KC.1", "asked_about": "   ", "understanding": "unknown"},
            ],
            "needs_teacher_attention": {"flag": True, "reason_code": "none"},
            "proposed_memories": [
                {
                    "type": "goal",
                    "kc_code": None,
                    "content": "Luyện quy đồng mẫu.",
                    "confidence": "high",
                    "evidence": "Học sinh tự nêu mục tiêu.",
                },
                {
                    "type": "goal",
                    "kc_code": None,
                    "content": "Liên hệ learner@example.invalid",
                    "confidence": "high",
                    "evidence": "Nêu trong phiên.",
                },
            ],
        }
    )


def test_writer_persists_redacted_strict_summary_and_trace_counts(stubs, monkeypatch):
    db, traces = stubs
    parse = Mock(return_value=response())
    save = Mock(side_effect=[(1, False), MemoryRejected("pii")])
    monkeypatch.setattr(writer.llm, "parse", parse)
    monkeypatch.setattr(writer, "save_memory", save)

    assert writer.write_session("session", Path("packs"))
    values = db.execute.call_args.args[0].compile().params
    expected = writer.session_counts(traces)
    assert all(values[k] == v for k, v in expected.items())
    assert values["turns"] == 2 and values["duration_s"] == 130
    assert values["max_hint_level"] == 2
    assert (
        values["off_topic_turns"]
        == values["escalations"]
        == values["answer_seeking_blocked"]
        == 1
    )
    assert values["writer_status"] == "ok"
    assert (
        len(values["summary"].split()) == 80
        and "example.invalid" not in values["summary"]
    )
    assert len(values["topics"]) == 1 and len(values["topics"][0]["asked_about"]) == 120
    assert "0987654321" not in values["topics"][0]["asked_about"]
    assert values["needs_teacher_attention"] == {"flag": False, "reason_code": "none"}
    assert save.call_count == 2
    assert parse.call_args.args == ("memory_writer",)
    assert parse.call_args.kwargs["effort"] == "low"
    assert parse.call_args.kwargs["output_model"] is writer.SessionOutput
    assert "learner@" not in parse.call_args.kwargs["messages"][0].parts[1].text
    schema = writer.SessionOutput.model_json_schema()
    for category in [schema, *schema["$defs"].values()]:
        assert category.get("additionalProperties") is False
        assert set(category["properties"]) == set(category["required"])

    db.scalars.side_effect = None
    db.scalars.return_value.all.return_value = traces
    db.get.return_value = TutorSession(trace_ids=expected["trace_ids"])
    assert not writer.write_session("session", Path("packs"))
    parse.assert_called_once()
    db.scalars.return_value.all.return_value = []
    assert not writer.write_session("missing", Path("packs"))


def test_writer_validates_misconception_for_next_session(stubs, monkeypatch):
    db, traces = stubs
    chat = [
        ChatMessage(
            role="user",
            content="Mình nghĩ ƯCLN của 8 và 12 là 24 vì 24 chia hết cho cả 8 và 12.",
        ),
        ChatMessage(
            role="user",
            content="Mình vẫn hay nhầm với bội chung. Email mình là learner@example.invalid.",
        ),
    ]
    db.scalars.side_effect = [Mock(all=Mock(return_value=traces)), chat]
    db.scalar.return_value = None
    misconception = "Nhầm bội chung với ước chung khi tìm ƯCLN"
    evidence = "Mình vẫn hay nhầm với bội chung"
    parse = Mock(
        return_value=writer.SessionOutput.model_validate(
            {
                "summary": "Học sinh hỏi cách tìm ƯCLN.",
                "topics": [
                    {
                        "kc_code": "KC.1",
                        "asked_about": "Phân biệt ước chung và bội chung",
                        "understanding": "partial",
                    }
                ],
                "needs_teacher_attention": {"flag": False, "reason_code": "none"},
                "proposed_memories": [
                    {
                        "type": "misconception",
                        "kc_code": "KC.1",
                        "content": misconception,
                        "confidence": "high",
                        "evidence": evidence,
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(writer.llm, "parse", parse)
    monkeypatch.setattr(
        validator, "_EMBEDDER", Mock(embed=Mock(return_value=[[1.0, *([0.0] * 1023)]]))
    )

    assert writer.write_session("previous-session", Path("packs"))
    transcript = parse.call_args.kwargs["messages"][0].parts[1].text
    assert evidence in transcript
    assert "learner@example.invalid" not in transcript
    db.add.assert_called_once()
    db.flush.assert_called_once()
    (memory,) = db.add.call_args.args
    assert isinstance(memory, StudentMemory)
    assert (memory.type, memory.status, memory.kc_code) == (
        "misconception",
        "open",
        "KC.1",
    )
    assert (memory.content, memory.evidence) == (misconception, evidence)

    values = db.execute.call_args.args[0].compile().params
    session = TutorSession(summary=values["summary"], topics=values["topics"])
    next_profile = profile.profile_xml([memory], [session], [], ["KC.1"])
    assert next_profile.startswith("<student_profile>")
    assert f'"misconception":["{misconception}"]' in next_profile
    assert '"understanding":"partial"' in next_profile


@pytest.mark.parametrize(
    "failure", [llm.LLMRefusal(None, None), llm.LLMConnectionError("example")]
)
def test_writer_failure_still_commits_counts(stubs, monkeypatch, failure):
    db, _ = stubs
    monkeypatch.setattr(writer.llm, "parse", Mock(side_effect=failure))
    assert writer.write_session("session", Path("packs"))
    values = db.execute.call_args.args[0].compile().params
    assert values["turns"] == 2 and values["off_topic_turns"] == 1
    assert values["summary"] is None and values["topics"] == []
    assert values["writer_status"] == "failed"


def test_writer_does_not_send_empty_transcript(stubs, monkeypatch):
    db, traces = stubs
    db.scalars.side_effect = [Mock(all=Mock(return_value=traces)), []]
    parse = Mock()
    monkeypatch.setattr(writer.llm, "parse", parse)
    assert writer.write_session("session", Path("packs"))
    parse.assert_not_called()
    assert db.execute.call_args.args[0].compile().params["writer_status"] == "failed"


@pytest.mark.asyncio
async def test_periodic_sweep_writes_idle_sessions_without_followup_chat(monkeypatch):
    db = MagicMock()
    db.__enter__.return_value = db
    db.scalars.return_value = ["expired"]
    monkeypatch.setattr(writer, "get_session", lambda: db)
    write = Mock(return_value=True)
    monkeypatch.setattr(writer, "write_session", write)
    sleep = MagicMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(writer.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await writer.sweep_sessions(Path("packs"), lambda: {"active"})
    write.assert_called_once_with("expired", Path("packs"))
    compiled = db.scalars.call_args.args[0].compile()
    assert ["active"] in compiled.params.values() or {
        "active"
    } in compiled.params.values()
    assert "max(aitutor.agent_trace.ended_at) <=" in str(compiled)
    assert writer.SESSION_TURN_LIMIT in compiled.params.values()


@pytest.mark.asyncio
async def test_sweep_handles_database_errors(monkeypatch, caplog):
    monkeypatch.setattr(
        writer,
        "flush_sessions",
        Mock(side_effect=OperationalError(None, None, OSError())),
    )
    sleep = MagicMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(writer.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await writer.sweep_sessions(Path("packs"), set)
    assert "memory_sweep_failed type=OperationalError" in caplog.text
