"""Verify Moodle's single-use HS256 chat credentials."""

import base64
import hmac
import json
import re
import time
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Protocol

from pydantic import BaseModel, ConfigDict, PositiveInt
from redis import Redis

from lms.core.llm.types import Usage

_SEGMENT = re.compile(r"[A-Za-z0-9_-]+")
_HOUR = 3600
_VIETNAM = timezone(timedelta(hours=7))

# Check the lock and maintain a rolling window in one operation across workers.
_REGISTER = """
local events, lock = KEYS[1], KEYS[2]
if redis.call('EXISTS', lock) == 1 then return 'abuse_locked' end
local clock = redis.call('TIME')
local now = clock[1] * 1000 + math.floor(clock[2] / 1000)
local window, limit, member, abuse = tonumber(ARGV[1]), tonumber(ARGV[2]), ARGV[3], ARGV[4]
redis.call('ZREMRANGEBYSCORE', events, '-inf', now - window * 1000)
if abuse == '0' and redis.call('ZCARD', events) >= limit then return 'rate_limit' end
redis.call('ZADD', events, now, member)
redis.call('EXPIRE', events, window)
if abuse == '1' and redis.call('ZCARD', events) >= limit then
    redis.call('SET', lock, '1', 'EX', window)
    redis.call('DEL', events)
    return 'abuse_locked'
end
return 'ok'
"""

QUOTA_MESSAGES = {
    "rate_limit": "Bạn đã dùng hết 30 lượt hỏi trong một giờ. Bạn thử lại sau nhé.",
    "token_budget": "Bạn đã dùng hết lượt hỗ trợ AI hôm nay. Mình sẽ gặp lại bạn vào ngày mai nhé.",
    "abuse_locked": "Mình tạm dừng trò chuyện trong một giờ. Bạn quay lại sau nhé.",
}


class QuotaExceeded(Exception):
    """A learner hit a Tutor quota."""

    def __init__(self, rule: str) -> None:
        super().__init__(rule)
        self.rule = rule


class TutorQuota:
    """Track rolling turn and abuse windows and daily model usage per learner."""

    def __init__(
        self,
        redis: Redis,
        claims: "Claims",
        daily_budget: int,
        *,
        cache_read_token_percent: int = 100,
    ) -> None:
        self.redis = redis
        self.prefix = f"aitutor:quota:{{{claims.userid}}}"
        self.member = claims.jti
        self.daily_budget = daily_budget
        self.cache_read_token_percent = cache_read_token_percent

    def _register(self, name: str, limit: int) -> None:
        result = self.redis.eval(
            _REGISTER,
            2,
            f"{self.prefix}:{name}",
            f"{self.prefix}:lock",
            _HOUR,
            limit,
            self.member,
            int(name == "abuse"),
        )
        rule = result.decode() if isinstance(result, bytes) else result
        if rule != "ok":
            raise QuotaExceeded(rule)

    def admit(self) -> None:
        self._register("turn", 30)
        self.check_budget()

    def abuse(self) -> None:
        self._register("abuse", 3)

    def check_budget(self) -> tuple[str, int]:
        now = datetime.now(_VIETNAM)
        tomorrow = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        # Use a fresh counter because the previous key stored price-weighted usage.
        key = f"{self.prefix}:tokens:v2:{now.date().isoformat()}"
        if int(self.redis.get(key) or 0) >= self.daily_budget * 100:
            raise QuotaExceeded("token_budget")
        return key, int(tomorrow.timestamp())

    def charge(self, day: tuple[str, int], usage: Usage) -> None:
        # Use hundredths of an input token to avoid rounding fractions per call.
        units = (
            100 * (usage.total_input_tokens + usage.output_tokens)
            - (100 - self.cache_read_token_percent) * usage.cache_read_input_tokens
        )
        if units:
            key, expires_at = day
            with self.redis.pipeline() as transaction:
                transaction.incrby(key, units)
                transaction.expireat(key, expires_at)
                total, _ = transaction.execute()
            if total > self.daily_budget * 100:
                raise QuotaExceeded("token_budget")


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
