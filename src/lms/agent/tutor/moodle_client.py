"""Call the restricted Moodle service for Tutor data and notifications."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field, PositiveInt, field_validator

type ErrorCode = Literal["NOT_FOUND", "FORBIDDEN_SCOPE", "TIMEOUT", "INTERNAL"]


from lms.core.config import Settings
from lms.core.tracing import span


class MoodleError(Exception):
    def __init__(self, code: ErrorCode) -> None:
        self.code = code
        super().__init__(code)


class CourseBook(BaseModel):
    cmid: PositiveInt
    lesson_id: str


class Section(BaseModel):
    anchor: str
    title: str


class LessonContext(BaseModel):
    courseid: PositiveInt
    cmid: PositiveInt
    lesson_id: str
    title: str
    sections: list[Section]
    course_name: str
    module: str
    books: list[CourseBook]
    grade_level: Literal["6", "7", "8", "9"] | None = None
    finished_question_ids: list[str] = Field(default_factory=list)
    exam_active: bool = False


class AttemptDetail(BaseModel):
    attempt_state: Literal["inprogress", "overdue", "finished", "abandoned"]
    question_id: str
    question_type: str
    question_text: str
    choices: list[str] = Field(default_factory=list)
    student_response: str
    attempts_count: int
    kc_codes: list[str]
    correct_answer: str | None = None
    solution: str | None = None
    answer_leak: bool | None = None


class ReferenceSolution(BaseModel):
    solution: str | None


EscalationReason = Literal[
    "wellbeing_concern",
    "persistent_struggle",
    "content_error",
    "inappropriate_behavior",
]
EscalationUrgency = Literal["normal", "high"]
EscalationSource = Literal["guard", "tool"]


class TeacherNotification(BaseModel, strict=True):
    escalation_id: PositiveInt
    notified: bool
    retryat: int = 0

    @field_validator("notified", mode="before")
    @classmethod
    def accept_moodle_bool(cls, value: object) -> object:
        # Moodle serializes PARAM_BOOL as a JSON integer.
        return bool(value) if type(value) is int and value in (0, 1) else value


class MoodleClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        url: str,
        token: str,
        *,
        ws_url: str | None = None,
    ) -> None:
        self.http = http
        self.endpoint = (ws_url or url).rstrip("/") + "/webservice/rest/server.php"
        self.host = urlsplit(url).netloc
        self.token = token

    async def _call[Result: BaseModel](
        self, name: str, model: type[Result], **params: str | int
    ) -> Result:
        with span("moodle.ws", function=f"local_aitutor_{name}") as step:
            if not self.token:
                if step:
                    step.set(error_code="INTERNAL")
                raise MoodleError("INTERNAL")
            try:
                response = await self.http.post(
                    self.endpoint,
                    data={
                        "wstoken": self.token,
                        "wsfunction": f"local_aitutor_{name}",
                        "moodlewsrestformat": "json",
                        **params,
                    },
                    headers={"Host": self.host},
                    timeout=5.0,
                )
                if step:
                    step.set(http_status=response.status_code)
                response.raise_for_status()
                payload = response.json()
                if isinstance(payload, dict) and "exception" in payload:
                    match payload.get("errorcode"):
                        case "error_attempt_not_owned" | "error_tutor_scope":
                            raise MoodleError("FORBIDDEN_SCOPE")
                        case (
                            "error_lesson_not_found"
                            | "invalidrecord"
                            | "invalidparameter"
                        ):
                            raise MoodleError("NOT_FOUND")
                        case _:
                            raise MoodleError("INTERNAL")
                return model.model_validate(payload)
            except MoodleError as exc:
                if step:
                    step.set(error_code=exc.code)
                raise
            except httpx.TimeoutException as exc:
                if step:
                    step.set(error_code="TIMEOUT")
                raise MoodleError("TIMEOUT") from exc
            except (httpx.HTTPError, ValueError) as exc:
                if step:
                    step.set(error_code="INTERNAL")
                raise MoodleError("INTERNAL") from exc

    async def lesson_context(self, cmid: int, userid: int) -> LessonContext:
        return await self._call(
            "get_lesson_context", LessonContext, cmid=cmid, userid=userid
        )

    async def attempt_detail(
        self,
        attempt_id: int,
        slot: int,
        userid: int,
        cmid: int,
        *,
        candidate: str | None = None,
    ) -> AttemptDetail:
        params = {} if candidate is None else {"candidate": candidate}
        return await self._call(
            "get_attempt_detail",
            AttemptDetail,
            attemptid=attempt_id,
            slot=slot,
            userid=userid,
            cmid=cmid,
            **params,
        )

    async def reference_solution(
        self, attempt_id: int, slot: int, userid: int, cmid: int
    ) -> str | None:
        result = await self._call(
            "get_reference_solution",
            ReferenceSolution,
            attemptid=attempt_id,
            slot=slot,
            userid=userid,
            cmid=cmid,
        )
        return result.solution

    async def notify_teachers(
        self,
        *,
        courseid: int,
        userid: int,
        cmid: int,
        reason: EscalationReason,
        urgency: EscalationUrgency,
        summary: str,
        excerpt: str,
        requestid: str,
        occurredat: int,
        source: EscalationSource = "tool",
    ) -> TeacherNotification:
        return await self._call(
            "notify_teachers",
            TeacherNotification,
            courseid=courseid,
            userid=userid,
            cmid=cmid,
            reason=reason,
            urgency=urgency,
            summary=summary,
            excerpt=excerpt,
            requestid=requestid,
            occurredat=occurredat,
            source=source,
        )


@asynccontextmanager
async def open_moodle(settings: Settings) -> AsyncIterator[MoodleClient]:
    async with httpx.AsyncClient() as http:
        token = settings.moodle_ws_token
        yield MoodleClient(
            http,
            settings.moodle_url,
            token.get_secret_value() if token else "",
            ws_url=settings.moodle_ws_url,
        )
