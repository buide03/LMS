"""Calibrate the reading citation threshold for the open section."""

import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from evals.rag.ontap_eval import QUERIES, RESULTS, Query
from lms.agent.rag.ingest import load_lesson_pack
from lms.agent.rag.retrieve import RetrievedChunk, retrieve
from lms.agent.tutor.citations import MIN_CITATION_RERANK_SCORE
from lms.core.config import get_settings

TOP_K = 5
THRESHOLDS = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, MIN_CITATION_RERANK_SCORE)
MIN_PRECISION = 0.95


@dataclass(frozen=True, slots=True)
class QueryScores:
    query: Query
    positive_score: float | None
    negative_anchor: str | None
    negative_score: float | None


@dataclass(frozen=True, slots=True)
class ThresholdMetrics:
    threshold: float
    precision: float
    recall: float
    false_citations: int


def lesson_sections(directory: Path) -> dict[str, list[str]]:
    """Read the exported lesson and section order used by the Moodle importer."""
    paths = sorted(
        directory.glob("ontap-lt.*.json"),
        key=lambda path: [
            int(part) if part.isdecimal() else part
            for part in re.split(r"(\d+)", path.stem)
        ],
    )
    packs = [load_lesson_pack(path) for path in paths]
    return {
        pack.lesson_id: [section.anchor for section in pack.sections] for pack in packs
    }


def score_query(
    query: Query, anchors: list[str], chunks: list[RetrievedChunk]
) -> QueryScores:
    """Record the labeled section and its next neighbor, or previous at the end."""
    index = anchors.index(query.anchor)
    negative_anchor = None
    if len(anchors) > 1:
        negative_anchor = anchors[index + 1 if index + 1 < len(anchors) else index - 1]
    scores = {
        chunk.lesson_ref.anchor: chunk.score
        for chunk in chunks[:TOP_K]
        if chunk.lesson_id == query.lesson_id and chunk.source_type == "theory"
    }
    return QueryScores(
        query,
        scores.get(query.anchor),
        negative_anchor,
        scores.get(negative_anchor) if negative_anchor else None,
    )


def summarize(results: list[QueryScores]) -> list[ThresholdMetrics]:
    """Measure the proposed citation rule at each threshold."""
    rows = []
    for threshold in THRESHOLDS:
        true_citations = sum(
            item.positive_score is not None and item.positive_score >= threshold
            for item in results
        )
        false_citations = sum(
            item.negative_score is not None and item.negative_score >= threshold
            for item in results
        )
        rows.append(
            ThresholdMetrics(
                threshold,
                true_citations / ((true_citations + false_citations) or 1),
                true_citations / (len(results) or 1),
                false_citations,
            )
        )
    return rows


def recommend(rows: list[ThresholdMetrics]) -> float | None:
    """Return the lowest threshold meeting the precision target."""
    return min(
        (row.threshold for row in rows if row.precision >= MIN_PRECISION),
        default=None,
    )


def _display_score(score: float | None) -> str:
    return "không có trong top 5" if score is None else f"{score:.4f}"


def run(
    courseid: Annotated[
        int, typer.Option(min=1, help="Mã khoá học đã ingest ontap-lt.")
    ],
) -> None:
    """Đo điểm rerank của mục đang đọc trên bộ câu hỏi Ôn tập đã gán nhãn."""
    queries = [
        Query(**item) for item in json.loads(QUERIES.read_text(encoding="utf-8"))
    ]
    directory = get_settings().tutor_lesson_pack_dir
    sections = lesson_sections(directory)
    for query in queries:
        if query.anchor not in sections.get(query.lesson_id, []):
            raise typer.BadParameter(
                f"Thiếu mục {query.lesson_id}#{query.anchor} cho {query.id} trong {directory}. "
                "Kiểm tra TUTOR_LESSON_PACK_DIR."
            )

    lesson_order = list(sections)
    results = [
        score_query(
            query,
            sections[query.lesson_id],
            retrieve(
                query.query,
                courseid=courseid,
                scope="prior_lessons",
                source_types=["theory"],
                current_lesson_id=query.lesson_id,
                lesson_order=lesson_order,
                allowed_lesson_ids=lesson_order,
                finished_question_ids=[],
                top_k=TOP_K,
            ),
        )
        for query in queries
    ]
    rows = summarize(results)
    recommended = recommend(rows)
    negative_count = sum(item.negative_anchor is not None for item in results)

    typer.echo("Mã câu   Mục đúng và điểm   Mục khác cùng bài và điểm")
    for item in results:
        negative = (
            f"{item.negative_anchor} {_display_score(item.negative_score)}"
            if item.negative_anchor
            else "không có mẫu âm vì bài chỉ có một mục"
        )
        typer.echo(
            f"{item.query.id:<9}{item.query.anchor} "
            f"{_display_score(item.positive_score)} | {negative}"
        )
    typer.echo(f"Số mẫu dương {len(results)} | Số mẫu âm {negative_count}")
    typer.echo("Ngưỡng   Precision   Recall   Số dẫn sai")
    for row in rows:
        typer.echo(
            f"{row.threshold:<9.1f}{row.precision:<12.2%}"
            f"{row.recall:<9.2%}{row.false_citations}"
        )
    fallback_threshold = None
    if recommended is None:
        typer.echo(f"Không có ngưỡng đạt precision {MIN_PRECISION:.0%}.")
        baseline = next(
            row for row in rows if row.threshold == MIN_CITATION_RERANK_SCORE
        )
        fallback_threshold = min(
            row.threshold
            for row in rows
            if row.false_citations <= baseline.false_citations
        )
        typer.echo(
            f"Đề xuất ngưỡng {fallback_threshold:.1f}. Đây là ngưỡng thấp nhất có số mẫu âm "
            f"đạt ngưỡng không vượt mức tại ngưỡng chung {baseline.threshold:.1f} "
            f"({baseline.false_citations} mẫu)."
        )
    else:
        typer.echo(
            f"Ngưỡng thấp nhất đạt precision ≥ {MIN_PRECISION:.0%} là {recommended:.1f}."
        )

    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = RESULTS / f"current-section-threshold-{courseid}-{stamp}.json"
    report = {
        "courseid": courseid,
        "top_k": TOP_K,
        "query_count": len(results),
        "negative_count": negative_count,
        "min_precision": MIN_PRECISION,
        "recommended_threshold": recommended,
        "fallback_threshold": fallback_threshold,
        "metrics": [asdict(row) for row in rows],
        "queries": [asdict(result) for result in results],
    }
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    typer.echo(f"Đã ghi kết quả vào {path}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    typer.run(run)
