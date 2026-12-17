"""Evaluate production retrieval against the labeled ôn tập lesson packs."""

import json
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from lms.agent.rag.retrieve import RetrievedChunk, retrieve

QUERIES = Path(__file__).with_name("ontap") / "queries.json"
RESULTS = Path(__file__).resolve().parents[1] / "results"
MIN_RECALL_AT_5 = 0.85


@dataclass(frozen=True, slots=True)
class Query:
    id: str
    query: str
    lesson_id: str
    anchor: str
    note: str


@dataclass(frozen=True, slots=True)
class QueryResult:
    query: Query
    rank: int | None
    duplicate_sections_at_5: int
    returned_at_5: int
    solution_chunks: int
    hits: list[tuple[str, str, str]]


@dataclass(frozen=True, slots=True)
class Metrics:
    recall_at_5: float
    mrr: float
    duplicate_section_rate_at_5: float
    solution_chunks: int

    @property
    def passed(self) -> bool:
        return (
            self.recall_at_5 >= MIN_RECALL_AT_5
            and self.duplicate_section_rate_at_5 == 0
            and self.solution_chunks == 0
        )


def score_query(query: Query, chunks: list[RetrievedChunk]) -> QueryResult:
    """Find the first exact lesson/anchor match and count repeated sections."""
    hits = [
        (chunk.lesson_id, chunk.lesson_ref.anchor, chunk.source_type)
        for chunk in chunks
    ]
    expected = (query.lesson_id, query.anchor)
    rank = next(
        (
            i
            for i, (lesson, anchor, _) in enumerate(hits, 1)
            if (lesson, anchor) == expected
        ),
        None,
    )
    sections = [(lesson, anchor) for lesson, anchor, _ in hits[:5] if anchor]
    return QueryResult(
        query=query,
        rank=rank,
        duplicate_sections_at_5=len(sections) - len(set(sections)),
        returned_at_5=min(len(hits), 5),
        solution_chunks=sum(source == "solution" for _, _, source in hits),
        hits=hits,
    )


def summarize(results: list[QueryResult]) -> Metrics:
    """Aggregate query scores and divide duplicate slots by returned top-five slots."""
    query_count = len(results) or 1
    returned = sum(result.returned_at_5 for result in results)
    return Metrics(
        recall_at_5=sum(
            result.rank is not None and result.rank <= 5 for result in results
        )
        / query_count,
        mrr=sum(1 / result.rank for result in results if result.rank is not None)
        / query_count,
        duplicate_section_rate_at_5=sum(
            result.duplicate_sections_at_5 for result in results
        )
        / (returned or 1),
        solution_chunks=sum(result.solution_chunks for result in results),
    )


def run(
    courseid: Annotated[
        int, typer.Option(min=1, help="Mã khoá học đã ingest ontap-lt.")
    ],
    top_k: Annotated[int, typer.Option(min=1, help="Số chunk truy hồi mỗi câu.")] = 5,
) -> None:
    """Đánh giá truy hồi lý thuyết với câu hỏi ôn tập đã gán nhãn."""
    queries = [
        Query(**item) for item in json.loads(QUERIES.read_text(encoding="utf-8"))
    ]
    # Search the full course so earlier lessons can answer cross-lesson questions.
    results = [
        score_query(
            query,
            retrieve(
                query.query,
                courseid=courseid,
                scope="whole_course",
                source_types=["theory"],
                finished_question_ids=[],
                top_k=top_k,
            ),
        )
        for query in queries
    ]
    metrics = summarize(results)
    typer.echo("Mã câu   Hạng   Trùng mục trong top 5   Lời giải   Câu hỏi")
    for result in results:
        typer.echo(
            f"{result.query.id:<9}{result.rank or '—':<7}"
            f"{result.duplicate_sections_at_5:<24}{result.solution_chunks:<11}"
            f"{result.query.query}"
        )
    typer.echo(
        f"Recall@5 {metrics.recall_at_5:.2%} (ngưỡng {MIN_RECALL_AT_5:.0%}) | "
        f"MRR {metrics.mrr:.3f} | Trùng mục {metrics.duplicate_section_rate_at_5:.2%} | "
        f"Lời giải {metrics.solution_chunks}"
    )
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = RESULTS / f"ontap-rag-{courseid}-{stamp}.json"
    report = {
        "courseid": courseid,
        "top_k": top_k,
        "query_count": len(queries),
        "passed": metrics.passed,
        "metrics": asdict(metrics),
        "queries": [asdict(result) for result in results],
    }
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    typer.echo(f"Đã ghi kết quả vào {path}")
    if not metrics.passed:
        raise typer.Exit(1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    typer.run(run)
