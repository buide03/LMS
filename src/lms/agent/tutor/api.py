"""Expose Moodle Tutor chat as widget-compatible server-sent events."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from time import monotonic
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from lms.agent.tutor.auth import (
    Claims,
    InvalidToken,
    RedisReplayStore,
    ReplayStore,
    authenticate,
)
from lms.agent.tutor.context_builder import ChatRequest, build_context
from lms.agent.tutor.harness import run_turn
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


def get_replay_store() -> ReplayStore:
    from lms.agent.main import get_redis

    return RedisReplayStore(get_redis())


def _sse(event: str, payload: object) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _router() -> APIRouter:
    router = APIRouter()
    sessions: dict[tuple[int, int, int, str], ChatSession] = {}

    async def events(
        request: ChatRequest, claims: Claims, settings: Settings, moodle: MoodleClient
    ) -> AsyncIterator[str]:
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
        try:
            async with session.lock:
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
                    frozenset(
                        (book.cmid, book.lesson_id) for book in context.lesson.books
                    ),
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
                tools = TutorTools(moodle, settings.tutor_lesson_pack_dir, context)
                result = await run_turn(tools, session.messages, session.provider)
                session.messages = result.messages
                session.provider = result.provider
                session.system_prompt = context.system[0]
                session.turns += 1
                for fragment in result.fragments:
                    yield _sse("delta", fragment)
                yield _sse("done", {})
        except MoodleError as exc:
            logger.info("tutor_chat_failed code=%s", exc.code)
            yield _sse(
                "error",
                {
                    "message": "Tạm thời không lấy được dữ liệu bài học hoặc lượt làm bài."
                },
            )
        except (LLMError, OSError) as exc:
            logger.warning("tutor_chat_failed type=%s", type(exc).__name__)
            yield _sse(
                "error", {"message": "Tạm thời không thể trả lời. Bạn thử lại nhé."}
            )
        finally:
            session.last_active = monotonic()
            session.users -= 1

    @router.post("/tutor/chat")
    async def chat(
        request: ChatRequest,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        settings: Annotated[Settings, Depends(get_settings)],
        replay: Annotated[ReplayStore, Depends(get_replay_store)],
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
        return StreamingResponse(
            events(request, claims, settings, moodle),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    return router


router = _router()
