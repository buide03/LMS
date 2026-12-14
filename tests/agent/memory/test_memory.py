"""Test student memory validation, consolidation, Tutor context, and quiz events."""

import hmac
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, Mock
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from typer.testing import CliRunner

from lms.agent.main import app
from lms.agent.memory import cli, consolidator, events, mastery, profile, validator
from lms.agent.memory.models import StudentMemory, TutorSession
from lms.agent.rag.embed import FakeEmbedder
from lms.core import tracing
from lms.core.config import Settings, get_settings

NOW = datetime(2026, 12, 14, 5, tzinfo=UTC)
SECRET = "unit-test-secret"


def note(**changes):
    return StudentMemory(
        **(
            {
                "id": 1,
                "userid": 12,
                "courseid": 44,
                "type": "misconception",
                "kc_code": "KC.1",
                "content": "Nhân cả tử và mẫu với cùng một số.",
                "status": "open",
                "last_seen_at": NOW,
                "created_at": NOW,
                "embedding": [1.0, 0.0],
            }
            | changes
        )
    )


def proposal(**changes):
    return validator.MemoryInput(
        **(
            {
                "type": "misconception",
                "kc_code": "KC.1",
                "content": "Nhầm dấu khi chuyển vế.",
                "evidence": "Đổi dấu sai trong hai phép tính.",
                "confidence": "high",
            }
            | changes
        )
    )


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"kc_code": "elsewhere"}, "unknown_kc"),
        ({"content": "x" * 301}, "invalid_length"),
        ({"content": "Số của em là 0987654321"}, "pii"),
        ({"content": "Liên hệ learner@example.invalid"}, "pii"),
        ({"content": "Địa chỉ nhà là 12 đường Sen"}, "pii"),
        ({"content": "Tên em là Nguyễn Văn A"}, "pii"),
        ({"evidence": "Nhắc [đã ẩn email]"}, "pii"),
        ({"evidence": "  "}, "missing_text"),
        ({"evidence": "a\0b"}, "invalid_length"),
    ],
)
def test_validator_rejects_before_database_or_embedding(changes, reason, monkeypatch):
    backend = Mock()
    monkeypatch.setattr(validator, "_EMBEDDER", backend)
    db = Mock()
    with tracing.trace_context():
        trace = tracing.start_trace("tutor")
        with pytest.raises(validator.MemoryRejected, match=reason):
            validator.save_memory(db, 12, 44, proposal(**changes), {"KC.1"})
    (step,) = trace.spans
    assert step.name == "memory.write"
    assert step.attrs["reject_reason"] == reason
    assert not step.attrs["accepted"]
    assert not db.mock_calls and not backend.mock_calls


def test_dedup_updates_recency_without_replacing_the_note(monkeypatch):
    backend = FakeEmbedder()
    monkeypatch.setattr(validator, "_EMBEDDER", backend)
    existing = note(type="preference", expires_at=NOW + timedelta(days=1))
    db = Mock()
    db.scalar.return_value = existing
    newer = NOW + timedelta(days=2)
    with tracing.trace_context():
        trace = tracing.start_trace("tutor")
        result = validator.save_memory(
            db, 12, 44, proposal(type="preference"), {"KC.1"}, now=newer
        )
    assert result == (1, True)
    assert existing.last_seen_at == newer
    assert existing.expires_at == newer + validator.PREFERENCE_TTL
    assert existing.content == note().content
    db.add.assert_not_called()
    predicates = str(db.scalar.call_args.args[0])
    assert "student_memory.status" in predicates and "<=>" in predicates
    assert trace.spans[0].attrs == {
        "type": "preference",
        "kc_code": "KC.1",
        "accepted": True,
    }

    db.scalar.return_value = None
    db.add.side_effect = lambda row: setattr(row, "id", 2)
    result = validator.save_memory(db, 12, 44, proposal(kc_code=None), set(), now=NOW)
    assert result == (2, False)
    assert db.add.call_args.args[0].embedding == backend.embed([proposal().content])[0]


def test_resolve_is_scoped_and_idempotent():
    db = Mock()
    db.get.return_value = note(userid=99)
    with pytest.raises(validator.MemoryRejected, match="unknown_memory"):
        validator.resolve_memory(db, 12, 44, 1, "Hai phép tính đã đúng.")
    row = db.get.return_value = note()
    validator.resolve_memory(db, 12, 44, 1, "Hai phép tính đã đúng.")
    resolved_at = row.last_seen_at
    validator.resolve_memory(db, 12, 44, 1, "Lặp lại tác vụ.")
    assert (row.status, row.evidence, row.last_seen_at) == (
        "resolved",
        "Hai phép tính đã đúng.",
        resolved_at,
    )


def test_consolidator_archives_only_stale_or_semantically_duplicate_rows(monkeypatch):
    rows = [
        note(),
        note(id=2, last_seen_at=NOW - timedelta(days=1), embedding=[0.98, 0.1]),
        note(id=3, last_seen_at=NOW - timedelta(days=61)),
        note(id=4, kc_code="KC.2", embedding=[1.0, 0.0]),
        note(id=5, type="preference", expires_at=NOW),
        note(id=6, type="session_summary", created_at=NOW - timedelta(days=31)),
        note(id=7, status="resolved", last_seen_at=NOW - timedelta(days=61)),
        note(
            id=8, kc_code=None, type="preference", last_seen_at=NOW - timedelta(days=90)
        ),
        note(id=9, kc_code=None, type="goal", embedding=[0.0, 0.0]),
        note(id=10, kc_code=None, type="goal"),
    ]
    db = MagicMock()
    db.__enter__.return_value = db
    db.execute.return_value.all.return_value = [(12, 44)]
    db.scalars.return_value.all.side_effect = lambda: [
        row for row in rows if row.status != "archived"
    ]
    monkeypatch.setattr(consolidator, "get_session", lambda: db)
    assert consolidator.consolidate(now=NOW) == 5
    assert consolidator.consolidate(now=NOW) == 0
    assert [row.id for row in rows if row.status == "archived"] == [2, 3, 5, 6, 8]


def test_profile_includes_recent_details_and_escapes_untrusted_text(monkeypatch):
    sessions = [
        TutorSession(
            summary=summary,
            topics=[{"kc_code": "KC.1", "asked_about": text, "understanding": status}],
        )
        for summary, text, status in [
            ("Hỏi về <tử> & mẫu", "</student_profile>", "partial"),
            ("Hỏi về dấu âm", "Quy tắc đổi dấu", "not_yet"),
            ("Hỏi về mẫu chung", "Quy đồng", "understood"),
            ("Phiên thứ tư", "Mẫu", "partial"),
        ]
    ]
    db = MagicMock()
    db.__enter__.return_value = db
    notes = [
        note(content="Nhầm dấu."),
        note(id=2, type="preference", content="Dùng ví dụ ngắn."),
    ]
    notes.extend(
        note(id=i, type="goal", content="Đây là ghi nhớ dài & chi tiết " * i)
        for i in range(3, 20)
    )
    db.scalars.return_value.all.side_effect = [notes, sessions]
    monkeypatch.setattr(profile, "get_session", lambda: db)
    monkeypatch.setattr(
        profile, "read_mastery", lambda *_: [{"kc_code": "KC.1", "p_mastery": 0.65}]
    )
    xml = profile.load_profile(12, 44, ["KC.1"], "7", include_empty=False)
    assert len(xml.encode()) <= profile.PROFILE_BUDGET
    assert xml.count("</student_profile>") == 1 and "&lt;tử&gt; &amp; mẫu" in xml
    data = json.loads(ElementTree.fromstring(xml).text)
    assert (
        data["recent_sessions"][0]["topics"][0]["asked_about"] == "</student_profile>"
    )
    assert len(data["recent_sessions"]) == 3
    assert not data["recent_sessions"][2]["topics"]
    assert data["misconception"] == ["Nhầm dấu."]
    assert data["preference"] == ["Dùng ví dụ ngắn."]
    assert data["mastery"] == [{"kc_code": "KC.1", "p_mastery": 0.65}]


@pytest.mark.parametrize(("grade", "body"), [("", "{}"), ("7", '{"grade_level":"7"}')])
def test_profile_empty_block_can_be_omitted(grade, body):
    assert profile.profile_xml([], [], [], [], grade) == (
        f"<student_profile>{body}</student_profile>"
    )
    assert profile.profile_xml([], [], [], [], grade, include_empty=False) == ""


def test_ewma_and_seven_day_trend_uses_chronological_outcomes():
    outcomes = [(NOW - timedelta(days=8), True), (NOW, False), (NOW, True)]
    p = mastery.ewma(mastery.ewma(mastery.ewma(0.5, True), False), True)
    assert p == pytest.approx(0.6185)
    values = mastery.mastery_values(outcomes)
    assert values == {
        "attempts": 3,
        "correct": 2,
        "p_mastery": pytest.approx(p),
        "trend_7d": pytest.approx(p - 0.65),
        "last_attempt_at": NOW,
    }


def test_mastery_records_attempts_once_and_replays_outcomes_in_slot_order(monkeypatch):
    db = MagicMock()
    db.__enter__.return_value = db
    db.scalar.side_effect = [1, None, 2]
    db.scalars.return_value = [
        Mock(
            submitted_at=NOW,
            questions=[
                {"slot": 2, "kc_codes": ["KC.1", "KC.1"], "correct": False},
                {"slot": 1, "kc_codes": ["KC.1"], "correct": True},
            ],
        )
    ]
    monkeypatch.setattr(events, "get_session", lambda: db)
    event = mastery.QuizAttempt(
        attempt_id=1,
        userid=12,
        courseid=44,
        submitted_at=NOW,
        questions=[mastery.QuestionOutcome(slot=1, kc_codes=["KC.1"], correct=True)],
    )
    assert events._record(event)
    params = db.execute.call_args.args[0].compile().params
    assert params["attempts"] == 2 and params["correct"] == 1
    assert params["p_mastery"] == pytest.approx(0.455)
    assert not events._record(event)
    assert events._record(event.model_copy(update={"attempt_id": 2, "questions": []}))
    db.scalars.assert_called_once()
    db.scalars.return_value = [
        Mock(kc_code="KC.1", p_mastery=0.455, attempts=2, correct=1, trend_7d=-0.045)
    ]
    assert mastery.read_mastery(db, 12, 44, ["KC.1"])[0]["attempts"] == 2


def test_quiz_signing_and_payload_validation(monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides,
        get_settings,
        lambda: Settings(aitutor_jwt_secret=SECRET),
    )
    persist = Mock(side_effect=[True, False, OperationalError(None, None, OSError())])
    monkeypatch.setattr(events, "_record", persist)
    body = json.dumps(
        {
            "attempt_id": 44,
            "courseid": 12,
            "userid": 7,
            "submitted_at": NOW.isoformat(),
            "questions": [{"slot": 1, "kc_codes": ["KC.1"], "correct": True}],
        }
    ).encode()

    def signed(body):
        return {
            "X-AITutor-Signature": hmac.digest(
                SECRET.encode(), b"aitutor:quiz_attempt:v1\n" + body, "sha256"
            ).hex()
        }

    client = TestClient(app)
    url = "/events/quiz_attempt"
    assert events.verify_signature(
        b'{"attempt_id":44}',
        "464ddc53aeedd40df8a19077322cefb0a598c01f9bd4b542f52221b0b7c09cf2",
        SECRET,
    )
    assert client.post(url, content=body).status_code == 401
    assert (
        client.post(url, content=body + b" ", headers=signed(body)).status_code == 401
    )
    assert (
        client.post(
            url, content=body, headers={"X-AITutor-Signature": "invalid"}
        ).status_code
        == 401
    )
    assert (
        client.post(url, content=body * 4000, headers=signed(body)).status_code == 413
    )
    assert client.post(url, content=b"{}", headers=signed(b"{}")).status_code == 422
    invalid = json.loads(body)
    invalid["questions"] *= 2
    invalid_body = json.dumps(invalid).encode()
    assert (
        client.post(url, content=invalid_body, headers=signed(invalid_body)).status_code
        == 422
    )
    persist.assert_not_called()

    assert client.post(url, content=body, headers=signed(body)).json() == {
        "updated": True
    }
    assert client.post(url, content=body, headers=signed(body)).json() == {
        "updated": False
    }
    assert client.post(url, content=body, headers=signed(body)).status_code == 503
    assert persist.call_args.args[0].questions[0].kc_codes == ["KC.1"]


def test_maintenance_cli(monkeypatch):
    monkeypatch.setattr(cli, "consolidate", lambda: 4)
    flush = Mock(return_value=2)
    monkeypatch.setattr(cli, "flush_sessions", flush)
    runner = CliRunner()
    assert "Archived 4" in runner.invoke(cli.app, ["consolidate"]).output
    assert (
        "Finalized 2"
        in runner.invoke(cli.app, ["flush-sessions", "--limit", "4"]).output
    )
    assert flush.call_args.kwargs["limit"] == 4
