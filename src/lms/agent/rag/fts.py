"""Build Vietnamese full-text queries compatible with the stored chunk lexemes."""

import re
from unicodedata import normalize

from sqlalchemy import Text, bindparam, func, literal_column

_WORD = re.compile(r"[^\W_]+")
_STOP_WORDS = frozenset(
    [
        "mình",
        "minh",
        "em",
        "tôi",
        "toi",
        "chưa",
        "chua",
        "hiểu",
        "hieu",
        "cách",
        "cach",
        "tìm",
        "tim",
        "thế",
        "nào",
        "the",
        "nao",
        "làm",
        "lam",
        "hãy",
        "giùm",
        "gium",
        "với",
        "voi",
        "của",
        "cua",
        "các",
        "cac",
        "những",
        "nhung",
        "được",
        "duoc",
    ]
)
_SIMPLE = literal_column("'pg_catalog.simple'")


def build_fts_query(query: str) -> str:
    """Build a bounded disjunction from literal words in a free-text question."""
    words = dict.fromkeys(_WORD.findall(normalize("NFC", query).lower()))
    keywords = [word for word in words if word not in _STOP_WORDS]
    return " | ".join((keywords or list(words))[:32])


def relaxed_tsquery(query: str):
    """Match any keyword using the same unaccent dictionary as ingestion."""
    return func.to_tsquery(
        _SIMPLE,
        func.unaccent(bindparam("fts_words", build_fts_query(query), type_=Text)),
    )


def exact_tsquery(query: str):
    """Keep the original PostgreSQL websearch semantics for strict matches."""
    return func.websearch_to_tsquery(
        _SIMPLE,
        func.unaccent(bindparam("fts_exact", normalize("NFC", query), type_=Text)),
    )
