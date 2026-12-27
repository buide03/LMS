"""Prefetch mapped course sources for reading replies."""

import json
import re
from unicodedata import category, normalize
from xml.sax.saxutils import escape

from lms.agent.guards.input_guard import MAX_MESSAGE_LENGTH
from lms.agent.rag.chunking import split_section_text, strip_page_references
from lms.agent.tutor.moodle_client import MoodleError
from lms.agent.tutor.tools import TutorTools
from lms.core.llm import ToolCallPart

MIN_CITATION_RERANK_SCORE = 0.8
NO_READING_SOURCE = "Mình chưa tìm thấy mục phù hợp trong tài liệu của khoá để dẫn."

_READING_SOURCE_LIMIT = 5
_OPENING = re.compile(
    r"(?:xin chào|chào(?: bạn)?|cảm ơn(?: bạn)?|"
    r"(?:bạn )?giúp (?:mình|em)(?: với| nhé)?)[!.\s]*",
    re.IGNORECASE,
)
_FRACTION_EQUALITY = re.compile(r"\b\w+\s*/\s*\w+\s*=\s*[-−]?\w+\s*/\s*\w+\b")
_SECTION_REFERENCE = re.compile(
    r"\b(?:(?:phần|mục|đoạn|ví\s+dụ|công\s+thức|bảng)\s+này|phần\s+trên|ở\s+đây)\b",
    re.IGNORECASE,
)


def _normalize_notice_text(text: str) -> str:
    folded = normalize("NFC", text.casefold())
    without_punctuation = "".join(
        " " if category(char).startswith("P") else char for char in folded
    )
    return " ".join(without_punctuation.split())


def has_no_reading_source_notice(text: str) -> bool:
    """Match the notice as a complete phrase in a reading reply."""
    notice = _normalize_notice_text(NO_READING_SOURCE)
    answer = _normalize_notice_text(text)
    return f" {notice} " in f" {answer} "


def points_to_section(message: str) -> bool:
    """Recognize references to the section the student is reading."""
    return _SECTION_REFERENCE.search(normalize("NFC", message)) is not None


async def _current_reading_source(
    tools: TutorTools, chunks: list[dict], min_score: float
) -> dict | None:
    ctx = tools.context
    requested = ctx.request.lesson_ref
    if requested is None:
        return None
    ref = ctx.lesson_refs.get(requested.anchor)
    if ref is None or ref.cmid != requested.cmid or ref.cmid != ctx.request.cmid:
        return None

    points_here = points_to_section(ctx.request.message)
    for chunk in chunks:
        if (
            chunk["source_type"] == "theory"
            and chunk["lesson_ref"]["url"] == ref.url
            and (points_here or (chunk["score"] > 0 and chunk["score"] >= min_score))
        ):
            return {**chunk, "lesson_ref": ref.data()}

    if not points_here:
        return None
    try:
        _, section = await tools.read_section(ref.cmid, ref.anchor)
    except MoodleError:
        return None
    # Pack sections feed the theory index. Worked examples and solutions are separate.
    theory = split_section_text(strip_page_references(section.content_md))
    if not theory:
        return None
    return {
        "lesson_ref": ref.data(),
        "content_md": f"<retrieved>{escape(theory[0])}</retrieved>",
        "kc_codes": section.kc_codes,
    }


async def reading_sources(
    tools: TutorTools, *, current_section_min_score: float
) -> list[dict] | None:
    """Return theory with verified links for a reading reply."""
    ctx = tools.context
    query = ctx.request.message
    if ctx.protected or ctx.lesson.exam_active or _OPENING.fullmatch(query):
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
                "top_k": _READING_SOURCE_LIMIT,
            },
        ),
        prefetch_reading=True,
    )
    assert isinstance(result.content, str)
    chunks = [] if result.is_error else json.loads(result.content)["data"]["results"]
    current = await _current_reading_source(tools, chunks, current_section_min_score)
    current_url = current["lesson_ref"]["url"] if current else None
    used = [
        chunk
        for chunk in chunks
        if chunk["lesson_ref"]["url"]
        and chunk["lesson_ref"]["url"] != current_url
        and chunk["score"] > MIN_CITATION_RERANK_SCORE
    ]
    if current is not None:
        used = [current, *used[: _READING_SOURCE_LIMIT - 1]]
    if tools.audit.trace:
        tools.audit.trace.add_kcs(code for chunk in used for code in chunk["kc_codes"])
    return [
        {"lesson_ref": chunk["lesson_ref"], "content_md": chunk["content_md"]}
        for chunk in used
    ]
