"""Hybrid RAG retrieval with mandatory SQL filters on both candidate queries."""

from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import (
    Engine,
    Row,
    Select,
    Text,
    and_,
    any_,
    bindparam,
    func,
    literal_column,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.sql.elements import ColumnElement

from lms.agent.rag.embed import BgeM3Embedder, Embedder
from lms.agent.rag.models import RagChunk, Vector
from lms.agent.rag.rerank import BgeRerankerV2M3, Reranker
from lms.core.db import get_engine

Scope = Literal["current_lesson", "prior_lessons", "whole_course"]

CANDIDATE_LIMIT = 30
RERANK_LIMIT = 20
_EMBEDDER = BgeM3Embedder()
_RERANKER = BgeRerankerV2M3()
_COLUMNS = (
    RagChunk.id,
    RagChunk.lesson_id,
    RagChunk.source_type,
    RagChunk.content_md,
    RagChunk.meta.label("chunk_metadata"),
)


def warmup_models() -> None:
    """Run one synthetic query through the shared retrieval models."""
    query = "Phân số là gì?"
    _EMBEDDER.embed([query])
    _RERANKER.score(query, ["Phân số biểu diễn một phần của một đơn vị."])


@dataclass(frozen=True, slots=True)
class LessonRef:
    kind: Literal["section"]
    cmid: int | None
    anchor: str
    title: str


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: int
    lesson_id: str
    source_type: str
    content_md: str
    score: float
    lesson_ref: LessonRef
    kc_codes: tuple[str, ...] = ()


def rrf_merge(rankings: list[list[int]], k: int = 60) -> list[int]:
    """Fuse one-based ranks, breaking score ties by ascending chunk ID."""
    scores: dict[int, float] = defaultdict(float)
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (k + rank)
    return sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))


def _filters(
    *,
    courseid: int,
    scope: Scope,
    finished_question_ids: Sequence[str],
    current_lesson_id: str | None = None,
    lesson_order: list[str] | None = None,
    source_types: Sequence[str] | None = None,
    kc_codes: Sequence[str] | None = None,
    allowed_lesson_ids: Sequence[str] | None = None,
) -> list[ColumnElement[bool]]:
    finished_qids = bindparam(
        "finished_qids", list(finished_question_ids), type_=ARRAY(Text)
    )
    filters = [
        RagChunk.courseid == courseid,
        or_(
            RagChunk.answer_bearing.is_(False),
            and_(
                RagChunk.question_id == any_(finished_qids),
                RagChunk.meta.contains({"solution_approved": True}),
            ),
        ),
    ]
    if allowed_lesson_ids is not None:
        filters.append(RagChunk.lesson_id.in_(allowed_lesson_ids))
    if scope == "current_lesson":
        if not current_lesson_id:
            raise ValueError("current_lesson requires current_lesson_id")
        filters.append(RagChunk.lesson_id == current_lesson_id)
    elif scope == "prior_lessons":
        if not current_lesson_id or lesson_order is None:
            raise ValueError(
                "prior_lessons requires current_lesson_id and lesson_order"
            )
        if current_lesson_id not in lesson_order:
            raise ValueError("current_lesson_id must be present in lesson_order")
        last = lesson_order.index(current_lesson_id)
        filters.append(RagChunk.lesson_id.in_(lesson_order[: last + 1]))
    elif scope != "whole_course":
        raise ValueError(f"Unknown retrieval scope: {scope}")
    if source_types is not None:
        filters.append(RagChunk.source_type.in_(source_types))
    if kc_codes is not None:
        codes = bindparam("kc_codes", list(kc_codes), type_=ARRAY(Text))
        filters.append(RagChunk.meta["kc_codes"].has_any(codes))
    return filters


def _vector_query(
    filters: Sequence[ColumnElement[bool]], vector: list[float]
) -> Select:
    distance = RagChunk.embedding.op("<=>")(bindparam("qvec", vector, type_=Vector()))
    return select(*_COLUMNS).where(*filters).order_by(distance).limit(CANDIDATE_LIMIT)


def _fts_query(filters: Sequence[ColumnElement[bool]], query: str) -> Select:
    tsquery = func.websearch_to_tsquery(
        literal_column("'simple'"), func.unaccent(bindparam("q", query, type_=Text))
    )
    rank = func.ts_rank_cd(RagChunk.tsv, tsquery)
    return (
        select(*_COLUMNS)
        .where(*filters, RagChunk.tsv.bool_op("@@")(tsquery))
        .order_by(rank.desc(), RagChunk.id)
        .limit(CANDIDATE_LIMIT)
    )


def _read_candidates(engine: Engine, statement: Select) -> list[Row[Any]]:
    with engine.connect() as connection:
        return list(connection.execute(statement))


def retrieve(
    query: str,
    *,
    courseid: int,
    scope: Scope,
    finished_question_ids: Sequence[str],
    current_lesson_id: str | None = None,
    source_types: Sequence[str] | None = None,
    kc_codes: Sequence[str] | None = None,
    top_k: int = 5,
    lesson_order: list[str] | None = None,
    allowed_lesson_ids: Sequence[str] | None = None,
    engine: Engine | None = None,
    embedder: Embedder = _EMBEDDER,
    reranker: Reranker = _RERANKER,
) -> list[RetrievedChunk]:
    """Retrieve and rerank course chunks using caller-supplied access context."""
    if top_k <= 0:
        raise ValueError("top_k must be positive")
    filters = _filters(
        courseid=courseid,
        scope=scope,
        current_lesson_id=current_lesson_id,
        lesson_order=lesson_order,
        source_types=source_types,
        kc_codes=kc_codes,
        finished_question_ids=finished_question_ids,
        allowed_lesson_ids=allowed_lesson_ids,
    )
    if not query.strip():
        return []

    db = engine if engine is not None else get_engine()
    with ThreadPoolExecutor(max_workers=2) as executor:
        fts = executor.submit(_read_candidates, db, _fts_query(filters, query))
        (vector,) = embedder.embed([query])
        dense = executor.submit(_read_candidates, db, _vector_query(filters, vector))
        rankings = [dense.result(), fts.result()]

    rows = {row.id: row for ranking in rankings for row in ranking}
    ids = rrf_merge([[row.id for row in ranking] for ranking in rankings])[
        :RERANK_LIMIT
    ]
    if not ids:
        return []
    passages = [rows[chunk_id].content_md for chunk_id in ids]
    ranked = sorted(
        zip(ids, reranker.score(query, passages), strict=True),
        key=lambda pair: pair[1],
        reverse=True,
    )
    results = []
    for chunk_id, score in ranked[:top_k]:
        row = rows[chunk_id]
        meta = row.chunk_metadata
        results.append(
            RetrievedChunk(
                chunk_id=chunk_id,
                lesson_id=row.lesson_id,
                source_type=row.source_type,
                content_md=row.content_md,
                score=score,
                kc_codes=tuple(meta.get("kc_codes") or ()),
                lesson_ref=LessonRef(
                    kind="section",
                    cmid=meta.get("cmid"),
                    anchor=meta.get("anchor") or "",
                    title=meta.get("section_title")
                    or meta.get("title")
                    or meta.get("lesson_title")
                    or row.lesson_id,
                ),
            )
        )
    return results
