"""Receive authenticated Moodle quiz outcomes."""

import hmac
import re
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from lms.agent.memory.mastery import QuizAttempt, record_attempt
from lms.core.config import Settings, get_settings
from lms.core.db import get_session

router = APIRouter()
_SIGNATURE_CONTEXT = b"aitutor:quiz_attempt:v1\n"
_MAX_BODY = 512_000


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    expected = hmac.digest(secret.encode(), _SIGNATURE_CONTEXT + body, "sha256").hex()
    return hmac.compare_digest(expected, signature)


def _record(event: QuizAttempt) -> bool:
    with get_session() as db, db.begin():
        return record_attempt(db, event)


@router.post("/events/quiz_attempt")
async def quiz_attempt(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    signature: Annotated[str, Header(alias="X-AITutor-Signature")] = "",
) -> dict:
    secret = settings.aitutor_jwt_secret
    if not secret or not signature:
        raise HTTPException(401, "Chữ ký sự kiện không hợp lệ.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_BODY:
            raise HTTPException(413, "Sự kiện vượt quá kích thước cho phép.")
        body.extend(chunk)
    encoded = bytes(body)
    if not verify_signature(encoded, signature, secret.get_secret_value()):
        raise HTTPException(401, "Chữ ký sự kiện không hợp lệ.")
    try:
        event = QuizAttempt.model_validate_json(encoded)
    except ValidationError:
        raise HTTPException(422, "Dữ liệu lượt làm bài không hợp lệ.") from None
    try:
        updated = await run_in_threadpool(_record, event)
    except SQLAlchemyError:
        raise HTTPException(
            503, "Tạm thời không lưu được kết quả lượt làm bài."
        ) from None
    return {"updated": updated}
