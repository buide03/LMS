from unittest.mock import Mock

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
