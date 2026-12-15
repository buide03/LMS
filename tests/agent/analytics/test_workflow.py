import json
from contextlib import asynccontextmanager, nullcontext
from datetime import timedelta
from email import policy
from email.parser import BytesParser
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from typer.testing import CliRunner

from evals.analytics.fixtures import KC, NAMES, NOW
from lms.agent.analytics import cli
from lms.agent.analytics.domain import STEPS, GateError, Mode, RunType
from lms.agent.analytics.models import (
    AlertHistory,
    AnalyticsRun,
    MetricSnapshot,
    NotificationOutbox,
    ReportArchive,
    RunPseudonym,
    TeacherPreferences,
)
from lms.agent.analytics.workflow import RunSpec
from lms.agent.notify.email import DeliveryError, UncertainDelivery
from lms.agent.notify.outbox import message_key
from lms.core import llm
from lms.core.models import AgentSpan, AgentTrace


def spec(*, mode=Mode.SHADOW, kind=RunType.DAILY, student=None, days=1):
    return RunSpec(7, NOW.date(), kind, mode, days, student)


def queued(db):
    return list(db.scalars(select(NotificationOutbox)))


def mail(harness):
    return [
        BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        for path in harness.paths.glob("*.eml")
    ]


def previous_shadow(db, *, days=15):
    then = NOW - timedelta(days=days)
    db.add(
        AnalyticsRun(
            id=uuid4(),
            courseid=7,
            run_date=then.date(),
            run_type="daily_digest",
            mode="shadow",
            started_at=then,
            finished_at=then,
            status="completed",
            days=1,
        )
    )
    db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("step", STEPS[:13])
async def test_every_gate_through_delivery_preflight_is_fail_closed(
    harness, monkeypatch, step
):
    actual = getattr(harness.steps, step)

    async def fail(*args):
        if step != "deliver":
            await actual(*args)
        raise GateError("injected")

    monkeypatch.setattr(harness.steps, step, fail)
    run = await harness.workflow.run(spec())
    assert (run.status, run.error) == ("failed", "injected")
    checkpoints = harness.workflow.steps(run.id)
    index = STEPS.index(step)
    assert [c.status for c in checkpoints] == [
        *["done"] * index,
        "failed",
        *["pending"] * (13 - index),
    ]
    assert not queued(harness.db)
    [incident] = mail(harness)
    assert str(incident["To"]) == harness.settings.analytics_admin_email
    assert "injected" in incident.get_body().get_content()
    started = [c.started_at for c in checkpoints[:index]]
    calls = len(harness.requests)
    harness.moodle.now += timedelta(minutes=1)
    monkeypatch.setattr(harness.steps, step, actual)
    recovered = await harness.workflow.resume(run.id)
    assert recovered.status == "completed"
    assert [c.started_at for c in harness.workflow.steps(run.id)[:index]] == started
    if index > STEPS.index("generate_report"):
        assert len(harness.requests) == calls
    assert len(queued(harness.db)) == 1
    assert len(mail(harness)) == 2


@pytest.mark.asyncio
async def test_idempotent_shadow_and_anonymous_prompt(harness):
    requested = spec(kind=RunType.STUDENT, student=41, days=30)
    first = await harness.workflow.run(requested)
    assert first.status == "completed", first.error
    assert (await harness.workflow.run(requested)).id == first.id
    assert (await harness.workflow.resume(first.id)).id == first.id
    with pytest.raises(GateError, match="run_key_conflict"):
        await harness.workflow.run(spec(kind=RunType.STUDENT, student=42, days=30))
    assert len(queued(harness.db)) == 1
    [request] = harness.requests
    for forbidden in (
        *NAMES,
        "learner@example.invalid",
        "teacher@example.invalid",
        "session-0",
        "raw transcript",
    ):
        assert forbidden not in request
    assert "S001" in request and "S002" not in request
    assert "Nhầm dấu khi chuyển vế" in request
    [digest] = mail(harness)
    text = digest.get_body(preferencelist=("plain",)).get_content()
    assert digest.get_body(preferencelist=("html",))
    assert "S001" in text and all(name not in text for name in NAMES)
    assert "Xem trên Moodle" in text and "user/view.php" not in text
    assert str(digest["To"]) == "admin@example.invalid"
    assert harness.db.get(ReportArchive, first.id)
    assert harness.db.scalar(select(func.count()).select_from(MetricSnapshot)) > 10
    assert harness.db.scalar(select(func.count()).select_from(RunPseudonym)) == 2
    trace = harness.db.scalar(select(AgentTrace))
    assert trace.agent == "analytics" and trace.session_id == str(first.id)
    spans = list(harness.db.scalars(select(AgentSpan).order_by(AgentSpan.started_at)))
    assert [span.name for span in spans] == [f"analytics.{name}" for name in STEPS]
    assert [span.attrs for span in spans] == [{"step_no": i} for i in range(1, 15)]


@pytest.mark.asyncio
async def test_live_restores_name_and_records_alerts(harness):
    previous_shadow(harness.db)
    run = await harness.workflow.run(
        spec(mode=Mode.LIVE, kind=RunType.STUDENT, student=41, days=30)
    )
    assert run.status == "completed", run.error
    [digest] = mail(harness)
    text = digest.get_body(preferencelist=("plain",)).get_content()
    assert str(digest["To"]) == "teacher@example.invalid"
    assert NAMES[0] in text and KC in text and "Nhầm dấu khi chuyển vế" in text
    assert "Mức độ nắm vững – 40%" in text and "id=41&course=7" in text
    assert harness.db.scalar(select(func.count()).select_from(AlertHistory)) > 3
    repeat = await harness.workflow.run(
        spec(mode=Mode.LIVE, kind=RunType.WEEKLY, days=7)
    )
    steps = {c.name: c.output_ref for c in harness.workflow.steps(repeat.id)}
    assert steps["dedupe_with_memory"]["alerts"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "teacher_state", ["absent", "muted", "invalid_address", "wrong_role"]
)
async def test_student_digest_fails_closed_without_valid_teacher(
    harness, teacher_state
):
    if teacher_state == "absent":
        harness.moodle.people.clear()
    elif teacher_state == "muted":
        harness.db.add(TeacherPreferences(teacher_id=501, courseid=7, channels=[]))
        harness.db.commit()
    elif teacher_state == "invalid_address":
        harness.moodle.people[0].email = "bad-address"
    else:
        harness.moodle.people[0].roles = ["student"]
    run = await harness.workflow.run(spec(kind=RunType.STUDENT, student=41))
    assert run.error == "no_eligible_teacher"
    assert not queued(harness.db) and not harness.requests
    assert harness.workflow.steps(run.id)[6].status == "failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["teacher", "email", "student", "preferences"])
async def test_scope_rechecked_before_delivery(harness, monkeypatch, change):
    previous_shadow(harness.db)
    original = harness.steps.deliver

    async def close_scope(*args):
        if change == "teacher":
            harness.moodle.people.clear()
        elif change == "email":
            harness.moodle.people[0].email = "new@example.invalid"
        elif change == "student":
            harness.moodle.snapshot["moodle"]["enrolments"].pop(0)
        else:
            harness.db.add(
                TeacherPreferences(
                    teacher_id=501,
                    courseid=7,
                    muted_rules=["answer_seeking"],
                )
            )
            harness.db.commit()
        return await original(*args)

    monkeypatch.setattr(harness.steps, "deliver", close_scope)
    run = await harness.workflow.run(spec(mode=Mode.LIVE))
    assert run.status == "failed"
    assert run.error in {
        "teacher_scope_changed",
        "student_scope_changed",
        "teacher_preferences_changed",
    }
    assert not queued(harness.db)
    assert all(
        str(message["To"]) == harness.settings.analytics_admin_email
        for message in mail(harness)
    )


@pytest.mark.asyncio
async def test_quality_gate_refreshes_snapshot_on_resume(harness):
    meta = harness.moodle.snapshot["moodle"]
    watermark = meta["latest_log_at"]
    meta["latest_log_at"] = int((NOW - timedelta(hours=2)).timestamp())
    run = await harness.workflow.run(spec())
    assert run.error == "stale_moodle_log"
    assert not queued(harness.db)
    meta["latest_log_at"] = watermark
    assert (await harness.workflow.resume(run.id)).status == "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_passes", [True, False])
async def test_grounding_retries_once_then_uses_template(
    harness, monkeypatch, retry_passes
):
    original = llm.parse

    def corrupt(*args, **kwargs):
        expected = original(*args, **kwargs)
        if len(harness.requests) == 1 or not retry_passes:
            return expected.model_copy(update={"class_summary": "Có 9999 học sinh."})
        return expected

    monkeypatch.setattr(llm, "parse", corrupt)
    run = await harness.workflow.run(spec())
    assert run.status == "completed"
    assert (
        len(harness.requests) == 2 and "<grounding_errors>number" in harness.requests[1]
    )
    archived = harness.db.get(ReportArchive, run.id)
    assert archived.report_json["fallback"] is not retry_passes
    assert "9999" not in archived.summary


@pytest.mark.asyncio
async def test_live_requires_sufficient_shadow_period(harness):
    previous_shadow(harness.db, days=13)
    run = await harness.workflow.run(spec(mode=Mode.LIVE))
    assert run.error == "shadow_period"
    assert not queued(harness.db)


@pytest.mark.asyncio
async def test_configured_critical_approval_then_resume(harness):
    previous_shadow(harness.db)
    harness.settings.analytics_require_critical_approval = True
    harness.moodle.snapshot["tutor"]["traces"][0]["escalated"] = True
    run = await harness.workflow.run(spec(mode=Mode.LIVE))
    assert run.error == "critical_approval_required"
    assert not queued(harness.db)
    harness.steps.approve_critical = True
    assert (await harness.workflow.resume(run.id)).status == "completed"
    assert len(harness.requests) == 1


@pytest.mark.asyncio
async def test_record_failure_does_not_resend(harness, monkeypatch):
    original = harness.steps.record

    async def fail(*_args):
        raise GateError("record_failure")

    monkeypatch.setattr(harness.steps, "record", fail)
    run = await harness.workflow.run(spec())
    assert run.error == "record_failure"
    assert queued(harness.db)[0].status == "sent"
    monkeypatch.setattr(harness.steps, "record", original)
    assert (await harness.workflow.resume(run.id)).status == "completed"
    assert len(mail(harness)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("uncertain", [True, False])
async def test_transport_failures_resume_safely(harness, monkeypatch, uncertain):
    send = harness.steps.channel.send
    attempt_times = []

    def fail(key, payload):
        if payload["subject"] == "Quy trình thống kê cần kiểm tra":
            send(key, payload)
            return
        attempt_times.append(harness.moodle.now)
        if uncertain:
            raise UncertainDelivery("disconnect")
        if len(attempt_times) <= 3:
            raise DeliveryError("rejected")
        send(key, payload)

    monkeypatch.setattr(harness.steps.channel, "send", fail)
    run = await harness.workflow.run(spec())
    if uncertain:
        assert run.error == "mail_delivery_uncertain"
        assert (
            await harness.workflow.resume(run.id)
        ).error == "mail_delivery_uncertain"
        assert len(attempt_times) == 1
    else:
        assert run.status == "waiting"
        for minutes in (1, 5, 15):
            harness.moodle.now += timedelta(minutes=minutes)
            run = await harness.workflow.resume(run.id)
        assert run.status == "completed"
        assert attempt_times == [NOW + timedelta(minutes=m) for m in (0, 1, 6, 21)]
        assert queued(harness.db)[0].attempts == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("critical", [True, False])
async def test_quiet_hours_defer_until_six_except_critical(harness, critical):
    previous_shadow(harness.db)
    harness.moodle.now = NOW.replace(hour=21)
    activity = harness.moodle.snapshot["moodle"]
    activity["latest_log_at"] = int(harness.moodle.now.timestamp())
    if critical:
        harness.moodle.snapshot["tutor"]["traces"][0]["escalated"] = True
    run = await harness.workflow.run(spec(mode=Mode.LIVE))
    [outbox] = queued(harness.db)
    if critical:
        assert run.status == "completed" and outbox.status == "sent"
    else:
        assert run.status == "waiting" and outbox.attempts == 0
        assert not mail(harness)
        due = harness.moodle.now.replace(hour=6) + timedelta(days=1)
        assert outbox.next_attempt_at == due
        harness.moodle.now = due
        assert (await harness.workflow.resume(run.id)).status == "completed"
        assert outbox.status == "sent"


@pytest.mark.asyncio
async def test_caps_daily_messages_even_for_critical_alerts(harness):
    previous_shadow(harness.db)
    run_id = harness.db.scalar(select(AnalyticsRun.id))
    for index in range(5):
        harness.db.add(
            NotificationOutbox(
                idempotency_key=message_key(run_id, index),
                run_id=run_id,
                teacher_id=501,
                channel="email",
                alert_key=f"prior-{index}",
                payload={},
                status="sent",
                sent_at=NOW - timedelta(minutes=1),
                next_attempt_at=NOW,
            )
        )
    harness.db.add(TeacherPreferences(teacher_id=501, courseid=7, max_per_day=10))
    harness.db.commit()
    harness.moodle.snapshot["tutor"]["traces"][0]["escalated"] = True
    run = await harness.workflow.run(spec(mode=Mode.LIVE))
    assert run.status == "completed"
    blocked = harness.db.scalar(
        select(NotificationOutbox).where(NotificationOutbox.run_id == run.id)
    )
    assert (blocked.status, blocked.last_error, blocked.attempts) == (
        "suppressed",
        "daily_limit",
        0,
    )
    assert not mail(harness)


@pytest.mark.asyncio
async def test_teacher_names_from_tutor_topics_are_filtered(harness):
    fullname = "Vũ Phương Linh"
    harness.moodle.people[0].fullname = fullname
    tutor = harness.moodle.snapshot["tutor"]
    tutor["sessions"][1]["topics"][0]["asked_about"] = f"Hỏi {fullname} cách chuyển vế"
    run = await harness.workflow.run(spec(kind=RunType.STUDENT, student=41, days=30))
    assert run.status == "completed"
    assert fullname not in harness.requests[0]
    assert fullname not in mail(harness)[0].get_body().get_content()


def test_cli_student_status_and_resume(harness, monkeypatch):
    @asynccontextmanager
    async def runtime(**_options):
        yield harness.workflow

    monkeypatch.setattr(cli, "runtime", runtime)
    monkeypatch.setattr(cli, "clock", lambda: harness.moodle.now)
    monkeypatch.setattr(cli, "get_session", lambda: nullcontext(harness.db))
    runner = CliRunner()
    started = runner.invoke(cli.app, ["student", "--course", "7", "--student", "41"])
    assert started.exit_code == 0, started.output
    run = json.loads(started.stdout)
    assert (run["status"], run["type"], run["mode"]) == (
        "completed",
        "student_digest",
        "shadow",
    )
    inspected = runner.invoke(cli.app, ["status", "--run", run["id"]])
    assert inspected.exit_code == 0
    assert [step["name"] for step in json.loads(inspected.stdout)["steps"]] == list(
        STEPS
    )
    resumed = runner.invoke(cli.app, ["resume", "--run", run["id"]])
    assert resumed.exit_code == 0 and json.loads(resumed.stdout) == run
    assert runner.invoke(cli.app, ["resume", "--due"]).exit_code == 0
    assert len(mail(harness)) == 1
