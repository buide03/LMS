"""Authenticate Moodle server requests with an endpoint-specific HMAC context."""

import hmac
import re
from datetime import datetime

QUIZ_EXTRACT = b"aitutor:quiz_extract:v1\n"
MONITOR_SUMMARY = b"aitutor:agent_monitor_summary:v1\n"
MAX_CLOCK_SKEW_SECONDS = 300


def sign_payload(body: bytes, secret: str, context: bytes) -> str:
    """Sign the exact request bytes and their endpoint context."""
    return hmac.digest(secret.encode(), context + body, "sha256").hex()


def verify_signature(body: bytes, signature: str, secret: str, context: bytes) -> bool:
    """Check the hex digest in constant time after validating its format."""
    if not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    return hmac.compare_digest(sign_payload(body, secret, context), signature)


def timestamp_is_current(timestamp: int, now: datetime) -> bool:
    """Allow requests within the shared clock-skew window."""
    return abs(int(now.timestamp()) - timestamp) <= MAX_CLOCK_SKEW_SECONDS
