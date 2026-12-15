"""Exercise durable workflow state offline with SQL-backed checkpoints."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from sqlalchemy import DateTime, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.types import TypeDecorator

from evals.analytics.fixtures import NOW, snapshot
from lms.agent.analytics import grounding, pipeline, workflow
from lms.agent.analytics.models import AnalyticsRun
from lms.agent.analytics.snapshot import CourseActivity, Teacher
from lms.agent.notify.email import FileEmail
from lms.core import llm
from lms.core.config import Settings
from lms.core.db import SCHEMA, Base
from lms.core.models import AgentSpan, AgentTrace


@compiles(JSONB, "sqlite")
def sqlite_json(_element, _compiler, **_kwargs):
    return "JSON"


class SQLiteTimestamp(TypeDecorator):
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(UTC).replace(tzinfo=None) if value is not None else None

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None else None


@pytest.fixture
def db(monkeypatch):
    tables = [
        table
        for table in Base.metadata.tables.values()
        if table.name
        in {
            "analytics_run",
            "analytics_run_step",
            "alert_history",
            "intervention_log",
            "metric_snapshot",
            "notification_outbox",
            "report_archive",
            "run_pseudonym",
            "teacher_preferences",
            AgentTrace.__tablename__,
            AgentSpan.__tablename__,
        }
    ]
    for table in tables:
        for column in table.c:
            if isinstance(column.type, DateTime):
                monkeypatch.setattr(column, "type", SQLiteTimestamp())
    engine = create_engine("sqlite://").execution_options(
        schema_translate_map={SCHEMA: None}
    )
    try:
        with (
            engine.connect() as conn,
            Session(bind=conn, expire_on_commit=False) as session,
        ):
            Base.metadata.create_all(conn, tables=tables)
            conn.commit()
            yield session
    finally:
        engine.dispose()


class FakeMoodle:
    def __init__(self):
        self.now = NOW
        self.people = [
            Teacher(userid=501, email="teacher@example.invalid", roles=["teacher"])
        ]
        self.snapshot = snapshot()
        self.activity_reads = 0

    async def teachers(self, course):
        assert course == 7
        return self.people

    async def course_activity(self, course, since):
        assert course == 7
        self.activity_reads += 1
        return CourseActivity.model_validate(
            {
                **self.snapshot["moodle"],
                "since": since,
                "observed_at": int(self.now.timestamp()),
                "latest_log_at": self.snapshot["moodle"]["latest_log_at"],
            }
        )


@pytest.fixture
def harness(db, tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        analytics_admin_email="admin@example.invalid",
        moodle_url="https://school.example.invalid/moodle",
        trace_enabled=True,
    )
    moodle = FakeMoodle()
    mailer = FileEmail(tmp_path, settings.smtp_from)
    monkeypatch.setattr(workflow, "redis_lock", lambda *_args: nullcontext())
    monkeypatch.setattr(workflow, "postgres_lock", lambda *_args: nullcontext())
    monkeypatch.setattr(
        pipeline, "postgres_lock", lambda *_args, **_kwargs: nullcontext()
    )
    monkeypatch.setattr(pipeline, "read_tutor", lambda *_args: moodle.snapshot["tutor"])
    requests = []

    def parse(task, *, messages, output_model, **kwargs):
        assert task == "analytics_report"
        content = messages[0].parts[0].text
        requests.append(content)
        xml = ElementTree.fromstring("<data>" + content + "</data>")
        source = {
            field: json.loads(xml.findtext(field)) for field in ("metrics", "alerts")
        }
        result = grounding.fallback(source, insufficient=True)
        assert isinstance(result, output_model)
        return result

    monkeypatch.setattr(llm, "parse", parse)
    steps = pipeline.Pipeline(db, moodle, mailer, settings, lambda: moodle.now)
    return SimpleNamespace(
        db=db,
        moodle=moodle,
        settings=settings,
        paths=tmp_path,
        steps=steps,
        requests=requests,
        workflow=workflow.Workflow(steps, None),
    )


def seed_shadow(db: Session, started_at: datetime, *, run_date=None) -> AnalyticsRun:
    from uuid import uuid4

    entry = AnalyticsRun(
        id=uuid4(),
        courseid=7,
        run_date=run_date or started_at.date(),
        run_type="daily_digest",
        mode="shadow",
        started_at=started_at,
        finished_at=started_at,
        status="completed",
        days=1,
    )
    db.add(entry)
    db.commit()
    return entry
