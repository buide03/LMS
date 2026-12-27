import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from lms.agent.analytics.course_summary import router as course_summary_router
from lms.agent.memory.consolidator import consolidate_weekly
from lms.agent.memory.events import router as memory_events_router
from lms.agent.memory.writer import sweep_sessions
from lms.agent.monitor_api import router as monitor_router
from lms.agent.quiz_import import router as quiz_import_router
from lms.agent.rag.retrieve import warmup_models
from lms.agent.tutor.api import active_session_ids
from lms.agent.tutor.api import router as tutor_router
from lms.agent.tutor.escalation import sweep_escalations
from lms.agent.tutor.moodle_client import open_moodle
from lms.core.config import Settings, get_settings
from lms.core.db import get_engine

logger = logging.getLogger(__name__)


async def _warmup_rag(app: FastAPI) -> None:
    try:
        await run_in_threadpool(warmup_models)
    except Exception as exc:  # noqa: BLE001 - Model backend failures must leave the app available.
        logger.warning("rag_warmup_failed type=%s", type(exc).__name__)
        app.state.rag_warmup = "failed"
    else:
        app.state.rag_warmup = "ready"


async def _retry_escalations(settings: Settings) -> None:
    async with open_moodle(settings) as moodle:
        await sweep_escalations(moodle)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    tasks = []
    app.state.rag_warmup = "running" if settings.rag_warmup else "disabled"
    if settings.rag_warmup:
        tasks.append(asyncio.create_task(_warmup_rag(app)))
    if settings.tutor_memory_enabled:
        tasks.append(
            asyncio.create_task(
                sweep_sessions(settings.tutor_lesson_pack_dir, active_session_ids)
            )
        )
        tasks.append(asyncio.create_task(consolidate_weekly()))
    if settings.tutor_escalation_retry_enabled:
        tasks.append(asyncio.create_task(_retry_escalations(settings)))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(lifespan=lifespan)
_moodle_url = urlsplit(get_settings().moodle_url)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[f"{_moodle_url.scheme}://{_moodle_url.netloc}"],
    allow_methods=["POST"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["X-Trace-Id"],
)
app.include_router(tutor_router)
app.include_router(memory_events_router)
app.include_router(course_summary_router)
app.include_router(quiz_import_router)
app.include_router(monitor_router)


@lru_cache
def get_redis() -> Redis:
    return Redis.from_url(
        get_settings().redis_url,
        socket_connect_timeout=2,
        socket_timeout=2,
        retry=Retry(NoBackoff(), 0),
    )


@app.get("/health")
def health(request: Request, response: Response) -> dict[str, str]:
    rag_warmup = getattr(request.app.state, "rag_warmup", "disabled")
    if rag_warmup == "running":
        response.status_code = 503
        return {"status": "starting", "rag_warmup": rag_warmup}

    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
        db_status = "ok"
    except SQLAlchemyError:
        db_status = "error"

    try:
        redis_status = "ok" if get_redis().ping() else "error"
    except RedisError:
        redis_status = "error"

    if db_status == redis_status == "ok":
        status = "ok"
    else:
        response.status_code = 503
        status = "error"
    return {
        "status": status,
        "db": db_status,
        "redis": redis_status,
        "rag_warmup": rag_warmup,
    }
