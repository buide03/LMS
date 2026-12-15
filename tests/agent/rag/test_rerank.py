import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lms.agent.rag import inference
from lms.agent.rag.rerank import BgeRerankerV2M3, FakeReranker


def test_fake_reranker_preserves_candidate_order() -> None:
    reranker = FakeReranker()
    assert reranker.score("truy vấn", ["a", "b"]) == [0.0, 0.0]
    assert reranker.score("truy vấn", []) == []


def test_bge_reranker_loads_once_and_scores_query_passage_pairs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = Mock()
    in_inference_mode = False

    @contextmanager
    def inference_mode():
        nonlocal in_inference_mode
        in_inference_mode = True
        try:
            yield
        finally:
            in_inference_mode = False

    def predict(*args, **kwargs):
        assert in_inference_mode
        return [2, 1]

    model.predict.side_effect = predict
    constructor = Mock(return_value=model)
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(CrossEncoder=constructor)
    )
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(inference_mode=inference_mode)
    )
    configure_threads = Mock()
    monkeypatch.setattr("lms.agent.rag.rerank.configure_cpu_threads", configure_threads)
    reranker = BgeRerankerV2M3()
    assert reranker.score("truy vấn", []) == []
    constructor.assert_not_called()

    for _ in range(2):
        assert reranker.score("truy vấn", ["a", "b"]) == [2.0, 1.0]
    constructor.assert_called_once_with(
        "BAAI/bge-reranker-v2-m3", device="cpu", max_length=512
    )
    configure_threads.assert_called_once()
    assert model.predict.call_count == 2
    model.predict.assert_called_with(
        [("truy vấn", "a"), ("truy vấn", "b")], batch_size=2, show_progress_bar=False
    )


def test_bge_reranker_reports_missing_optional_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(RuntimeError, match="uv sync --group rag"):
        BgeRerankerV2M3().score("truy vấn", ["a"])
    with pytest.raises(ValueError, match="max_length"):
        BgeRerankerV2M3(max_length=0)


def test_cpu_thread_count_is_configured_once(monkeypatch: pytest.MonkeyPatch) -> None:
    set_num_threads = Mock()
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(set_num_threads=set_num_threads)
    )
    monkeypatch.setattr(
        inference, "get_settings", lambda: SimpleNamespace(rag_torch_num_threads=3)
    )
    inference._configure_torch.cache_clear()
    try:
        inference.configure_cpu_threads()
        inference.configure_cpu_threads()
        set_num_threads.assert_called_once_with(3)
    finally:
        inference._configure_torch.cache_clear()
