import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import JSON, MetaData, create_engine, inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateSchema

from lms.agent.tutor import escalation
from lms.agent.tutor.auth import Claims
from lms.agent.tutor.moodle_client import MoodleClient, MoodleError, TeacherNotification
from lms.core.config import get_settings
from lms.core.db import SCHEMA
from lms.core.models import EscalationOutbox


@pytest.fixture
def database(monkeypatch):
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {SCHEMA: None}},
    )
    metadata = MetaData()
    table = EscalationOutbox.__table__.to_metadata(metadata)
    table.c.payload.type = JSON()
    metadata.create_all(engine)
    monkeypatch.setattr(escalation, "get_session", lambda: Session(engine))
    yield engine
    engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [MoodleError("TIMEOUT"), TeacherNotification(escalation_id=9, notified=False)],
)
async def test_outbox_delivery_retries_durable_payload_with_backoff(database, failure):
    moodle = AsyncMock(spec=MoodleClient)
    moodle.notify_teachers.side_effect = [
        failure,
        MoodleError("INTERNAL"),
        TeacherNotification(escalation_id=9, notified=True),
    ]
    claims = Claims(sub="42", courseid=12, cmid=40, role="student", exp=100, jti="demo")
    result = await escalation.escalate(
        moodle,
        claims,
        reason="wellbeing_concern",
        urgency="normal",
        summary="Học sinh cần hỗ trợ.",
        excerpt="Email em@example.org.",
        source="guard",
    )
    assert result is not None and result["notified"] is False
    await escalation.retry_pending(moodle)
    assert moodle.notify_teachers.await_count == 1

    event_id = UUID(hex=moodle.notify_teachers.call_args.kwargs["requestid"])
    for attempt, delay in ((2, 20), (3, 40)):
        with Session(database) as session, session.begin():
            row = session.get(EscalationOutbox, event_id)
            assert row.attempts == attempt - 1
            assert row.payload["urgency"] == "high"
            assert row.payload["source"] == "guard"
            assert "em@example.org" not in row.payload["excerpt"]
            assert row.next_attempt_at.replace(tzinfo=UTC) > datetime.now(UTC)
            row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        await escalation.retry_pending(moodle)
        with Session(database) as session:
            row = session.get(EscalationOutbox, event_id)
            if attempt == 2:
                assert row.attempts == attempt
                assert row.next_attempt_at.replace(tzinfo=UTC) > datetime.now(
                    UTC
                ) + timedelta(seconds=delay - 2)
            else:
                assert row is None

    calls = moodle.notify_teachers.await_args_list
    assert len(calls) == 3 and calls[0] == calls[1] == calls[2]


@pytest.mark.asyncio
async def test_deferred_update_stays_in_outbox_until_moodle_sends_it(database, caplog):
    moodle = AsyncMock(spec=MoodleClient)
    due = int(datetime.now(UTC).timestamp()) + 600
    moodle.notify_teachers.side_effect = [
        TeacherNotification(escalation_id=9, notified=False, retryat=due),
        TeacherNotification(escalation_id=9, notified=False, retryat=due + 60),
        TeacherNotification(escalation_id=9, notified=True),
    ]
    claims = Claims(sub="42", courseid=12, cmid=40, role="student", exp=100, jti="demo")
    assert await escalation.escalate(
        moodle,
        claims,
        reason="wellbeing_concern",
        urgency="high",
        summary="Học sinh cần hỗ trợ.",
        excerpt="Mấy bạn trong lớp đánh mình mỗi ngày.",
        source="guard",
    ) == {"escalation_id": 9, "notified": False}

    event_id = UUID(hex=moodle.notify_teachers.call_args.kwargs["requestid"])
    for attempt, retryat in enumerate((due, due + 60), start=1):
        await escalation.retry_pending(moodle)
        assert moodle.notify_teachers.await_count == attempt
        with Session(database) as session, session.begin():
            row = session.get(EscalationOutbox, event_id)
            assert row.next_attempt_at.replace(tzinfo=UTC).timestamp() == retryat
            row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        await escalation.retry_pending(moodle)

    with Session(database) as session:
        assert session.get(EscalationOutbox, event_id) is None
    calls = moodle.notify_teachers.await_args_list
    assert len(calls) == 3 and calls[0] == calls[1] == calls[2]
    assert "escalation_delivery_incomplete" not in caplog.text


@pytest.mark.asyncio
async def test_moodle_notification_serializes_scope_and_accepts_moodle_param_bool():
    def send(request):
        data = dict(httpx.QueryParams(request.content.decode()))
        assert data == {
            "wstoken": "fixture",
            "moodlewsrestformat": "json",
            "wsfunction": "local_aitutor_notify_teachers",
            "courseid": "12",
            "userid": "42",
            "cmid": "40",
            "reason": "wellbeing_concern",
            "urgency": "high",
            "summary": "Tóm tắt.",
            "excerpt": "Trích đoạn.",
            "requestid": "a" * 32,
            "occurredat": "1234",
            "source": "guard",
        }
        return httpx.Response(
            200, json={"escalation_id": 9, "notified": 0, "retryat": 1834}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as http:
        moodle = MoodleClient(http, "https://moodle.example", "fixture")
        result = await moodle.notify_teachers(
            courseid=12,
            userid=42,
            cmid=40,
            reason="wellbeing_concern",
            urgency="high",
            summary="Tóm tắt.",
            excerpt="Trích đoạn.",
            requestid="a" * 32,
            occurredat=1234,
            source="guard",
        )
    assert result == TeacherNotification(escalation_id=9, notified=False, retryat=1834)


@pytest.mark.asyncio
async def test_sweep_keeps_running_after_database_failure(monkeypatch, caplog):
    moodle = AsyncMock(spec=MoodleClient)
    retry = AsyncMock(side_effect=[OperationalError("", {}, None), None])
    delays = []

    async def sleep(seconds):
        delays.append(seconds)
        if len(delays) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(escalation, "retry_pending", retry)
    monkeypatch.setattr(escalation.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await escalation.sweep_escalations(moodle)
    assert retry.await_count == 2 and delays == [5, 5]
    assert "escalation_outbox_retry_failed type=OperationalError" in caplog.text


@pytest.mark.db
def test_postgres_outbox_migration_up_down():
    engine = create_engine(
        get_settings().sqlalchemy_url, connect_args={"connect_timeout": 2}
    )
    try:
        try:
            conn = engine.connect()
        except OperationalError:
            pytest.skip("PostgreSQL không khả dụng.")
        scratch = f"test_escalation_{uuid4().hex}"
        revision = ScriptDirectory.from_config(Config("alembic.ini")).get_revision(
            "20261215_07"
        )
        assert revision.down_revision == "20261214_06"
        with conn, conn.begin() as transaction:
            conn.execute(CreateSchema(scratch))
            conn.execution_options(schema_translate_map={SCHEMA: scratch})
            with Operations.context(MigrationContext.configure(conn)):
                revision.module.upgrade()
                assert inspect(conn).has_table("escalation_outbox", schema=scratch)
                assert inspect(conn).get_indexes("escalation_outbox", schema=scratch)[
                    0
                ]["name"] == ("ix_escalation_outbox_next_attempt_at")
                revision.module.downgrade()
                assert not inspect(conn).has_table("escalation_outbox", schema=scratch)
            transaction.rollback()
    finally:
        engine.dispose()
