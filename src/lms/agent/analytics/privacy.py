"""Gate free text and identifiers before they enter a model request."""

import re
import unicodedata
from collections.abc import Iterable

from lms.agent.memory.validator import redact_memory_pii

KC_CODE = re.compile(r"[A-Za-z][\w-]*(?:\.[\w-]+)+", re.ASCII)
STUDENT_REF = re.compile(r"\bS\d{3,}\b", re.IGNORECASE)
LABEL = re.compile(r"\b(?:lười|kém|dốt|chậm hiểu|ngu|vô dụng)\b", re.IGNORECASE)


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def private_text(value: str, names: Iterable[str]) -> bool:
    if redact_memory_pii(value) != value:
        return True
    folded = normalized(value)
    return any(
        re.search(rf"(?<!\w){re.escape(name)}(?!\w)", folded)
        for raw in names
        if (name := normalized(raw))
    )


def safe_text(value: str, names: Iterable[str], *, limit: int = 300) -> bool:
    return (
        0 < len(value.strip()) <= limit
        and len(value) <= limit
        and all(char.isprintable() or char in "\r\n\t" for char in value)
        and not private_text(value, names)
        and not LABEL.search(value)
    )
