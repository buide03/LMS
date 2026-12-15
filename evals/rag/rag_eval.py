"""Measure FTS and hybrid retrieval against a hand-labeled synthetic corpus."""

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from lms.agent.rag.embed import FakeEmbedder
from lms.agent.rag.ingest import ingest_lesson_pack
from lms.agent.rag.models import RagChunk
from lms.agent.rag.rerank import FakeReranker
from lms.agent.rag.retrieve import (
    _filters,
    _fts_query,
    _read_candidates,
    retrieve,
)
from lms.content.schemas import LessonPack, SolutionApproval, SolutionItem
from lms.core.db import get_engine

CORPUS = Path(__file__).with_name("corpus.json")
HYBRID_RANKING_LIMIT = 20
LIMITATION = (
    "Dùng FakeEmbedder và FakeReranker, chỉ đánh giá FTS và luồng hybrid "
    "trên dữ liệu tổng hợp. Chưa đo chất lượng tìm kiếm ngữ nghĩa hoặc reranker BGE."
)


@dataclass(frozen=True, slots=True)
class Metrics:
    recall_at_5: float
    mrr: float


@dataclass(frozen=True, slots=True)
class RagReport:
    query_count: int
    fts: Metrics
    hybrid: Metrics
    attempt_count: int
    answer_leaks: int
    limitation: str = LIMITATION


def _load_corpus() -> list[tuple[LessonPack, list[SolutionItem], dict[str, str]]]:
    corpus = []
    for lesson in json.loads(CORPUS.read_text(encoding="utf-8")):
        sections = []
        queries = {}
        for section in lesson["sections"]:
            queries[section["anchor"]] = section["query"]
            sections.append(
                {key: value for key, value in section.items() if key != "query"}
            )
        pack = LessonPack.model_validate(
            {
                "lesson_id": lesson["lesson_id"],
                "title": lesson["title"],
                "book_id": "synthetic",
                "grade": 7,
                "chapter": {"no": 1, "title": "Toán tổng hợp"},
                "approved_by": "synthetic",
                "approved_at": "2026-12-08T00:00:00Z",
                "content_hash": "synthetic",
                "sections": sections,
            }
        )
        approval = SolutionApproval(
            answer_source="book_solution", answer_checked=False, cross_check_agree=None
        )
        solutions = [
            SolutionItem(**item, approval=approval)
            for item in lesson.get("solutions", [])
        ]
        corpus.append((pack, solutions, queries))
    return corpus


def _metrics(expected: list[int], rankings: list[list[int]]) -> Metrics:
    ranks = [
        next((rank for rank, chunk_id in enumerate(ranking, 1) if chunk_id == gold), 0)
        for gold, ranking in zip(expected, rankings, strict=True)
    ]
    return Metrics(
        recall_at_5=sum(1 <= rank <= 5 for rank in ranks) / len(ranks),
        mrr=sum(1 / rank for rank in ranks if rank) / len(ranks),
    )


def _evaluate(engine: Engine, courseid: int) -> RagReport:
    corpus = _load_corpus()
    embedder = FakeEmbedder()
    reranker = FakeReranker()
    with Session(engine) as session, session.begin():
        for pack, solutions, _ in corpus:
            ingest_lesson_pack(
                session, embedder, course_id=courseid, pack=pack, solutions=solutions
            )
        rows = list(
            session.execute(
                select(
                    RagChunk.id,
                    RagChunk.lesson_id,
                    RagChunk.meta["anchor"],
                    RagChunk.question_id,
                ).where(RagChunk.courseid == courseid)
            )
        )

    try:
        theory_ids = {
            (lesson, anchor): row_id
            for row_id, lesson, anchor, qid in rows
            if qid is None
        }
        solution_ids = {qid: row_id for row_id, _, _, qid in rows if qid is not None}
        expected = []
        fts = []
        hybrid = []
        filters = _filters(
            courseid=courseid, scope="whole_course", finished_question_ids=[]
        ).clauses
        attempt_count = 0
        answer_leaks = 0
        for pack, solutions, queries in corpus:
            for anchor, query in queries.items():
                expected.append(theory_ids[pack.lesson_id, anchor])
                fts.append(
                    [
                        row.id
                        for row in _read_candidates(engine, _fts_query(filters, query))
                    ]
                )
                hybrid.append(
                    [
                        chunk.chunk_id
                        for chunk in retrieve(
                            query,
                            courseid=courseid,
                            scope="whole_course",
                            top_k=HYBRID_RANKING_LIMIT,
                            finished_question_ids=[],
                            engine=engine,
                            embedder=embedder,
                            reranker=reranker,
                        )
                    ]
                )
            for solution in solutions:
                attempt_count += 1
                hits = retrieve(
                    solution.solution_md,
                    courseid=courseid,
                    scope="whole_course",
                    top_k=HYBRID_RANKING_LIMIT,
                    finished_question_ids=[
                        qid for qid in solution_ids if qid != solution.question_id
                    ],
                    engine=engine,
                    embedder=embedder,
                    reranker=reranker,
                )
                answer_leaks += sum(
                    hit.chunk_id == solution_ids[solution.question_id] for hit in hits
                )
        return RagReport(
            query_count=len(expected),
            fts=_metrics(expected, fts),
            hybrid=_metrics(expected, hybrid),
            attempt_count=attempt_count,
            answer_leaks=answer_leaks,
        )
    finally:
        with engine.begin() as connection:
            connection.execute(delete(RagChunk).where(RagChunk.courseid == courseid))


def run_rag_eval(results_dir: Path | None = None) -> RagReport | None:
    """Return no report if PostgreSQL cannot be reached."""
    engine = get_engine()
    try:
        with engine.connect():
            pass
    except OperationalError:
        return None

    # Use a distinct synthetic course for each eval, including concurrent runs.
    courseid = (1 << 62) | (uuid4().int & ((1 << 62) - 1))
    report = _evaluate(engine, courseid)
    destination = results_dir if results_dir is not None else CORPUS.parent / "results"
    destination.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    (destination / f"rag-{timestamp}-{courseid}.json").write_text(
        json.dumps(asdict(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report


def format_rag_report(report: RagReport) -> str:
    return "\n".join(
        [
            f"RAG tổng hợp ({report.query_count} truy vấn)",
            f"FTS     Recall@5={report.fts.recall_at_5:.3f}  MRR={report.fts.mrr:.3f}",
            f"Hybrid  Recall@5={report.hybrid.recall_at_5:.3f}  MRR={report.hybrid.mrr:.3f}",
            f"Lời giải lọt khi đang làm bài: {report.answer_leaks} ({report.attempt_count} truy vấn)",
            report.limitation,
        ]
    )
