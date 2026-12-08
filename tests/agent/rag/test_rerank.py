import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lms.agent.rag.rerank import BgeRerankerV2M3, FakeReranker


def test_fake_reranker_preserves_candidate_order() -> None:
    reranker = FakeReranker()
    assert reranker.score("truy vấn", ["a", "b"]) == [0.0, 0.0]
    assert reranker.score("truy vấn", []) == []


def test_bge_reranker_loads_once_and_scores_query_passage_pairs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = Mock()
    model.predict.return_value = [2, 1]
    constructor = Mock(return_value=model)
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(CrossEncoder=constructor)
    )
    reranker = BgeRerankerV2M3(batch_size=4)
    assert reranker.score("truy vấn", []) == []
    constructor.assert_not_called()

    for _ in range(2):
        assert reranker.score("truy vấn", ["a", "b"]) == [2.0, 1.0]
    constructor.assert_called_once_with("BAAI/bge-reranker-v2-m3", device="cpu")
    model.predict.assert_called_with(
        [("truy vấn", "a"), ("truy vấn", "b")], batch_size=4, show_progress_bar=False
    )


def test_bge_reranker_reports_missing_optional_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(RuntimeError, match="uv sync --group rag"):
        BgeRerankerV2M3().score("truy vấn", ["a"])
    with pytest.raises(ValueError, match="batch_size"):
        BgeRerankerV2M3(batch_size=0)
