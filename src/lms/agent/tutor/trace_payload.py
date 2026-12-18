"""Sanitize and bound optional Tutor trace content before buffering it."""

import json
from html import unescape
from typing import Literal

from lms.agent.memory.validator import redact_memory_pii

type PayloadKind = Literal[
    "reasoning", "prompt", "tool_io", "retrieval", "guard", "answer", "draft"
]

MAX_PAYLOAD_BYTES = 32 * 1024
MAX_TOOL_BYTES = 4 * 1024
MAX_ROWS_PER_KIND = 64


def redact_payload_text(value: str) -> str:
    # PostgreSQL jsonb rejects NUL and lone surrogates.
    text = unescape(value).replace("\x00", "\ufffd")
    return redact_memory_pii(text.encode("utf-8", errors="replace").decode())


def _redact(value):
    if isinstance(value, dict):
        return {_redact(key): _redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return redact_payload_text(value)
    if type(value) is int:
        text = redact_memory_pii(str(value))
        return value if text == str(value) else text
    return value


def bounded_payload(kind: PayloadKind, payload: dict) -> dict:
    cleaned = _redact(payload)
    encoded = json.dumps(cleaned, ensure_ascii=False, allow_nan=False)
    limit = MAX_TOOL_BYTES if kind == "tool_io" else MAX_PAYLOAD_BYTES
    if len(encoded.encode()) <= limit:
        return cleaned

    # Keep the largest redacted preview that fits after JSON escaping.
    low, high = 0, min(len(encoded), limit)
    while low < high:
        middle = (low + high + 1) // 2
        preview = {"truncated": True, "preview": encoded[:middle]}
        if len(json.dumps(preview, ensure_ascii=False).encode()) <= limit:
            low = middle
        else:
            high = middle - 1
    return {"truncated": True, "preview": encoded[:low]}
