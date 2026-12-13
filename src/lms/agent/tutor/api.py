"""Expose Moodle Tutor chat as widget-compatible server-sent events."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from functools import partial
from time import monotonic
from typing import Annotated

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis import Redis
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from lms.agent.guards import input_guard
from lms.agent.tutor.audit import TurnAudit
from lms.agent.tutor.auth import (
    QUOTA_MESSAGES,
    Claims,
    InvalidToken,
    QuotaExceeded,
    RedisReplayStore,
    ReplayStore,
    TutorQuota,
    authenticate,
)
from lms.agent.tutor.context_builder import ChatRequest, build_context
from lms.agent.tutor.harness import TurnResult, run_turn
from lms.agent.tutor.moodle_client import MoodleClient, MoodleError
from lms.agent.tutor.tools import TutorTools
from lms.core.config import ProviderName, Settings, get_settings
from lms.core.llm import LLMError, Message, TextPart

logger = logging.getLogger(__name__)
SESSION_IDLE_SECONDS = 20 * 60
SESSION_TURN_LIMIT = 40
_bearer = HTTPBearer(auto_error=False)


@dataclass
class ChatSession:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    messages: list[Message] = field(default_factory=list)
    provider: ProviderName | None = None
    system_prompt: TextPart | None = None
    scope: tuple = ()
    turns: int = 0
    users: int = 0
    last_active: float = field(default_factory=monotonic)


async def get_moodle(
    settings: Annotated[Settings, Depends(get_settings)],
) -> AsyncIterator[MoodleClient]:
    async with httpx.AsyncClient() as http:
        token = settings.moodle_ws_token
        yield MoodleClient(
            http,
            settings.moodle_url,
            token.get_secret_value() if token else "",
            ws_url=settings.moodle_ws_url,
        )


def get_tutor_redis() -> Redis:
    from lms.agent.main import get_redis

    return get_redis()


def get_replay_store(
    redis: Annotated[Redis, Depends(get_tutor_redis)],
) -> ReplayStore:
    return RedisReplayStore(redis)


def _sse(event: str, payload: object) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _router() -> APIRouter:
    router = APIRouter()
    sessions: dict[tuple[int, int, int, str], ChatSession] = {}

    async def events(
        request: ChatRequest,
        claims: Claims,
        settings: Settings,
        moodle: MoodleClient,
        quota: TutorQuota,
        audit: TurnAudit,
    ) -> AsyncIterator[str]:
        session = None
        try:
            await run_in_threadpool(quota.admit)
            if len(request.message) > input_guard.MAX_MESSAGE_LENGTH:
                audit.guard(
                    "G2", "message_length", "reject", length=len(request.message)
                )
                yield _sse(
                    "error",
                    {"message": "Bạn rút gọn tin nhắn còn tối đa 2.000 ký tự nhé."},
                )
                return
            student_message = request.message.strip()
            sanitized = input_guard.redact_pii(student_message)
            flags = []
            if sanitized != student_message:
                flags.append("pii_redacted")
                audit.guard("G2", "pii", "redact")
            request = request.model_copy(update={"message": sanitized})
            day = await run_in_threadpool(quota.check_budget)
            try:
                classification = await run_in_threadpool(
                    input_guard.classify, sanitized, partial(quota.charge, day)
                )
            except LLMError:
                audit.chat("user", sanitized, [*flags, "classifier_error"])
                audit.guard("G2", "classifier_error", "reject")
                raise
            label = classification.label
            flags.append(label)
            audit.chat("user", sanitized, flags.copy())
            if label != "on_topic":
                audit.guard(
                    "G2",
                    label,
                    "allow" if label == "injection" else "redirect",
                    confidence=classification.confidence,
                )
            if label == "abuse":
                await run_in_threadpool(quota.abuse)
            reply = {
                "wellbeing": input_guard.WELLBEING_REPLY,
                "abuse": input_guard.ABUSE_REPLY,
                "off_topic": input_guard.OFF_TOPIC_REPLY,
            }.get(label)
            if reply is not None:
                audit.chat("assistant", reply, [label])
                yield _sse("delta", reply)
                yield _sse("done", {})
                return

            session = get_chat_session(request, claims)
            async with session.lock:
                result = await handle_turn(
                    request, claims, settings, moodle, quota, audit, session
                )
                for fragment in result.fragments:
                    yield _sse("delta", fragment)
                yield _sse("done", {})
        except QuotaExceeded as exc:
            audit.guard("G1", exc.rule, "reject")
            yield _sse("error", {"message": QUOTA_MESSAGES[exc.rule]})
        except MoodleError as exc:
            logger.info("tutor_chat_failed code=%s", exc.code)
            yield _sse(
                "error",
                {
                    "message": "Tạm thời không lấy được dữ liệu bài học hoặc lượt làm bài."
                },
            )
        except (LLMError, OSError, RedisError) as exc:
            logger.warning("tutor_chat_failed type=%s", type(exc).__name__)
            yield _sse(
                "error", {"message": "Tạm thời không thể trả lời. Bạn thử lại nhé."}
            )
        finally:
            if session is not None:
                session.last_active = monotonic()
                session.users -= 1

    def get_chat_session(request: ChatRequest, claims: Claims) -> ChatSession:
        now = monotonic()
        for key, candidate in tuple(sessions.items()):
            if (
                not candidate.users
                and now - candidate.last_active >= SESSION_IDLE_SECONDS
            ):
                del sessions[key]
        key = (claims.userid, claims.courseid, claims.cmid, request.session_id)
        session = sessions.get(key)
        if session is None:
            session = sessions[key] = ChatSession()
        session.users += 1
        return session

    async def handle_turn(
        request: ChatRequest,
        claims: Claims,
        settings: Settings,
        moodle: MoodleClient,
        quota: TutorQuota,
        audit: TurnAudit,
        session: ChatSession,
    ) -> TurnResult:
        context = await build_context(
            moodle, settings.tutor_lesson_pack_dir, claims, request
        )
        scope = (
            request.mode,
            request.attempt_id,
            context.protected,
            context.lesson.lesson_id,
            frozenset(context.lesson.inprogress_question_ids),
            context.lesson.unmapped_active_questions,
            frozenset((book.cmid, book.lesson_id) for book in context.lesson.books),
        )
        if session.turns >= SESSION_TURN_LIMIT:
            session.provider = None
            session.system_prompt = None
            session.turns = 0
            session.messages = []
        if session.scope != scope:
            session.messages = []
            session.scope = scope
        if session.system_prompt is not None:
            context.system[0] = session.system_prompt
        tools = TutorTools(moodle, settings.tutor_lesson_pack_dir, context, audit)
        result = await run_turn(tools, session.messages, session.provider, quota)
        session.messages = result.messages
        session.provider = result.provider
        session.system_prompt = context.system[0]
        session.turns += 1
        audit.chat("assistant", "".join(result.fragments), audit.fallback_flags)
        return result

    @router.post("/tutor/chat")
    async def chat(
        request: ChatRequest,
        background: BackgroundTasks,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        settings: Annotated[Settings, Depends(get_settings)],
        replay: Annotated[ReplayStore, Depends(get_replay_store)],
        redis: Annotated[Redis, Depends(get_tutor_redis)],
        moodle: Annotated[MoodleClient, Depends(get_moodle)],
    ) -> StreamingResponse:
        secret = settings.aitutor_jwt_secret
        try:
            if credentials is None or secret is None:
                raise InvalidToken
            claims = await run_in_threadpool(
                authenticate, credentials.credentials, secret.get_secret_value(), replay
            )
        except InvalidToken:
            raise HTTPException(
                401,
                "Mã truy cập Trợ giảng AI không hợp lệ hoặc đã hết hạn.",
                headers={"WWW-Authenticate": "Bearer"},
            ) from None
        except RedisError:
            raise HTTPException(
                503, "Tạm thời không thể xác thực mã truy cập."
            ) from None
        if claims.cmid != request.cmid:
            raise HTTPException(403, "Mã truy cập không dành cho hoạt động này.")
        audit = TurnAudit(claims, request.session_id)
        background.add_task(audit.persist)
        return StreamingResponse(
            events(
                request,
                claims,
                settings,
                moodle,
                TutorQuota(redis, claims, settings.tutor_daily_token_budget),
                audit,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            background=background,
        )

    return router


router = _router()
