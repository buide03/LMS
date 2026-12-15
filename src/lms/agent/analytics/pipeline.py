"""The fourteen ordered analytics workflow steps."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from lms.agent.analytics import grounding, metrics, recipients, report, rules
from lms.agent.analytics.domain import Deferred, GateError, Mode, RunType
from lms.agent.analytics.models import (
    AlertHistory,
    AnalyticsRun,
    InterventionLog,
    MetricSnapshot,
    NotificationOutbox,
    ReportArchive,
    RunPseudonym,
    TeacherPreferences,
)
from lms.agent.analytics.render import render_email
from lms.agent.analytics.snapshot import (
    AnalyticsMoodle,
    read_tutor,
    validate_quality,
    window,
)
from lms.agent.notify import outbox
from lms.agent.notify.email import Channel, valid_address
from lms.core.config import Settings
from lms.core.llm import LLMParseError, LLMRefusal, LLMTruncated

INTERVENTIONS = {"review_lesson", "practice_kc", "check_in"}


@contextmanager
def postgres_lock(db: Session, scope: str, *, defer: bool = False) -> Iterator[None]:
    """Protect committed checkpoints on a dedicated PostgreSQL connection."""
    key = func.hashtextextended(scope, 0)
    acquired = db.scalar(select(func.pg_try_advisory_lock(key)))
    try:
        if not acquired:
            if defer:
                raise Deferred
            raise GateError("run_locked")
        db.commit()
        yield
    finally:
        db.rollback()
        if acquired:
            db.execute(select(func.pg_advisory_unlock(key)))
            db.commit()


class Pipeline:
    def __init__(
        self,
        db: Session,
        moodle: AnalyticsMoodle,
        channel: Channel,
        settings: Settings,
        clock: Callable[[], datetime],
        *,
        approve_critical: bool = False,
        retry_failed: bool = False,
    ):
        self.db = db
        self.moodle = moodle
        self.channel = channel
        self.settings = settings
        self.clock = clock
        self.approve_critical = approve_critical
        self.retry_failed = retry_failed

    async def acquire_lock(self, run: AnalyticsRun, state: dict) -> dict:
        # The runner holds both course locks before loading or creating the run.
        return {}

    async def snapshot_data(self, run: AnalyticsRun, state: dict) -> dict:
        start, end = window(run)
        activity = await self.moodle.course_activity(
            run.courseid, int(start.timestamp())
        )
        checked = self.clock()
        snap = activity.model_dump(exclude={"enrolments"})
        snap["enrolments"] = [
            enrol.model_dump(exclude={"fullname"}) for enrol in activity.enrolments
        ]
        private = [
            {
                "run_id": run.id,
                "userid": userid,
                "student_ref": f"S{index:03d}",
                "fullname": name,
            }
            for index, (userid, name) in enumerate(
                sorted(
                    {
                        entry.userid: entry.fullname for entry in activity.enrolments
                    }.items()
                ),
                1,
            )
        ]
        if private:
            self.db.execute(insert(RunPseudonym).values(private))
        return jsonable_encoder(
            {
                "moodle": snap,
                "end": end,
                "checked_at": checked,
                "tutor": read_tutor(self.db, run.courseid, start, end),
            }
        )

    async def validate_data_quality(self, run: AnalyticsRun, state: dict) -> dict:
        snap = state["snapshot_data"]
        validate_quality(
            snap, run.courseid, checked_at=datetime.fromisoformat(snap["checked_at"])
        )
        return {}

    def _identities(self, run: AnalyticsRun) -> list[RunPseudonym]:
        return list(
            self.db.scalars(select(RunPseudonym).where(RunPseudonym.run_id == run.id))
        )

    async def compute_metrics(self, run: AnalyticsRun, state: dict) -> dict:
        result = metrics.compute_metrics(
            state["snapshot_data"],
            day=run.run_date,
            days=run.days,
            student_id=run.student_id,
            names=[item.fullname for item in self._identities(run)],
        )
        snapshots = [
            {
                "date": run.run_date,
                "userid": int(userid),
                "courseid": run.courseid,
                "run_type": run.run_type,
                "metric_key": key,
                "value": value,
                "kc_code": key.removeprefix("kc.").rsplit(".", 1)[0]
                if key.startswith("kc.")
                else None,
            }
            for userid, student in result["students"].items()
            for key, value in student["values"].items()
            if value is not None
        ]
        if snapshots:
            self.db.execute(insert(MetricSnapshot).on_conflict_do_nothing(), snapshots)
        return result

    def _preferences(self, run: AnalyticsRun) -> dict[int, TeacherPreferences]:
        return {
            p.teacher_id: p
            for p in self.db.scalars(
                select(TeacherPreferences)
                .where(TeacherPreferences.courseid == run.courseid)
                .execution_options(populate_existing=True)
            )
        }

    async def apply_rules(self, run: AnalyticsRun, state: dict) -> dict:
        preferences = self._preferences(run)
        overrides = {}
        if any(row.rule_overrides for row in preferences.values()):
            teachers = recipients.eligible_teachers(
                await self.moodle.teachers(run.courseid), preferences
            )
            overrides = recipients.agreed_overrides(list(teachers), preferences)
        return rules.evaluate(
            run.courseid, state["compute_metrics"], rules.load_rules(), overrides
        )

    async def dedupe_with_memory(self, run: AnalyticsRun, state: dict) -> dict:
        result = state["apply_rules"]
        history = {
            row.alert_key: row
            for row in self.db.scalars(
                select(AlertHistory).where(AlertHistory.courseid == run.courseid)
            )
        }
        return {
            "alerts": [
                alert
                for alert in result["alerts"]
                if rules.should_notify(
                    alert,
                    history.get(alert["alert_key"]),
                    self.clock(),
                    result["cooldown_days"],
                )
            ],
            "insufficient": result["insufficient"],
        }

    async def resolve_recipients(self, run: AnalyticsRun, state: dict) -> dict:
        preferences = self._preferences(run)
        roster = await self.moodle.teachers(run.courseid)
        teachers = recipients.eligible_teachers(roster, preferences)
        if not teachers:
            raise GateError("no_eligible_teacher")
        alerts = state["dedupe_with_memory"]["alerts"]
        selected = []
        for teacher_id in sorted(teachers):
            preference = preferences.get(teacher_id)
            muted = set(preference.muted_rules) if preference else set()
            selected.append(
                {
                    "id": teacher_id,
                    "email": teachers[teacher_id].email,
                    "alert_keys": [
                        a["alert_key"] for a in alerts if a["rule_id"] not in muted
                    ],
                }
            )
        if run.student_id is not None:
            selected = [
                max(selected, key=lambda recipient: len(recipient["alert_keys"]))
            ]
        covered = {key for recipient in selected for key in recipient["alert_keys"]}
        if covered != {a["alert_key"] for a in alerts}:
            raise GateError("no_teacher_for_alert")
        return {
            "teachers": selected,
            "teacher_names": [
                teacher.fullname for teacher in roster if teacher.fullname
            ],
            "alerts": alerts,
        }

    def _history_context(self, run: AnalyticsRun, measured: dict) -> dict:
        last = self.db.scalar(
            select(ReportArchive)
            .join(AnalyticsRun, ReportArchive.run_id == AnalyticsRun.id)
            .where(
                ReportArchive.courseid == run.courseid,
                AnalyticsRun.run_type == run.run_type,
                AnalyticsRun.run_date < run.run_date,
                AnalyticsRun.student_id == run.student_id,
                AnalyticsRun.mode == run.mode,
            )
            .order_by(AnalyticsRun.run_date.desc())
            .limit(1)
        )
        event = InterventionLog
        rows = self.db.execute(
            select(event.action_type, func.count(), func.avg(event.outcome_7d))
            .where(
                event.courseid == run.courseid,
                event.action_type.in_(INTERVENTIONS),
                event.userid.in_(list(map(int, measured["students"]))),
                event.created_at < window(run)[1],
                event.outcome_7d.between(-100, 100),
            )
            .group_by(event.action_type)
        )
        return {
            "last_report_summary": {
                k: v
                for k, v in last.report_json.get("class_metrics", {}).items()
                if k in measured["class"] and type(v) in (int, float)
            }
            if last
            else {},
            "intervention_history": [
                {"action_type": action, "count": count, "mean_outcome": outcome}
                for action, count, outcome in rows
            ],
        }

    async def generate_report(self, run: AnalyticsRun, state: dict) -> dict:
        people = self._identities(run)
        measured = state["compute_metrics"]
        recipients_state = state["resolve_recipients"]
        source = report.report_input(
            measured,
            recipients_state["alerts"],
            {str(p.userid): p.student_ref for p in people},
            [p.fullname for p in people] + recipients_state["teacher_names"],
        )
        source["metrics"]["class"]["students_with_insufficient_data"] = len(
            state["dedupe_with_memory"]["insufficient"]
        )
        source.update(self._history_context(run, measured))
        result = report.generate(source, run_id=str(run.id))
        return {"report": result.model_dump(), "source": source}

    async def validate_grounding(self, run: AnalyticsRun, state: dict) -> dict:
        generation = state["generate_report"]
        source = generation["source"]
        candidate = report.ClassReport.model_validate(generation["report"])
        names = [item.fullname for item in self._identities(run)] + state[
            "resolve_recipients"
        ]["teacher_names"]
        issues = grounding.validate(candidate, source, names)
        if not issues:
            return {"report": candidate.model_dump(), "fallback": False}
        try:
            candidate = report.generate(source, run_id=str(run.id), issues=issues)
        except (LLMRefusal, LLMTruncated, LLMParseError):
            candidate = None
        if candidate is not None and not grounding.validate(candidate, source, names):
            return {"report": candidate.model_dump(), "fallback": False}
        fallback = grounding.fallback(
            source, insufficient=bool(state["dedupe_with_memory"]["insufficient"])
        )
        return {"report": fallback.model_dump(), "fallback": True}

    async def render(self, run: AnalyticsRun, state: dict) -> dict:
        scope = state["resolve_recipients"]
        alerts = scope["alerts"]
        source = state["generate_report"]["source"]
        candidate = report.ClassReport.model_validate(
            state["validate_grounding"]["report"]
        )
        caveat = "Chưa đủ dữ liệu để đánh giá một số học sinh."
        if (
            state["dedupe_with_memory"]["insufficient"]
            and caveat not in candidate.data_caveats
        ):
            candidate.data_caveats.append(caveat)
        hidden = run.mode == Mode.SHADOW
        names = (
            {} if hidden else {p.student_ref: p.fullname for p in self._identities(run)}
        )
        targets = scope["teachers"]
        if hidden:
            targets = [
                {
                    "id": 0,
                    "email": self.settings.analytics_admin_email,
                    "alert_keys": [a["alert_key"] for a in alerts],
                }
            ]
        messages = []
        for target in targets:
            keys = set(target["alert_keys"])
            filtered = [
                item
                for a, item in zip(alerts, source["alerts"], strict=True)
                if a["alert_key"] in keys
            ]
            selected = candidate
            if len(filtered) < len(alerts):
                selected = grounding.fallback(
                    {**source, "alerts": filtered},
                    insufficient=bool(state["dedupe_with_memory"]["insufficient"]),
                )
            body = render_email(
                selected,
                source,
                run_type=RunType(run.run_type),
                mode=Mode(run.mode),
                date=run.run_date.isoformat(),
                course=run.courseid,
                student_id=run.student_id,
                names=names,
                moodle_url=self.settings.moodle_url,
            )
            severity = max(
                (a["severity"] for a in filtered),
                key=rules.SEVERITY.__getitem__,
                default="info",
            )
            messages.append(
                {
                    **body,
                    "teacher_id": target["id"],
                    "to": target["email"],
                    "severity": severity,
                    "alert_keys": sorted(keys),
                    "alert_rules": sorted({a["rule_id"] for a in filtered}),
                }
            )
        return {"messages": messages}

    async def approve(self, run: AnalyticsRun, state: dict) -> dict:
        messages = state["render"]["messages"]
        if not valid_address(self.settings.analytics_admin_email or ""):
            raise GateError("analytics_admin_email_required")
        if run.mode == Mode.LIVE:
            shadow_eligible = (
                select(AnalyticsRun.id)
                .where(
                    AnalyticsRun.courseid == run.courseid,
                    AnalyticsRun.mode == Mode.SHADOW,
                    AnalyticsRun.status == "completed",
                    AnalyticsRun.started_at <= self.clock() - timedelta(days=14),
                )
                .exists()
            )
            if not self.db.scalar(select(shadow_eligible)):
                raise GateError("shadow_period")
            if (
                self.settings.analytics_require_critical_approval
                and not self.approve_critical
                and any(m["severity"] == "critical" for m in messages)
            ):
                raise GateError("critical_approval_required")
        elif run.mode != Mode.SHADOW:
            raise GateError("run_mode")
        return {}

    async def enqueue_outbox(self, run: AnalyticsRun, state: dict) -> dict:
        outbox.enqueue(self.db, run.id, state["render"]["messages"], self.clock())
        return {}

    async def _check_delivery(
        self, run: AnalyticsRun, state: dict, rows: list[NotificationOutbox]
    ) -> dict[int, outbox.DeliveryPolicy]:
        preferences = self._preferences(run)
        teachers = recipients.eligible_teachers(
            await self.moodle.teachers(run.courseid), preferences
        )
        course = await self.moodle.course_activity(
            run.courseid, int(self.clock().timestamp()) - 60
        )
        current = {str(student.userid) for student in course.enrolments}
        if not state["compute_metrics"]["students"].keys() <= current:
            raise GateError("student_scope_changed")
        policies = {}
        for row in rows:
            teacher = row.teacher_id
            if run.mode == Mode.SHADOW:
                if (
                    teacher != 0
                    or row.payload["to"] != self.settings.analytics_admin_email
                    or not {t["id"] for t in state["resolve_recipients"]["teachers"]}
                    <= teachers.keys()
                ):
                    raise GateError("shadow_scope_changed")
            else:
                if (
                    teacher not in teachers
                    or teachers[teacher].email != row.payload["to"]
                ):
                    raise GateError("teacher_scope_changed")
                preference = preferences.get(teacher)
                if preference and set(row.payload["alert_rules"]) & set(
                    preference.muted_rules
                ):
                    raise GateError("teacher_preferences_changed")
            policies[teacher] = recipients.delivery_policy(preferences.get(teacher))
        return policies

    async def deliver(self, run: AnalyticsRun, state: dict) -> dict:
        with postgres_lock(self.db, "analytics:delivery", defer=True):
            # A preflight failure may have removed pristine rows. Recreate with the same keys.
            outbox.enqueue(self.db, run.id, state["render"]["messages"], self.clock())
            self.db.commit()
            rows = list(
                self.db.scalars(
                    select(NotificationOutbox)
                    .where(NotificationOutbox.run_id == run.id)
                    .order_by(NotificationOutbox.teacher_id)
                )
            )

            async def check(pending):
                return await self._check_delivery(run, state, pending)

            await outbox.deliver(
                self.db,
                rows,
                self.channel,
                check,
                self.clock,
                retry_failed=self.retry_failed,
            )
        return {}

    async def record(self, run: AnalyticsRun, state: dict) -> dict:
        sent = list(
            self.db.scalars(
                select(NotificationOutbox).where(
                    NotificationOutbox.run_id == run.id,
                    NotificationOutbox.status == "sent",
                )
            )
        )
        if not sent:
            return {}
        if run.mode == Mode.LIVE:
            sent_at = {
                key: row.sent_at for row in sent for key in row.payload["alert_keys"]
            }
            for alert in state["resolve_recipients"]["alerts"]:
                key = alert["alert_key"]
                if key not in sent_at:
                    continue
                statement = insert(AlertHistory).values(
                    alert_key=key,
                    userid=int(alert["userid"]),
                    courseid=run.courseid,
                    rule_id=alert["rule_id"],
                    severity=alert["severity"],
                    metrics_used=alert["metrics_used"],
                    first_seen=sent_at[key],
                    last_notified=sent_at[key],
                )
                self.db.execute(
                    statement.on_conflict_do_update(
                        index_elements=[AlertHistory.alert_key],
                        set_={
                            name: getattr(statement.excluded, name)
                            for name in (
                                "severity",
                                "metrics_used",
                                "last_notified",
                            )
                        }
                        | {"status": "open"},
                        where=AlertHistory.last_notified
                        <= statement.excluded.last_notified,
                    )
                )
        generated = state["generate_report"]["source"]
        grounded = state["validate_grounding"]
        self.db.execute(
            insert(ReportArchive)
            .values(
                run_id=run.id,
                courseid=run.courseid,
                summary=grounded["report"]["class_summary"],
                report_json={
                    **grounded,
                    "class_metrics": generated["metrics"]["class"],
                },
            )
            .on_conflict_do_nothing()
        )
        return {"sent": len(sent)}

    def notify_admin(self, run: AnalyticsRun, step: str, error: str) -> None:
        email = self.settings.analytics_admin_email
        if not email or not valid_address(email):
            return
        summary = f"Quy trình {run.id} dừng ở bước {step}. Mã lỗi {error}."
        key = sha256(f"{run.id}|{step}|{error}".encode()).hexdigest()
        self.channel.send(
            key,
            {
                "to": email,
                "subject": "Quy trình thống kê cần kiểm tra",
                "text": summary,
                "html": f"<html lang='vi'><body><p>{summary}</p></body></html>",
            },
        )
