from functools import lru_cache
from urllib.parse import urlsplit

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from lms.agent.tutor.api import router as tutor_router
from lms.core.config import get_settings
from lms.core.db import get_engine

app = FastAPI()
_moodle_url = urlsplit(get_settings().moodle_url)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[f"{_moodle_url.scheme}://{_moodle_url.netloc}"],
    allow_methods=["POST"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(tutor_router)


@lru_cache
def get_redis() -> Redis:
    return Redis.from_url(
        get_settings().redis_url,
        socket_connect_timeout=2,
        socket_timeout=2,
        retry=Retry(NoBackoff(), 0),
    )


@app.get("/health")
def health(response: Response) -> dict[str, str]:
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
        return {"status": "ok", "db": db_status, "redis": redis_status}

    response.status_code = 503
    return {"status": "error", "db": db_status, "redis": redis_status}
