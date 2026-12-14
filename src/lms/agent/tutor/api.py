"""Expose Moodle Tutor chat as widget-compatible server-sent events."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from time import monotonic
from typing import Annotated

import httpx
from anyio import CancelScope
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis import Redis
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.types import Message as ASGIMessage
from starlette.types import Receive, Scope, Send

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
from lms.agent.tutor.harness import HintProgress, TurnResult, guard_turn_input, run_turn
from lms.agent.tutor.moodle_client import MoodleClient, MoodleError
from lms.agent.tutor.tools import TutorTools
from lms.core import tracing
from lms.core.config import ProviderName, Settings, get_settings
from lms.core.llm import LLMError, Message, TextPart

logger = logging.getLogger(__name__)
SESSION_IDLE_SECONDS = 20 * 60
SESSION_TURN_LIMIT = 40
HEARTBEAT_SECONDS = 15
_bearer = HTTPBearer(auto_error=False)


@dataclass
class ChatSession:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    messages: list[Message] = field(default_factory=list)
    provider: ProviderName | None = None
    system_prompt: TextPart | None = None
    hints_by_slot: dict[int, HintProgress] = field(default_factory=dict)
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


async def _with_heartbeat(
    events: AsyncGenerator[str, None],
) -> AsyncGenerator[str, None]:
    """Send idle comments while the current event is still being prepared."""
    pending = None
    try:
        while True:
            # Each event task inherits the response trace and the open stream span.
            pending = asyncio.ensure_future(anext(events, None))
            while True:
                done, _ = await asyncio.wait({pending}, timeout=HEARTBEAT_SECONDS)
                if done:
                    break
                yield ": ping\n\n"
            event = pending.result()
            pending = None
            if event is None:
                return
            yield event
    finally:
        with CancelScope(shield=True):
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await events.aclose()


class ChatStream(StreamingResponse):
    def __init__(
        self,
        events: AsyncGenerator[str, None],
        background: BackgroundTasks,
        trace: tracing.Trace | None = None,
    ):
        self._stream = _with_heartbeat(events)
        self.trace = trace
        headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        if trace:
            headers["X-Trace-Id"] = str(trace.trace_id)
        super().__init__(
            self._stream,
            media_type="text/event-stream",
            headers=headers,
            background=background,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        except ClientDisconnect:
            # ASGI 2.4 can report a disconnect via send and bypass background tasks.
            if self.background is not None:
                with CancelScope(shield=True):
                    await self.background()

    async def stream_response(self, send: Send) -> None:
        trace = self.trace
        if trace is None:
            async with aclosing(self._stream):
                await super().stream_response(send)
            return

        deltas = heartbeats = 0
        disconnected = False

        async def tracked_send(message: ASGIMessage) -> None:
            nonlocal deltas, heartbeats
            await send(message)
            body = message.get("body", b"")
            if not body:
                return
            if body.startswith(b":"):
                heartbeats += 1
            else:
                if trace.ttfb_ms is None:
                    trace.ttfb_ms = tracing.elapsed_ms(trace.started)
                deltas += int(body.startswith(b"event: delta\n"))

        with tracing.trace_context(trace), tracing.span("stream") as step:
            try:
                async with aclosing(self._stream):
                    await super().stream_response(tracked_send)
            except (asyncio.CancelledError, OSError) as exc:
                disconnected = True
                trace.fail(exc, status="client_disconnected")
                raise
            except Exception as exc:
                trace.fail(exc)
                raise
            finally:
                if step:
                    step.set(
                        ttfb_ms=trace.ttfb_ms,
                        deltas=deltas,
                        heartbeats=heartbeats,
                        client_disconnected=disconnected,
                    )
                trace.finish()


def rejected(
    status_code: int,
    detail: str,
    trace: tracing.Trace | None,
    background: BackgroundTasks,
    *,
    headers: dict[str, str] | None = None,
) -> Response:
    if trace is None:
        raise HTTPException(status_code, detail, headers=headers)
    if trace.status == "ok":
        trace.status = "blocked"
    trace.finish()
    background.add_task(TurnAudit(None, "", trace).persist)
    return JSONResponse(
        {"detail": detail},
        status_code=status_code,
        background=background,
        headers={**(headers or {}), "X-Trace-Id": str(trace.trace_id)},
    )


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
    ) -> AsyncGenerator[str, None]:
        session = None
        trace = audit.trace
        done = {"trace_id": str(trace.trace_id)} if trace else {}
        try:
            with tracing.span("quota", ok=False) as step:
                try:
                    await run_in_threadpool(quota.admit)
                except QuotaExceeded as exc:
                    if step:
                        step.set(reason_code=exc.rule)
                    raise
                if step:
                    step.set(ok=True)
            if len(request.message) > input_guard.MAX_MESSAGE_LENGTH:
                if trace:
                    trace.status = "blocked"
                with tracing.span("input_guard") as step:
                    if step:
                        step.status = "skipped"
                audit.guard(
                    "G2", "message_length", "reject", length=len(request.message)
                )
                yield _sse(
                    "error",
                    {"message": "Bạn rút gọn tin nhắn còn tối đa 2.000 ký tự nhé."},
                )
                return
            request, reply = await guard_turn_input(
                request, quota, audit, moodle=moodle, claims=claims
            )
            if reply is not None:
                yield _sse("delta", reply)
                yield _sse("done", done)
                return

            session = get_chat_session(request, claims)
            async with session.lock:
                result = await handle_turn(
                    request, claims, settings, moodle, quota, audit, session
                )
                for fragment in result.fragments:
                    yield _sse("delta", fragment)
                yield _sse("done", done)
        except QuotaExceeded as exc:
            if trace:
                trace.fail(exc, status="blocked")
            audit.guard("G1", exc.rule, "reject")
            yield _sse("error", {"message": QUOTA_MESSAGES[exc.rule]})
        except MoodleError as exc:
            if trace:
                trace.fail(exc)
            logger.info(
                "tutor_chat_failed trace_id=%s code=%s", audit.trace_id, exc.code
            )
            yield _sse(
                "error",
                {
                    "message": "Tạm thời không lấy được dữ liệu bài học hoặc lượt làm bài."
                },
            )
        except (LLMError, OSError, RedisError) as exc:
            if trace:
                trace.fail(exc)
            logger.warning(
                "tutor_chat_failed trace_id=%s type=%s",
                audit.trace_id,
                type(exc).__name__,
            )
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
            frozenset(context.lesson.finished_question_ids),
            frozenset((book.cmid, book.lesson_id) for book in context.lesson.books),
        )
        if session.turns >= SESSION_TURN_LIMIT:
            session.provider = None
            session.system_prompt = None
            session.turns = 0
            session.messages = []
            session.hints_by_slot.clear()
        if session.scope != scope:
            session.messages = []
            session.hints_by_slot.clear()
            session.scope = scope
        if audit.trace:
            audit.trace.fields["turn_no"] = session.turns + 1
        if session.system_prompt is not None:
            context.system[0] = session.system_prompt
        tools = TutorTools(moodle, settings.tutor_lesson_pack_dir, context, audit)
        slot = context.slot
        previous_hint = session.hints_by_slot.get(slot) if slot is not None else None
        result = await run_turn(
            tools, session.messages, session.provider, quota, previous_hint
        )
        if slot is not None:
            session.hints_by_slot[slot] = result.hint
        session.messages = result.messages
        session.provider = result.provider
        session.system_prompt = context.system[0]
        session.turns += 1
        audit.chat("assistant", "".join(result.fragments), audit.fallback_flags)
        return result

    @router.post("/tutor/chat")
    async def chat(
        request: ChatRequest,
        http_request: Request,
        background: BackgroundTasks,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        settings: Annotated[Settings, Depends(get_settings)],
        replay: Annotated[ReplayStore, Depends(get_replay_store)],
        redis: Annotated[Redis, Depends(get_tutor_redis)],
        moodle: Annotated[MoodleClient, Depends(get_moodle)],
    ) -> Response:
        with tracing.trace_context():
            trace = tracing.sample_trace(
                "tutor",
                enabled=settings.trace_enabled,
                sample_rate=settings.trace_sample_rate,
                mode=request.mode,
            )
            if getattr(http_request.app.state, "rag_warmup", "disabled") == "running":
                if trace:
                    trace.status = "warming_up"
                return rejected(
                    503,
                    "Trợ giảng AI đang khởi động. Bạn thử lại nhé.",
                    trace,
                    background,
                )

            try:
                with tracing.span("auth", ok=False) as step:
                    secret = settings.aitutor_jwt_secret
                    if credentials is None or secret is None:
                        if step:
                            step.set(reason_code="invalid_token")
                        raise InvalidToken
                    try:
                        claims = await run_in_threadpool(
                            authenticate,
                            credentials.credentials,
                            secret.get_secret_value(),
                            replay,
                        )
                    except (InvalidToken, RedisError) as exc:
                        if step:
                            step.set(reason_code=type(exc).__name__)
                        raise
                    if claims.cmid != request.cmid:
                        if step:
                            step.set(reason_code="forbidden_activity")
                            step.status = "error"
                        return rejected(
                            403,
                            "Mã truy cập không dành cho hoạt động này.",
                            trace,
                            background,
                        )
                    if step:
                        step.set(ok=True)
            except InvalidToken:
                return rejected(
                    401,
                    "Mã truy cập Trợ giảng AI không hợp lệ hoặc đã hết hạn.",
                    trace,
                    background,
                    headers={"WWW-Authenticate": "Bearer"},
                )
            except RedisError as exc:
                if trace:
                    trace.fail(exc)
                return rejected(
                    503,
                    "Tạm thời không thể xác thực mã truy cập.",
                    trace,
                    background,
                )

        audit = TurnAudit(claims, request.session_id, trace)
        background.add_task(audit.persist)
        return ChatStream(
            events(
                request,
                claims,
                settings,
                moodle,
                TutorQuota(redis, claims, settings.tutor_daily_token_budget),
                audit,
            ),
            background,
            trace,
        )

    return router


router = _router()
