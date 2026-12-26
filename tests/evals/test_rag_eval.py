from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from sqlalchemy.exc import OperationalError
from typer.testing import CliRunner

from evals.rag import rag_eval
from evals.run_evals import app


def test_rag_metrics_count_misses_and_ranks_beyond_five() -> None:
    metrics = rag_eval._metrics(
        [101, 102, 103, 104],
        [[101], [1, 102], [1, 2, 3, 4, 5, 103], []],
    )
    assert metrics.recall_at_5 == 0.5
    assert metrics.mrr == pytest.approx((1 + 0.5 + 1 / 6) / 4)


def test_rag_suite_warns_and_exits_zero_when_postgres_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = Mock()
    engine.connect.side_effect = OperationalError(None, None, OSError("unavailable"))
    monkeypatch.setattr(rag_eval, "get_engine", lambda: engine)
    result = CliRunner().invoke(app, ["--suite", "rag"])
    assert result.exit_code == 0
    assert "Không kết nối được PostgreSQL" in result.output


def test_rag_suite_fails_if_an_active_answer_leaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics = rag_eval.Metrics(0.0, 0.0)
    monkeypatch.setattr(
        "evals.run_evals.run_rag_eval",
        lambda **_: rag_eval.RagReport(21, metrics, metrics, 2, 1),
    )
    result = CliRunner().invoke(app, ["--suite", "rag"])
    assert result.exit_code == 1
    assert "Lời giải lọt khi đang làm bài: 1" in result.output


def test_rag_eval_collects_the_same_rankings_for_phoenix(monkeypatch) -> None:
    corpus = rag_eval._load_corpus()
    theory_rows = []
    solution_rows = []
    targets = {}
    for pack, solutions, queries in corpus:
        for anchor, query in queries.items():
            row_id = len(theory_rows) + 1
            theory_rows.append((row_id, pack.lesson_id, anchor, None))
            targets[query] = row_id
        for solution in solutions:
            solution_rows.append(
                (-(len(solution_rows) + 1), pack.lesson_id, None, solution.question_id)
            )

    session = MagicMock()
    session.return_value.__enter__.return_value.execute.return_value = (
        theory_rows + solution_rows
    )
    monkeypatch.setattr(rag_eval, "Session", session)
    monkeypatch.setattr(rag_eval, "ingest_lesson_pack", Mock())
    monkeypatch.setattr(rag_eval, "_fts_query", lambda _filters, query: query)
    monkeypatch.setattr(
        rag_eval,
        "_read_candidates",
        lambda _engine, query: [SimpleNamespace(id=targets[query])],
    )
    monkeypatch.setattr(
        rag_eval,
        "retrieve",
        lambda query, **_: (
            [SimpleNamespace(chunk_id=targets[query])] if query in targets else []
        ),
    )
    query_results = []
    report = rag_eval._evaluate(MagicMock(), 100, query_results)

    assert len(query_results) == report.query_count == len(theory_rows)
    assert report.fts == report.hybrid == rag_eval.Metrics(1.0, 1.0)
    assert report.attempt_count == len(solution_rows)
    assert report.answer_leaks == 0
    for query in query_results:
        assert (
            query.fts_anchors
            == query.hybrid_anchors
            == [(query.lesson_id, query.anchor)]
        )
        assert query.fts_rank == query.hybrid_rank == 1
        assert query.started_at <= query.ended_at
