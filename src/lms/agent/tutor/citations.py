"""Prefetch mapped course sources for reading replies."""

import json
import re

from lms.agent.guards.input_guard import MAX_MESSAGE_LENGTH
from lms.agent.tutor.tools import TutorTools
from lms.core.llm import ToolCallPart

MIN_CITATION_RERANK_SCORE = 0.8
NO_READING_SOURCE = "Mình chưa tìm thấy mục phù hợp trong tài liệu của khoá để dẫn."

_OPENING = re.compile(
    r"(?:xin chào|chào(?: bạn)?|cảm ơn(?: bạn)?|"
    r"(?:bạn )?giúp (?:mình|em)(?: với| nhé)?)[!.\s]*",
    re.IGNORECASE,
)
_FRACTION_EQUALITY = re.compile(r"\b\w+\s*/\s*\w+\s*=\s*[-−]?\w+\s*/\s*\w+\b")


async def reading_sources(tools: TutorTools) -> list[dict] | None:
    """Return ranked theory with verified links, or skip a standalone opening."""
    query = tools.context.request.message
    if _OPENING.fullmatch(query):
        return None
    if _FRACTION_EQUALITY.search(query):
        # Add searchable terms when the student writes the relation in symbols.
        terms = " tỉ lệ thức hai phân số bằng nhau"
        query = query[: MAX_MESSAGE_LENGTH - len(terms)] + terms
    result = await tools.execute(
        ToolCallPart(
            "prefetched_reading",
            "search_course_knowledge",
            {
                "query": query,
                "scope": "prior_lessons",
                "source_types": ["theory"],
                "kc_codes": None,
                "top_k": 5,
            },
        )
    )
    if result.is_error:
        return []
    assert isinstance(result.content, str)
    return [
        {"lesson_ref": chunk["lesson_ref"], "content_md": chunk["content_md"]}
        for chunk in json.loads(result.content)["data"]["results"]
        if chunk["lesson_ref"]["url"] and chunk["score"] > MIN_CITATION_RERANK_SCORE
    ]
