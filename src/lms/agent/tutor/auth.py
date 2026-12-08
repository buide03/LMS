"""Verify Moodle's single-use HS256 chat credentials."""

import base64
import hmac
import json
import re
import time
from threading import Lock
from typing import Protocol

from pydantic import BaseModel, ConfigDict, PositiveInt
from redis import Redis

_SEGMENT = re.compile(r"[A-Za-z0-9_-]+")


class InvalidToken(ValueError):
    """An invalid, expired or replayed credential."""


class Claims(BaseModel):
    model_config = ConfigDict(strict=True)

    sub: str
    courseid: PositiveInt
    cmid: PositiveInt
    role: str
    exp: int
    jti: str
    nbf: int | None = None

    @property
    def userid(self) -> int:
        return int(self.sub)


class ReplayStore(Protocol):
    def claim(self, jti: str, expires_at: int) -> bool: ...


class RedisReplayStore:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    def claim(self, jti: str, expires_at: int) -> bool:
        return bool(self.redis.set(f"aitutor:jwt:{jti}", "1", nx=True, exat=expires_at))


class InMemoryReplayStore:
    """Use an expiring replay store in tests without a Redis server."""

    def __init__(self) -> None:
        self._used: dict[str, int] = {}
        self._lock = Lock()

    def claim(self, jti: str, expires_at: int) -> bool:
        with self._lock:
            now = time.time()
            self._used = {key: exp for key, exp in self._used.items() if exp > now}
            if expires_at <= now or jti in self._used:
                return False
            self._used[jti] = expires_at
            return True


def _decode(segment: str) -> bytes:
    if _SEGMENT.fullmatch(segment) is None:
        raise InvalidToken
    return base64.b64decode(segment + "=" * (-len(segment) % 4), b"-_", validate=True)


def authenticate(token: str, secret: str, replay: ReplayStore) -> Claims:
    try:
        header, payload, signature = token.split(".")
        expected = hmac.digest(
            secret.encode(), f"{header}.{payload}".encode(), "sha256"
        )
        if not secret or not hmac.compare_digest(_decode(signature), expected):
            raise InvalidToken
        metadata = json.loads(_decode(header))
        if (
            not isinstance(metadata, dict)
            or metadata.get("alg") != "HS256"
            or metadata.get("typ", "JWT") != "JWT"
        ):
            raise InvalidToken
        claims = Claims.model_validate_json(_decode(payload))
        now = time.time()
        if (
            claims.exp <= now
            or (claims.nbf is not None and claims.nbf > now)
            or not re.fullmatch(r"[1-9][0-9]{0,18}", claims.sub)
            or not claims.role.strip()
            or not claims.jti.strip()
        ):
            raise InvalidToken
    except ValueError as exc:
        raise InvalidToken from exc
    if not replay.claim(claims.jti, claims.exp):
        raise InvalidToken
    return claims
