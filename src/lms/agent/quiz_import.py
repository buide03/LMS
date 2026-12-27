"""Authenticated internal endpoint for teacher-uploaded worksheet/exam extraction."""

import binascii
import hmac
import re
from base64 import b64decode
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError
from starlette.concurrency import run_in_threadpool

from lms.agent.tutor.audit import TurnAudit
from lms.content.teacher_upload import (
    CourseKcOption,
    TeacherUploadError,
    extract_quiz_draft,
)
from lms.core.config import Settings, get_settings
from lms.core.llm.errors import LLMError, LLMRefusal
from lms.core.tracing import sample_trace, span, trace_context

router = APIRouter()
_SIGNATURE_CONTEXT = b"aitutor:quiz_extract:v1\n"
_MAX_BODY = 24 * 1024 * 1024
_MAX_CLOCK_SKEW_S = 300


class QuizExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    courseid: PositiveInt
    userid: PositiveInt
    timestamp: PositiveInt
    filename: str | None = None
    file_b64: str | None = None
    pasted_text: str | None = None
    teacher_note: str | None = None
    course_kcs: list[CourseKcOption] = Field(default_factory=list)


def sign_payload(body: bytes, secret: str) -> str:
    """Return the hex HMAC-SHA256 signature for a quiz extraction request body."""
    return hmac.digest(secret.encode(), _SIGNATURE_CONTEXT + body, "sha256").hex()


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    return hmac.compare_digest(sign_payload(body, secret), signature)


def _run_extract(payload: QuizExtractRequest, audit: TurnAudit) -> dict:
    raw_bytes: bytes | None = None
    if payload.file_b64:
        with span("teacher_upload.decode_file"):
            try:
                raw_bytes = b64decode(payload.file_b64, validate=True)
            except binascii.Error as exc:
                raise TeacherUploadError("Dữ liệu tệp tải lên bị lỗi mã hoá.") from exc

    def capture(text: str) -> None:
        audit.payload("prompt", {"text": text})

    draft = extract_quiz_draft(
        filename=payload.filename,
        file_bytes=raw_bytes,
        pasted_text=payload.pasted_text,
        teacher_note=payload.teacher_note,
        course_kcs=payload.course_kcs,
        ref=f"quiz_upload:course:{payload.courseid}",
        capture_text=capture if audit.capture_content else None,
    )
    return {
        "courseid": payload.courseid,
        "suggested_title": draft.suggested_title,
        "questions": [q.model_dump() for q in draft.questions],
    }


@router.post("/quiz/extract")
async def quiz_extract(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    signature: Annotated[str, Header(alias="X-AITutor-Signature")] = "",
) -> dict:
    with trace_context():
        trace = sample_trace(
            "teacher_upload",
            enabled=settings.trace_enabled,
            sample_rate=settings.trace_sample_rate,
        )
        audit = TurnAudit(
            None, "", trace, capture_content=settings.trace_capture_content
        )
        try:
            return await _authenticated_extract(request, settings, signature, audit)
        except BaseException as exc:
            if trace and trace.status == "ok":
                trace.fail(exc)
            raise
        finally:
            if trace:
                await run_in_threadpool(audit.persist)


async def _authenticated_extract(
    request: Request, settings: Settings, signature: str, audit: TurnAudit
) -> dict:
    secret = settings.aitutor_jwt_secret
    if not secret or not signature:
        raise HTTPException(401, "Chữ ký xác thực tạo đề không hợp lệ.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_BODY:
            raise HTTPException(
                413, "Tệp tải lên vượt quá kích thước cho phép (15 MB)."
            )
        body.extend(chunk)
    encoded = bytes(body)
    if not verify_signature(encoded, signature, secret.get_secret_value()):
        raise HTTPException(401, "Chữ ký xác thực tạo đề không hợp lệ.")
    try:
        payload = QuizExtractRequest.model_validate_json(encoded)
    except ValidationError:
        raise HTTPException(
            422, "Tham số yêu cầu trích xuất đề không hợp lệ."
        ) from None

    now = datetime.now(UTC)
    if abs(int(now.timestamp()) - payload.timestamp) > _MAX_CLOCK_SKEW_S:
        raise HTTPException(401, "Yêu cầu trích xuất đề đã hết hạn.")

    trace = audit.trace
    if trace:
        trace.fields.update(courseid=payload.courseid, userid=payload.userid)
    try:
        return await run_in_threadpool(_run_extract, payload, audit)
    except TeacherUploadError as exc:
        if trace:
            trace.fail(exc)
        raise HTTPException(400, str(exc)) from None
    except LLMRefusal as exc:
        if trace:
            trace.fail(exc, status="refused")
        raise HTTPException(
            422,
            "AI từ chối xử lý nội dung này vì lý do an toàn. Hãy kiểm tra lại tệp đề bài.",
        ) from None
    except LLMError as exc:
        if trace:
            trace.fail(exc)
        raise HTTPException(
            502,
            "Dịch vụ AI tạm thời bận hoặc quá thời gian xử lý. Vui lòng thử lại sau ít phút.",
        ) from None
