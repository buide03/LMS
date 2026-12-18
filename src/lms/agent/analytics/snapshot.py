"""Read scoped Moodle activity and structured Tutor measurements."""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, NonNegativeInt, PositiveInt, RootModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from lms.agent.analytics.domain import VIETNAM, GateError, midnight
from lms.agent.analytics.models import AnalyticsRun
from lms.agent.memory.models import KcMastery, StudentMemory, TutorSession
from lms.agent.tutor.moodle_client import MoodleClient
from lms.core.models import AgentTrace


class Enrolment(BaseModel):
    userid: PositiveInt
    fullname: str
    enrolled_at: NonNegativeInt
    last_access: NonNegativeInt


class Module(BaseModel):
    cmid: PositiveInt
    kind: Literal["book", "quiz"]
    lesson_id: str | None
    chapter_ids: list[PositiveInt]
    completion_enabled: bool


class Activity(BaseModel):
    userid: PositiveInt
    cmid: PositiveInt
    at: NonNegativeInt


class Grade(BaseModel):
    questionid: PositiveInt
    fraction: float
    kc_codes: list[str]


class Attempt(Activity):
    id: PositiveInt
    finished: bool
    questions: list[Grade]


class BookView(Activity):
    chapter_id: PositiveInt | None


class Completion(Activity):
    state: Literal[0, 1, 2, 3]


class CourseActivity(BaseModel):
    courseid: PositiveInt
    since: NonNegativeInt
    observed_at: PositiveInt
    latest_log_at: NonNegativeInt
    enrolled_count: NonNegativeInt
    enrolments: list[Enrolment]
    modules: list[Module]
    quiz_attempts: list[Attempt]
    book_views: list[BookView]
    completions: list[Completion]


class Teacher(BaseModel):
    userid: PositiveInt
    email: str
    roles: list[str]
    fullname: str = ""


class Teachers(RootModel[list[Teacher]]):
    pass


class AnalyticsMoodle(MoodleClient):
    async def course_activity(self, course: int, since: int) -> CourseActivity:
        activity = await self._call(
            "get_course_activity", CourseActivity, courseid=course, since=since
        )
        if (activity.courseid, activity.since) != (course, since):
            raise GateError("moodle_scope")
        return activity

    async def teachers(self, course: int) -> list[Teacher]:
        return (
            await self._call("get_enrolled_teachers", Teachers, courseid=course)
        ).root


def window(run: AnalyticsRun) -> tuple[datetime, datetime]:
    end = min(run.started_at, midnight(run.run_date + timedelta(days=1)))
    return midnight(run.run_date - timedelta(days=max(14, run.days) - 1)), end


def _rows(db: Session, columns, *where) -> list[dict]:
    return [dict(row) for row in db.execute(select(*columns).where(*where)).mappings()]


def read_tutor(db: Session, course: int, start: datetime, end: datetime) -> dict:
    """Fetch only the columns used by analytics, never chat, evidence, or summaries."""
    trace = AgentTrace
    sessions = TutorSession
    memory = StudentMemory
    mastery = KcMastery
    daily = db.execute(
        text(
            "SELECT userid, day, turns, answer_seeking_blocked, answer_requests "
            "FROM aitutor.v_student_tutor_daily "
            "WHERE courseid = :course AND day >= :first AND day <= :last"
        ),
        {
            "course": course,
            "first": start.date(),
            "last": end.astimezone(VIETNAM).date(),
        },
    ).mappings()
    return {
        "daily": [{**row, "day": row["day"].isoformat()} for row in daily],
        "traces": _rows(
            db,
            [
                trace.userid,
                trace.session_id,
                trace.started_at,
                trace.ended_at,
                trace.cmid,
                trace.kc_codes,
                trace.hint_level,
                trace.answer_seeking_blocked,
                trace.intent,
                trace.attempt_state,
                trace.escalated,
                trace.status,
            ],
            trace.agent == "tutor",
            trace.courseid == course,
            trace.userid.is_not(None),
            trace.started_at >= start,
            trace.started_at < end,
        ),
        "sessions": _rows(
            db,
            [
                sessions.userid,
                sessions.session_id,
                sessions.ended_at,
                sessions.topics,
                sessions.needs_teacher_attention,
            ],
            sessions.courseid == course,
            sessions.ended_at >= start,
            sessions.ended_at < end,
        ),
        "misconceptions": _rows(
            db,
            [
                memory.userid,
                memory.kc_code,
                memory.content,
                memory.created_at,
                memory.last_seen_at,
            ],
            memory.courseid == course,
            memory.type == "misconception",
            memory.status == "open",
            memory.created_at < end,
            (memory.expires_at.is_(None) | (memory.expires_at > end)),
        ),
        "mastery": _rows(
            db,
            [mastery.userid, mastery.kc_code, mastery.p_mastery],
            mastery.courseid == course,
            mastery.last_attempt_at < end,
        ),
    }


def validate_quality(snap: dict, expected_course: int, *, checked_at: datetime) -> None:
    """Reject stale sources, inconsistent scope, and unexpected missing enrolments."""
    moodle = snap["moodle"]
    observed, watermark = moodle["observed_at"], moodle["latest_log_at"]
    if not (
        0 <= observed - watermark < 7200
        and abs(checked_at.timestamp() - observed) <= 120
    ):
        raise GateError("stale_moodle_log")
    students = {e["userid"] for e in moodle["enrolments"]}
    total = moodle["enrolled_count"]
    if (
        moodle["courseid"] != expected_course
        or len(students) != len(moodle["enrolments"])
        or not 0 <= total - len(students) <= total * 0.05
    ):
        raise GateError("enrolment_coverage")
    modules = {m["cmid"]: m for m in moodle["modules"]}
    if len(modules) != len(moodle["modules"]):
        raise GateError("duplicate_module")
    attempts = moodle["quiz_attempts"]
    if len({row["id"] for row in attempts}) != len(attempts):
        raise GateError("duplicate_attempt")
    if any(
        max(enrolment["enrolled_at"], enrolment["last_access"]) > observed + 120
        for enrolment in moodle["enrolments"]
    ):
        raise GateError("activity_timestamp")
    for source, kind in (
        ("quiz_attempts", "quiz"),
        ("book_views", "book"),
        ("completions", None),
    ):
        for event in moodle[source]:
            module = modules.get(event["cmid"])
            if (
                event["userid"] not in students
                or not module
                or (kind and module["kind"] != kind)
            ):
                raise GateError("orphan_activity")
            if event["at"] > observed + 120 or (
                source != "completions" and event["at"] < moodle["since"]
            ):
                raise GateError("activity_timestamp")
