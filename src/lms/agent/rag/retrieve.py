"""Hybrid RAG retrieval with mandatory SQL filters on both candidate queries."""

import logging
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal

from sqlalchemy import (
    Engine,
    Row,
    Select,
    Text,
    and_,
    any_,
    bindparam,
    case,
    func,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.elements import ColumnElement

from lms.agent.rag.chunking import strip_page_references
from lms.agent.rag.embed import BgeM3Embedder, Embedder
from lms.agent.rag.fts import exact_tsquery, relaxed_tsquery
from lms.agent.rag.inference import model_slots
from lms.agent.rag.models import RagChunk, Vector
from lms.agent.rag.rerank import BgeRerankerV2M3, Reranker
from lms.core.config import get_settings
from lms.core.db import get_engine
from lms.core.tracing import Span, current_trace_id, span

Scope = Literal["current_lesson", "prior_lessons", "whole_course"]
logger = logging.getLogger(__name__)

CANDIDATE_LIMIT = 30
_EMBEDDER = BgeM3Embedder()
_RERANKER = BgeRerankerV2M3()
_COLUMNS = (
    RagChunk.id,
    RagChunk.lesson_id,
    RagChunk.source_type,
    RagChunk.question_id,
    RagChunk.content_md,
    RagChunk.meta.label("chunk_metadata"),
    RagChunk.answer_bearing,
)


def warmup_models() -> None:
    """Run one synthetic query through the shared retrieval models."""
    query = "Phân số là gì?"
    with model_slots:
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
    answer_bearing: bool = False


def rrf_merge(rankings: list[list[int]], k: int = 60) -> list[int]:
    """Fuse one-based ranks, breaking score ties by ascending chunk ID."""
    scores: dict[int, float] = defaultdict(float)
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (k + rank)
    return sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))


@dataclass
class RetrievalFilters:
    base: list[ColumnElement[bool]]
    visible: ColumnElement[bool]
    allowed_answer: ColumnElement[bool]

    @property
    def clauses(self) -> list[ColumnElement[bool]]:
        return [*self.base, self.visible, self.allowed_answer]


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
) -> RetrievalFilters:
    finished_qids = bindparam(
        "finished_qids", list(finished_question_ids), type_=ARRAY(Text)
    )
    base = [RagChunk.courseid == courseid]
    allowed_answer = or_(
        RagChunk.answer_bearing.is_(False),
        and_(
            RagChunk.question_id == any_(finished_qids),
            RagChunk.meta.contains({"solution_approved": True}),
        ),
    )
    scope_filters = []
    if allowed_lesson_ids is not None:
        scope_filters.append(RagChunk.lesson_id.in_(allowed_lesson_ids))
    if scope == "current_lesson":
        if not current_lesson_id:
            raise ValueError("current_lesson requires current_lesson_id")
        scope_filters.append(RagChunk.lesson_id == current_lesson_id)
    elif scope == "prior_lessons":
        if not current_lesson_id or lesson_order is None:
            raise ValueError(
                "prior_lessons requires current_lesson_id and lesson_order"
            )
        if current_lesson_id not in lesson_order:
            raise ValueError("current_lesson_id must be present in lesson_order")
        last = lesson_order.index(current_lesson_id)
        scope_filters.append(RagChunk.lesson_id.in_(lesson_order[: last + 1]))
    elif scope != "whole_course":
        raise ValueError(f"Unknown retrieval scope: {scope}")
    if source_types is not None:
        base.append(RagChunk.source_type.in_(source_types))
    if kc_codes is not None:
        codes = bindparam("kc_codes", list(kc_codes), type_=ARRAY(Text))
        base.append(RagChunk.meta["kc_codes"].has_any(codes))
    return RetrievalFilters(base, and_(true(), *scope_filters), allowed_answer)


def _vector_query(
    filters: Sequence[ColumnElement[bool]], vector: list[float]
) -> Select:
    distance = RagChunk.embedding.op("<=>")(bindparam("qvec", vector, type_=Vector()))
    return select(*_COLUMNS).where(*filters).order_by(distance).limit(CANDIDATE_LIMIT)


def _fts_match(filters: Sequence[ColumnElement[bool]], query: str):
    # Preserve the strict ranking whenever that query has an accessible match.
    exact = exact_tsquery(query)
    exact_hit = (
        select(RagChunk.id)
        .where(*filters, RagChunk.tsv.bool_op("@@")(exact))
        .correlate(None)
        .exists()
    )
    return case((exact_hit, exact), else_=relaxed_tsquery(query))


def _fts_query(filters: Sequence[ColumnElement[bool]], query: str) -> Select:
    match = _fts_match(filters, query)
    rank = func.ts_rank_cd(RagChunk.tsv, match)
    return (
        select(*_COLUMNS)
        .where(*filters, RagChunk.tsv.bool_op("@@")(match))
        .order_by(rank.desc(), RagChunk.id)
        .limit(CANDIDATE_LIMIT)
    )


def _read_candidates(engine: Engine, statement: Select) -> list[Row[Any]]:
    with engine.connect() as connection:
        return list(connection.execute(statement))


def _candidate_stage(
    name: str,
    engine: Engine,
    statement: Select,
    *,
    exclusions: Select | None = None,
    retrieval: Span | None = None,
) -> list[Row[Any]]:
    with span(name, n_in=1) as step:
        candidates = _read_candidates(engine, statement)
        if step:
            step.set(n_out=len(candidates))
    if exclusions is not None and retrieval is not None:
        try:
            (counts,) = _read_candidates(engine, exclusions)
            retrieval.set(excluded_scope=counts[0], excluded_answer_bearing=counts[1])
        except (SQLAlchemyError, OSError) as exc:
            logger.warning(
                "rag_trace_counts_failed trace_id=%s type=%s",
                current_trace_id(),
                type(exc).__name__,
            )
    return candidates


def _exclusion_counts(filters: RetrievalFilters, query: str) -> Select:
    # Count matches at each gate without returning rejected rows or their content.
    match = _fts_match(filters.clauses, query)
    return select(
        func.count().filter(filters.visible.is_not(True)),
        func.count().filter(filters.visible, filters.allowed_answer.is_not(True)),
    ).where(*filters.base, RagChunk.tsv.bool_op("@@")(match))


def _rerank(
    query: str,
    ids: list[int],
    rows: dict[int, Row[Any]],
    reranker: Reranker,
    queue_timeout_s: float,
) -> list[tuple[int, float]]:
    candidates = ids[: get_settings().rag_rerank_candidates]
    with span("rag.rerank", n_in=len(candidates)) as step:
        if queue_timeout_s <= 0 or not model_slots.acquire(timeout=queue_timeout_s):
            if step:
                step.status = "skipped"
                step.set(n_out=0)
            return [(chunk_id, 0.0) for chunk_id in ids]
        try:
            passages = [rows[chunk_id].content_md for chunk_id in candidates]
            ranked = sorted(
                zip(candidates, reranker.score(query, passages), strict=True),
                key=lambda pair: pair[1],
                reverse=True,
            )
        finally:
            model_slots.release()
        if step:
            step.set(n_out=len(ranked))
    ranked.extend((chunk_id, 0.0) for chunk_id in ids[len(candidates) :])
    return ranked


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
    with span(
        "rag.retrieve",
        scope=scope,
        source_types=list(source_types) if source_types is not None else None,
        top_k=top_k,
        deduplicated=0,
    ) as retrieval:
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
            if retrieval:
                retrieval.status = "skipped"
                retrieval.set(returned=[])
            return []

        db = engine if engine is not None else get_engine()
        with ThreadPoolExecutor(max_workers=2) as executor:
            fts = executor.submit(
                copy_context().run,
                _candidate_stage,
                "rag.fts",
                db,
                _fts_query(filters.clauses, query),
                exclusions=_exclusion_counts(filters, query) if retrieval else None,
                retrieval=retrieval,
            )
            with span("rag.embed", n_in=1) as step:
                queued_at = monotonic()
                with model_slots:
                    embed_wait_s = monotonic() - queued_at
                    (vector,) = embedder.embed([query])
                if step:
                    step.set(n_out=1)
            dense = executor.submit(
                copy_context().run,
                _candidate_stage,
                "rag.vector",
                db,
                _vector_query(filters.clauses, vector),
            )
            rankings = [dense.result(), fts.result()]
        if retrieval:
            retrieval.set(
                vector_candidates=len(rankings[0]), fts_candidates=len(rankings[1])
            )

        rows = {row.id: row for ranking in rankings for row in ranking}
        with span("rag.rrf", n_in=sum(map(len, rankings))) as step:
            ids = rrf_merge([[row.id for row in ranking] for ranking in rankings])
            if step:
                step.set(n_out=len(ids))
        if not ids:
            if retrieval:
                retrieval.set(returned=[])
            return []
        ranked = _rerank(
            query,
            ids,
            rows,
            reranker,
            get_settings().rag_queue_timeout_s - embed_wait_s,
        )
        results = []
        seen: set[int | tuple[str, str, str]] = set()
        deduplicated = 0
        for chunk_id, score in ranked:
            row = rows[chunk_id]
            meta = row.chunk_metadata
            anchor = meta.get("anchor") or ""
            identity = anchor if row.source_type == "theory" else row.question_id
            key = (row.lesson_id, row.source_type, identity) if identity else chunk_id
            if key in seen:
                deduplicated += 1
                continue
            seen.add(key)
            title = strip_page_references(
                meta.get("section_title")
                or meta.get("title")
                or meta.get("lesson_title")
                or row.lesson_id
            )
            results.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    lesson_id=row.lesson_id,
                    source_type=row.source_type,
                    content_md=row.content_md,
                    score=score,
                    kc_codes=tuple(meta.get("kc_codes") or ()),
                    answer_bearing=row.answer_bearing,
                    lesson_ref=LessonRef(
                        kind="section",
                        cmid=meta.get("cmid"),
                        anchor=anchor,
                        title=title or row.lesson_id,
                    ),
                )
            )
            if len(results) == top_k:
                break
        if retrieval:
            retrieval.set(
                deduplicated=deduplicated,
                returned=[
                    {
                        "chunk_id": item.chunk_id,
                        "lesson_id": item.lesson_id,
                        "anchor": item.lesson_ref.anchor,
                        "source_type": item.source_type,
                        "rerank_score": item.score,
                    }
                    for item in results
                ],
            )
        return results
