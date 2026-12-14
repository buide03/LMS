"""Select a verified section for an uncited reading explanation."""

import re
import unicodedata
from itertools import pairwise

from lms.agent.guards.output_guard import lesson_citations
from lms.agent.tutor.context_builder import LessonRef
from lms.agent.tutor.tools import TutorTools

_WORDS = re.compile(r"[^\W\d_]+")
MIN_CITATION_RERANK_SCORE = 0.8
_COMMON = frozenset(
    [
        "bạn",
        "mình",
        "các",
        "một",
        "những",
        "trong",
        "phần",
        "bằng",
        "được",
        "không",
        "khác",
        "cùng",
        "cũng",
        "này",
        "đó",
        "nếu",
        "thì",
        "như",
        "khi",
        "cho",
        "với",
        "của",
        "phải",
        "nên",
        "hay",
        "lại",
        "bài",
        "học",
        "cách",
        "giúp",
        "biết",
        "dùng",
        "xem",
        "hai",
        "và",
    ]
)
_NON_EXPLANATION = re.compile(
    r"^(?:chào\b|cảm ơn\b|(?:mình|tôi)\s+(?:chưa|không|chỉ)\b"
    r"|(?:bạn\s+)?(?:thử|hãy|muốn|đang|nhớ)\b)",
    re.IGNORECASE,
)


def _words(text: str) -> list[str]:
    return _WORDS.findall(unicodedata.normalize("NFC", text.casefold()))


def _topic_phrases(text: str) -> set[tuple[str, str]]:
    words = _words(text)
    return {
        (first, second)
        for first, second in pairwise(words)
        if len(first) >= 2
        and len(second) >= 2
        and not _COMMON.intersection((first, second))
    }


def _same_topic(question_phrases: set[tuple[str, str]], title: str) -> bool:
    # Require all topic phrases from one part of the title, e.g. "tỉ lệ nghịch".
    return any(
        phrases <= question_phrases
        for part in re.split(r"\s+(?:và|hoặc)\s+|[,;:]", title.casefold())
        if (phrases := _topic_phrases(part))
    )


def _mentions_kc(question: str, question_words: str, code: str, name: str) -> bool:
    if re.search(rf"(?<![\w.]){re.escape(code)}(?![\w]|\.\w)", question, re.IGNORECASE):
        return True
    words = _words(name)
    if len(words) >= 4 and words[0] == "số":
        words = words[1:]
    return len(words) >= 2 and f" {' '.join(words)} " in question_words


def reading_citation(tools: TutorTools, reply: str) -> LessonRef | None:
    if lesson_citations(reply):
        return None
    if not any(
        sentence.strip(" -*")
        and not sentence.rstrip().endswith("?")
        and not _NON_EXPLANATION.match(sentence.lstrip(" -*"))
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", reply)
    ):
        return None

    ctx = tools.context
    question = ctx.request.message
    question_words = f" {' '.join(_words(question))} "
    kc_refs = {
        kc.code: (
            kc.name,
            [
                ctx.lesson_refs[anchor]
                for anchor in kc.section_anchors
                if anchor in ctx.lesson_refs
            ],
        )
        for kc in ctx.pack.kcs
    }
    kc_refs.update(tools.kc_references)
    matching_refs = {
        ref.url: ref
        for code, (name, refs) in kc_refs.items()
        if _mentions_kc(question, question_words, code, name)
        for ref in refs
    }
    if len(matching_refs) == 1:
        return next(iter(matching_refs.values()))

    topic = _topic_phrases(question)
    best = max(
        (
            (ref, score)
            for ref, score in tools.top_search_results
            if score > MIN_CITATION_RERANK_SCORE and _same_topic(topic, ref.title)
        ),
        key=lambda result: result[1],
        default=None,
    )
    return best[0] if best else None
