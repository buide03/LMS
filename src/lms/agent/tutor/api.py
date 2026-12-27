"""Expose Moodle Tutor chat as widget-compatible server-sent events."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from functools import partial
from time import monotonic
from typing import Annotated
from uuid import uuid4

from anyio import CancelScope
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.types import Message as ASGIMessage
from starlette.types import Receive, Scope, Send

from lms.agent.guards import input_guard
from lms.agent.memory.writer import (
    SESSION_IDLE_SECONDS,
    SESSION_TURN_LIMIT,
    flush_sessions,
    write_session,
)
from lms.agent.tutor import quality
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
from lms.agent.tutor.feedback import FeedbackRequest, save_feedback
from lms.agent.tutor.harness import HintProgress, TurnResult, guard_turn_input, run_turn
from lms.agent.tutor.moodle_client import (
    AttemptDetail,
    LessonContext,
    MoodleClient,
    MoodleError,
    open_moodle,
)
from lms.agent.tutor.tools import TutorTools
from lms.core import tracing
from lms.core.config import ProviderName, Settings, get_settings
from lms.core.llm import LLMError, Message, TextPart

logger = logging.getLogger(__name__)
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
    key: str = field(default_factory=lambda: uuid4().hex)
    audit_id: str | None = None
    pending_audit: asyncio.Event | None = None


@dataclass
class TurnLease:
    session: ChatSession | None = None
    persisted: asyncio.Event | None = None
    released: bool = False
    judge_evidence: quality.JudgeEvidence | None = None

    def sample_reply(
        self,
        audit: TurnAudit,
        rate: float,
        request: ChatRequest,
        reply: str,
        attempt: AttemptDetail | None,
        *,
        wellbeing: bool = False,
    ) -> None:
        trace = audit.trace
        if trace is None or not rate or not quality.sampled(trace.trace_id, rate):
            return
        self.judge_evidence = quality.JudgeEvidence(
            request.mode,
            request.mode == "exercise" and audit.protect_content,
            "[wellbeing]" if wellbeing else request.message,
            reply,
            audit.teacher_alert_sent,
            question=attempt.question_text if attempt else None,
            choices=tuple(attempt.choices) if attempt else (),
            attempt_state=attempt.attempt_state if attempt else None,
            wellbeing=wellbeing,
        )

    async def persist(self, audit: TurnAudit) -> bool:
        if self.released:
            return False
        try:
            with CancelScope(shield=True):
                return await run_in_threadpool(audit.persist)
        finally:
            self.released = True
            if self.persisted is not None:
                self.persisted.set()
            if self.session is not None:
                self.session.last_active = monotonic()
                self.session.users -= 1

    async def submit_judge(self, audit: TurnAudit) -> None:
        if audit.trace is not None and self.judge_evidence is not None:
            quality.submit(audit.trace, self.judge_evidence)
            self.judge_evidence = None


_sessions: dict[tuple[int, int, int, str], ChatSession] = {}


def _prune_idle_sessions() -> None:
    now = monotonic()
    for key, session in tuple(_sessions.items()):
        if not session.users and now - session.last_active >= SESSION_IDLE_SECONDS:
            del _sessions[key]


def active_session_ids() -> set[str]:
    _prune_idle_sessions()
    return {
        session.audit_id
        for session in _sessions.values()
        if session.users and session.audit_id is not None
    }


async def _finish_previous(
    settings: Settings, claims: Claims, previous: str | None
) -> None:
    try:
        if previous:
            await run_in_threadpool(
                write_session, previous, settings.tutor_lesson_pack_dir
            )
        else:
            await run_in_threadpool(
                flush_sessions,
                settings.tutor_lesson_pack_dir,
                scope=(claims.userid, claims.courseid),
                limit=3,
                active=active_session_ids(),
            )
    except SQLAlchemyError as exc:
        logger.warning("memory_before_turn_failed type=%s", type(exc).__name__)


async def get_moodle(
    settings: Annotated[Settings, Depends(get_settings)],
) -> AsyncIterator[MoodleClient]:
    async with open_moodle(settings) as moodle:
        yield moodle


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
        persist: Callable[[], Awaitable[bool]] | None = None,
    ):
        self._stream = _with_heartbeat(events)
        self.trace = trace
        self._persist = persist
        headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        if trace and trace.collect_spans:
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
        except (ClientDisconnect, asyncio.CancelledError) as exc:
            # ASGI can bypass background tasks on disconnect or task cancellation.
            if self.background is not None:
                with CancelScope(shield=True):
                    await self.background()
            if isinstance(exc, asyncio.CancelledError):
                raise
        except Exception:
            if self.background is not None:
                with CancelScope(shield=True):
                    await self.background()
            raise

    async def stream_response(self, send: Send) -> None:
        trace = self.trace
        if trace is None:
            async with aclosing(self._stream):
                await super().stream_response(send)
            return

        deltas = heartbeats = 0
        disconnected = False
        completion: list[ASGIMessage] = []

        async def tracked_send(message: ASGIMessage) -> None:
            nonlocal deltas, heartbeats
            body = message.get("body", b"")
            if completion or (
                self._persist
                and trace.collect_spans
                and trace.status != "fallback"
                and body.startswith(b"event: done\n")
            ):
                completion.append(message)
                return
            await send(message)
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

        # Feedback can arrive as soon as done does. Commit the trace before sending it.
        if completion and self._persist:
            if not await self._persist():
                completion[0]["body"] = _sse(
                    "done",
                    {"trace_id": str(trace.trace_id), "feedback_available": False},
                ).encode()
            for message in completion:
                await send(message)


def rejected(
    status_code: int,
    detail: str,
    trace: tracing.Trace | None,
    background: BackgroundTasks,
    *,
    headers: dict[str, str] | None = None,
    code: str | None = None,
    audit: TurnAudit | None = None,
) -> Response:
    if trace is None and code is None:
        raise HTTPException(status_code, detail, headers=headers)
    if trace is not None:
        if trace.status == "ok":
            trace.status = "blocked"
        trace.finish()
        headers = {**(headers or {}), "X-Trace-Id": str(trace.trace_id)}
        audit = audit or TurnAudit(None, "", trace)
    if audit is not None:
        background.add_task(audit.persist)
    return JSONResponse(
        {"detail": detail, **({"code": code} if code is not None else {})},
        status_code=status_code,
        background=background,
        headers=headers,
    )


def _router() -> APIRouter:
    router = APIRouter()

    async def events(
        request: ChatRequest,
        claims: Claims,
        settings: Settings,
        moodle: MoodleClient,
        lesson: LessonContext,
        quota: TutorQuota,
        audit: TurnAudit,
        lease: TurnLease,
    ) -> AsyncGenerator[str, None]:
        trace = audit.trace
        done = (
            {"trace_id": str(trace.trace_id)} if trace and trace.collect_spans else {}
        )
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
            session = lease.session = get_chat_session(request, claims)
            async with session.lock:
                if session.pending_audit is not None:
                    await session.pending_audit.wait()
                lease.persisted = session.pending_audit = asyncio.Event()
                previous = None
                if session.turns >= SESSION_TURN_LIMIT:
                    previous = session.audit_id
                    session.key = uuid4().hex
                    session.provider = None
                    session.system_prompt = None
                    session.turns = 0
                    session.messages = []
                    session.hints_by_slot.clear()
                if settings.tutor_memory_enabled:
                    audit.bind_session(session.key, memory=True)
                    session.audit_id = audit.session_id
                if trace:
                    trace.fields["turn_no"] = session.turns + 1
                session.turns += 1

                request, guarded = await guard_turn_input(
                    request, quota, audit, lesson=lesson, moodle=moodle, claims=claims
                )
                if guarded is not None:
                    if guarded.wellbeing:
                        lease.sample_reply(
                            audit,
                            settings.tutor_online_judge_rate,
                            request,
                            guarded.text,
                            guarded.attempt,
                            wellbeing=True,
                        )
                    yield _sse("delta", guarded.text)
                    yield _sse("done", done)
                    return

                if settings.tutor_memory_enabled and (previous or not session.messages):
                    await _finish_previous(settings, claims, previous)
                result, attempt = await handle_turn(
                    request, claims, settings, moodle, lesson, quota, audit, session
                )
                lease.sample_reply(
                    audit,
                    settings.tutor_online_judge_rate,
                    request,
                    "".join(result.fragments),
                    attempt,
                )
                for fragment in result.fragments:
                    yield _sse("delta", fragment)
                if done and trace and trace.status == "fallback":
                    done["feedback_available"] = False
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

    def get_chat_session(request: ChatRequest, claims: Claims) -> ChatSession:
        _prune_idle_sessions()
        key = (claims.userid, claims.courseid, claims.cmid, request.session_id)
        session = _sessions.get(key)
        if session is None:
            session = _sessions[key] = ChatSession()
        session.users += 1
        return session

    async def handle_turn(
        request: ChatRequest,
        claims: Claims,
        settings: Settings,
        moodle: MoodleClient,
        lesson: LessonContext,
        quota: TutorQuota,
        audit: TurnAudit,
        session: ChatSession,
    ) -> tuple[TurnResult, AttemptDetail | None]:
        context = await build_context(
            moodle,
            settings.tutor_lesson_pack_dir,
            claims,
            request,
            include_profile=settings.tutor_memory_enabled and not session.messages,
            include_memory_prompt=settings.tutor_memory_prompt == "on",
            include_empty_profile=settings.tutor_profile_empty_block == "on",
            lesson=lesson,
        )
        scope = (
            request.mode,
            request.attempt_id,
            context.protected,
            context.lesson.lesson_id,
            frozenset(context.lesson.finished_question_ids),
            frozenset((book.cmid, book.lesson_id) for book in context.lesson.books),
        )
        if session.scope != scope:
            session.messages = []
            session.hints_by_slot.clear()
            session.scope = scope
        if audit.trace and settings.tutor_memory_enabled:
            audit.trace.fields["lesson_id"] = context.lesson.lesson_id
        if session.system_prompt is not None:
            context.system[0] = session.system_prompt
        tools = TutorTools(
            moodle,
            settings.tutor_lesson_pack_dir,
            context,
            audit,
            memory_enabled=(
                settings.tutor_memory_enabled and settings.tutor_memory_tools == "on"
            ),
        )
        slot = context.slot
        previous_hint = session.hints_by_slot.get(slot) if slot is not None else None
        result = await run_turn(
            tools,
            session.messages,
            session.provider,
            quota,
            previous_hint,
            current_section_min_score=settings.reading_current_section_min_score,
        )
        if slot is not None:
            session.hints_by_slot[slot] = result.hint
        session.messages = result.messages
        session.provider = result.provider
        session.system_prompt = context.system[0]
        audit.chat("assistant", "".join(result.fragments), audit.fallback_flags)
        return result, context.attempt

    @router.post("/tutor/feedback")
    def feedback(
        request: FeedbackRequest,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        settings: Annotated[Settings, Depends(get_settings)],
        replay: Annotated[ReplayStore, Depends(get_replay_store)],
    ) -> dict[str, bool]:
        secret = settings.aitutor_jwt_secret
        try:
            if credentials is None or secret is None:
                raise InvalidToken
            claims = authenticate(
                credentials.credentials, secret.get_secret_value(), replay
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
        try:
            saved = save_feedback(request, claims)
        except SQLAlchemyError as exc:
            logger.warning("tutor_feedback_write_failed type=%s", type(exc).__name__)
            raise HTTPException(503, "Tạm thời chưa lưu được góp ý.") from None
        if not saved:
            raise HTTPException(404, "Không tìm thấy câu trả lời.")
        return {"ok": True}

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

            try:
                lesson = await moodle.lesson_context(claims.cmid, claims.userid)
            except MoodleError as exc:
                if trace:
                    trace.fail(exc)
                return rejected(
                    503,
                    "Tạm thời không lấy được dữ liệu bài học hoặc lượt làm bài.",
                    trace,
                    background,
                )
            if (lesson.courseid, lesson.cmid) != (claims.courseid, claims.cmid):
                return rejected(
                    403, "Mã truy cập không dành cho hoạt động này.", trace, background
                )
            quota = TutorQuota(
                redis,
                claims,
                settings.tutor_daily_token_budget,
                cache_read_token_percent=settings.tutor_cache_read_token_percent,
            )
            if lesson.exam_active:
                audit = TurnAudit(
                    claims,
                    request.session_id,
                    trace,
                    capture_content=settings.trace_capture_content,
                )
                guarded = None
                if len(request.message) <= input_guard.MAX_MESSAGE_LENGTH:
                    try:
                        await run_in_threadpool(quota.admit)
                        request, guarded = await guard_turn_input(
                            request,
                            quota,
                            audit,
                            lesson=lesson,
                            moodle=moodle,
                            claims=claims,
                            wellbeing_only=True,
                        )
                    except (QuotaExceeded, LLMError, OSError, RedisError) as exc:
                        if trace:
                            trace.fail(exc, status="blocked")
                if guarded is not None:
                    reply = guarded.text
                    lease = TurnLease()
                    lease.sample_reply(
                        audit,
                        settings.tutor_online_judge_rate,
                        request,
                        reply,
                        guarded.attempt,
                        wellbeing=True,
                    )

                    async def wellbeing_events() -> AsyncGenerator[str, None]:
                        yield _sse("delta", reply)
                        yield _sse(
                            "done", {"trace_id": str(trace.trace_id)} if trace else {}
                        )

                    background.add_task(lease.persist, audit)
                    background.add_task(lease.submit_judge, audit)
                    return ChatStream(
                        wellbeing_events(),
                        background,
                        trace,
                        partial(lease.persist, audit),
                    )

                audit.guard("G1", "exam_active", "reject")
                return rejected(
                    403,
                    "Trợ giảng AI tạm khoá trong lúc bạn làm bài kiểm tra.",
                    trace,
                    background,
                    code="exam_active",
                    audit=audit,
                )

        if trace is None and settings.tutor_memory_enabled:
            trace = tracing.Trace("tutor", {"mode": request.mode}, collect_spans=False)
        audit = TurnAudit(
            claims,
            request.session_id,
            trace,
            capture_content=settings.trace_capture_content,
        )
        lease = TurnLease()
        background.add_task(lease.persist, audit)
        background.add_task(lease.submit_judge, audit)
        return ChatStream(
            events(
                request,
                claims,
                settings,
                moodle,
                lesson,
                quota,
                audit,
                lease,
            ),
            background,
            trace,
            partial(lease.persist, audit),
        )

    return router


router = _router()
