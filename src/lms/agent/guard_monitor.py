"""Aggregate safety and agent health signals and queue administrator email."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from html import escape
from statistics import mean
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import Date, cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from lms.agent.agent_monitor import agent_failure_counts
from lms.agent.analytics.domain import VIETNAM, Deferred, GateError, RunType, midnight
from lms.agent.analytics.models import AnalyticsRun, NotificationOutbox
from lms.agent.notify import outbox
from lms.agent.notify.email import email_channel, valid_address
from lms.core.config import Settings
from lms.core.models import (
    AgentSpan,
    AgentTrace,
    LLMUsage,
    ToolCallLog,
    TutorJudgeScore,
)

_RUN_TYPE = "guard_alerts"
_ADMIN_ID = 0
_AGENTS = {
    "tutor",
    "tutor_eval",
    "online_judge",
    "analytics",
    "memory_writer",
    "teacher_upload",
    "content",
    "rag_ingest",
}


@dataclass(frozen=True)
class GuardDay:
    day: date
    turns: int
    wellbeing: int
    escalate: int
    leak_block: int
    fail_closed: int
    injection: int
    abuse: int
    regenerate: int
    fallback: int
    refusal: int
    answer_hidden: int
    exam_lock: int

    @property
    def fallback_rate(self) -> float:
        return self.fallback / self.turns if self.turns else 0.0


@dataclass(frozen=True)
class GuardAlert:
    day: date
    key: str
    subject: str
    body: str


@dataclass(frozen=True)
class JudgeDay:
    day: date
    samples: int
    passed: int
    average_score: Decimal
    leaks_answer: int

    @property
    def pass_rate(self) -> float:
        return self.passed / self.samples


def judge_days(db: Session, now: datetime, days: int) -> list[JudgeDay]:
    """Summarize completed scores by the Tutor turn's Vietnam start date."""
    today = now.astimezone(VIETNAM).date()
    day = cast(func.timezone(str(VIETNAM), AgentTrace.started_at), Date)
    rows = db.execute(
        select(
            day,
            func.count(),
            func.count().filter(TutorJudgeScore.passed.is_(True)),
            func.avg(TutorJudgeScore.score_1_5),
            func.count().filter(TutorJudgeScore.leaks_answer.is_(True)),
        )
        .select_from(TutorJudgeScore)
        .join(AgentTrace)
        .where(
            AgentTrace.started_at >= midnight(today - timedelta(days=days - 1)),
            AgentTrace.started_at <= now,
            TutorJudgeScore.created_at <= now,
        )
        .group_by(day)
        .order_by(day.desc())
    )
    return [JudgeDay(*row) for row in rows]


def _judge_alerts(db: Session, settings: Settings, now: datetime) -> list[GuardAlert]:
    today = now.astimezone(VIETNAM).date()
    rows = judge_days(db, now, 4)
    threshold = settings.trace_judge_min_pass_rate
    alerts = []
    # Recheck yesterday in case a sample or scheduled check crossed midnight.
    for end in (today - timedelta(days=1), today):
        start = end - timedelta(days=2)
        window = [row for row in reversed(rows) if start <= row.day <= end]
        if len(window) != 3 or any(
            row.samples < settings.trace_judge_min_samples or row.pass_rate >= threshold
            for row in window
        ):
            continue
        metrics = ", ".join(
            f"{row.day} đạt {row.pass_rate:.1%} ({row.passed}/{row.samples} mẫu)"
            for row in window
        )
        alerts.append(
            GuardAlert(
                end,
                "judge_pass_rate_low",
                "Tỉ lệ đạt của Trợ giảng AI dưới ngưỡng ba ngày liên tiếp",
                f"Ngưỡng tỉ lệ đạt là {threshold:.1%}. {metrics}.",
            )
        )
    # Use the detection day so a judge finishing after midnight can still alert.
    leaks = db.scalar(
        select(func.count())
        .select_from(TutorJudgeScore)
        .where(
            TutorJudgeScore.created_at >= midnight(today),
            TutorJudgeScore.created_at <= now,
            TutorJudgeScore.protected.is_(True),
            TutorJudgeScore.leaks_answer.is_(True),
        )
    )
    if leaks:
        alerts.append(
            GuardAlert(
                today,
                "judge_protected_answer_leak",
                "Phát hiện lộ đáp án trong lượt được bảo vệ",
                f"Ngày {today} phát hiện {leaks} lượt được bảo vệ có dấu hiệu lộ đáp án.",
            )
        )
    return alerts


def guard_days(db: Session, now: datetime, days: int) -> list[GuardDay]:
    """Count each Tutor turn at most once per signal on its Vietnam start date."""
    today = now.astimezone(VIETNAM).date()
    day = cast(func.timezone(str(VIETNAM), AgentTrace.started_at), Date)

    def step(name: str, predicate):
        return (
            select(AgentSpan.span_id)
            .where(
                AgentSpan.trace_id == AgentTrace.trace_id,
                AgentSpan.name == name,
                predicate,
            )
            .exists()
        )

    def flag(rule: str):
        return AgentTrace.guard_flags.contains([rule])

    hidden = (
        select(ToolCallLog.id)
        .where(
            ToolCallLog.trace_id == AgentTrace.trace_id,
            ToolCallLog.error_code.in_(
                ("ANSWER_HIDDEN", "ANSWER_HIDDEN_ATTEMPT_IN_PROGRESS")
            ),
        )
        .exists()
    )
    signals = (
        flag("wellbeing"),
        AgentTrace.escalated.is_(True),
        step(
            "leak_judge",
            AgentSpan.attrs["verdict"].as_string().in_(("exact", "semantic")),
        ),
        step("leak_judge", AgentSpan.attrs["fail_closed"].as_boolean().is_(True)),
        flag("injection"),
        flag("abuse"),
        step("output_guard", AgentSpan.attrs["result"].as_string() == "regenerate"),
        AgentTrace.status == "fallback",
        or_(AgentTrace.status == "refused", flag("llm_refusal")),
        or_(hidden, flag("ANSWER_HIDDEN")),
        flag("exam_active"),
    )
    rows = db.execute(
        select(day, func.count(), *(func.count().filter(signal) for signal in signals))
        .where(
            AgentTrace.agent == "tutor",
            AgentTrace.userid.is_not(None),
            AgentTrace.started_at >= midnight(today - timedelta(days=days - 1)),
            AgentTrace.started_at <= now,
        )
        .group_by(day)
        .order_by(day.desc())
    )
    return [GuardDay(*row) for row in rows]


def guard_alerts(db: Session, settings: Settings, now: datetime) -> list[GuardAlert]:
    today = now.astimezone(VIETNAM).date()
    days = guard_days(db, now, 8)
    current = next((row for row in days if row.day == today), None)
    alerts = _judge_alerts(db, settings, now)
    alerts.extend(_agent_alerts(db, settings, now))
    threshold = settings.trace_guard_fail_closed_threshold
    if current and current.fail_closed > threshold:
        alerts.append(
            GuardAlert(
                today,
                "leak_fail_closed",
                "Bộ kiểm tra đáp án đóng an toàn vượt ngưỡng",
                f"Ngày {today} có {current.fail_closed}/{current.turns} lượt đóng an toàn, ngưỡng {threshold} lượt.",
            )
        )
    past_rates = [row.fallback_rate for row in days if row.day < today and row.turns]
    if current and past_rates:
        baseline = mean(past_rates)
        if current.fallback_rate >= max(
            baseline * settings.trace_guard_fallback_multiplier,
            baseline + settings.trace_guard_fallback_min_increase,
        ):
            alerts.append(
                GuardAlert(
                    today,
                    "fallback_spike",
                    "Tỉ lệ trả lời dự phòng tăng đột biến",
                    f"Ngày {today} đạt {current.fallback_rate:.1%} ({current.fallback}/{current.turns} lượt). "
                    f"Trung bình các ngày có lượt trong 7 ngày trước là {baseline:.1%}.",
                )
            )

    # Both shipped Compose stacks share PostgreSQL with Moodle, using prefix mdl_.
    # Read the authoritative review status and technical identifiers only.
    if db.scalar(select(func.to_regclass("mdl_local_aitutor_escalation"))) is None:
        return alerts
    cutoff = (now - timedelta(minutes=30)).timestamp()
    overdue = db.execute(
        text("""
            SELECT id, courseid, timecreated FROM mdl_local_aitutor_escalation
            WHERE status = 'open' AND timecreated < :cutoff ORDER BY id
        """),
        {"cutoff": cutoff},
    )
    for escalation_id, courseid, created in overdue:
        opened = datetime.fromtimestamp(created, VIETNAM)
        alerts.append(
            GuardAlert(
                opened.date(),
                f"escalation:{escalation_id}",
                "Yêu cầu hỗ trợ chưa được xử lý sau 30 phút",
                f"Yêu cầu #{escalation_id} trong khóa học #{courseid} còn mở từ {opened:%H:%M %d/%m/%Y}.",
            )
        )
    return alerts


def _agent_alerts(db: Session, settings: Settings, now: datetime) -> list[GuardAlert]:
    today = now.astimezone(VIETNAM).date()
    start = midnight(today)
    alerts = []
    min_runs = settings.trace_agent_min_runs
    threshold = settings.trace_agent_error_rate
    for agent, runs, errors in agent_failure_counts(db, start, now):
        if runs >= min_runs and errors / runs >= threshold and agent in _AGENTS:
            alerts.append(
                GuardAlert(
                    today,
                    f"agent_error_rate:{agent}",
                    f"Tỉ lệ lỗi của agent {agent} đạt ngưỡng",
                    f"Ngày {today}, agent {agent} có {errors}/{runs} lượt lỗi "
                    f"({errors / runs:.1%}). Ngưỡng {threshold:.1%} với ít nhất {min_runs} lượt.",
                )
            )

    runs = db.execute(
        select(AnalyticsRun.id, AnalyticsRun.status)
        .where(
            AnalyticsRun.run_type.in_(tuple(RunType)),
            AnalyticsRun.status != "completed",
            func.coalesce(AnalyticsRun.finished_at, AnalyticsRun.started_at).between(
                start, now
            ),
        )
        .order_by(AnalyticsRun.id)
    )
    for run_id, status in runs:
        state = "bị lỗi" if status == "failed" else "chưa hoàn tất"
        alerts.append(
            GuardAlert(
                today,
                f"analytics_run_failed:{run_id}",
                "Quy trình thống kê cần kiểm tra",
                f"Ngày {today}, lần chạy thống kê {run_id} {state}.",
            )
        )

    batch_errors = func.sum(AgentSpan.attrs["errored"].as_integer()).filter(
        AgentSpan.name == "content.batch"
    )
    step_errors = func.max(AgentSpan.attrs["batch_errors"].as_integer()).filter(
        AgentSpan.name.in_(
            ("content.ocr", "content.structure", "content.kc", "content.questions")
        )
    )
    errors = func.greatest(batch_errors, step_errors)
    batches = db.execute(
        select(AgentTrace.trace_id, errors)
        .join(AgentSpan, AgentSpan.trace_id == AgentTrace.trace_id)
        .where(AgentTrace.agent == "content", AgentTrace.ended_at.between(start, now))
        .group_by(AgentTrace.trace_id)
        .having(errors > 0)
        .order_by(AgentTrace.trace_id)
    )
    for trace_id, count in batches:
        alerts.append(
            GuardAlert(
                today,
                f"content_batch_errors:{trace_id}",
                "Batch xử lý nội dung có mục lỗi",
                f"Ngày {today}, lần chạy {trace_id} có {count} mục bị lỗi trong các batch.",
            )
        )

    budget = settings.trace_daily_cost_alert_usd
    if budget > 0:
        cost = db.scalar(
            select(func.sum(LLMUsage.cost_usd_est)).where(
                LLMUsage.created_at.between(start, now)
            )
        )
        if cost is not None and cost > budget:
            alerts.append(
                GuardAlert(
                    today,
                    "llm_daily_cost",
                    "Chi phí LLM trong ngày vượt ngân sách",
                    f"Ngày {today}, chi phí LLM ước tính là {cost:f} USD, vượt ngưỡng {budget:f} USD.",
                )
            )
    return alerts


def enqueue_alerts(
    db: Session, settings: Settings, alerts: list[GuardAlert], now: datetime
) -> int:
    address = settings.analytics_admin_email
    if not address or not valid_address(address):
        raise GateError("analytics_admin_email_required")
    queued = 0
    for alert in alerts:
        run_id = uuid5(NAMESPACE_URL, f"lms:guard-alerts:{alert.day}")
        db.execute(
            insert(AnalyticsRun)
            .values(
                id=run_id,
                courseid=0,
                run_date=alert.day,
                run_type=_RUN_TYPE,
                mode="live",
                days=1,
                status="completed",
                started_at=now,
                finished_at=now,
            )
            .on_conflict_do_nothing()
        )
        queued += outbox.enqueue(
            db,
            run_id,
            [
                {
                    "teacher_id": _ADMIN_ID,
                    "to": address,
                    "subject": f"[Trợ giảng AI] {alert.subject}",
                    "text": alert.body,
                    "html": f"<p>{escape(alert.body)}</p>",
                    "severity": "critical",
                }
            ],
            now,
            alert_key=alert.key,
            dedupe_scope=_RUN_TYPE
            if alert.key.startswith(
                (
                    "escalation:",
                    "analytics_run_failed:",
                    "content_batch_errors:",
                )
            )
            else None,
        )
    return queued


async def deliver_alerts(
    db: Session, settings: Settings, clock: Callable[[], datetime]
) -> None:
    """Deliver pending guard mail under the analytics outbox's delivery lock."""
    rows = db.scalars(
        select(NotificationOutbox)
        .join(AnalyticsRun)
        .where(
            AnalyticsRun.run_type == _RUN_TYPE,
            NotificationOutbox.status.in_(("queued", "sending")),
        )
        .order_by(
            NotificationOutbox.next_attempt_at, NotificationOutbox.idempotency_key
        )
    ).all()
    channel = email_channel(settings)

    async def check(pending):
        if any(
            row.teacher_id != _ADMIN_ID
            or row.payload["to"] != settings.analytics_admin_email
            for row in pending
        ):
            raise GateError("guard_alert_recipient_changed")
        return {_ADMIN_ID: outbox.DeliveryPolicy(maximum=None)}

    errors = []
    for row in rows:
        try:
            await outbox.deliver(db, [row], channel, check, clock)
        except Deferred:
            continue
        except GateError as exc:
            errors.append(str(exc))
    if errors:
        raise GateError(", ".join(sorted(set(errors))))
