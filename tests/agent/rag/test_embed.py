"""Tests for FakeEmbedder and lazy-loaded BgeM3Embedder."""

import math
import sys
from types import ModuleType

import pytest

from lms.agent.rag.embed import (
    EMBEDDING_DIM,
    BgeM3Embedder,
    Embedder,
    EmbeddingError,
    FakeEmbedder,
)


def test_fake_embedder_is_deterministic_normalized_and_1024_dim() -> None:
    embedder = FakeEmbedder()
    assert isinstance(embedder, Embedder)

    assert embedder.embed([]) == []
    assert embedder.call_count == 0

    vecs_1 = embedder.embed(["Số thập phân hữu hạn", "Phân số tối giản"])
    vecs_2 = embedder.embed(["Số thập phân hữu hạn"])

    assert embedder.call_count == 2
    assert len(vecs_1) == 2
    assert len(vecs_1[0]) == EMBEDDING_DIM
    assert len(vecs_1[1]) == EMBEDDING_DIM
    assert vecs_1[0] == vecs_2[0]
    assert vecs_1[0] != vecs_1[1]

    norm = math.sqrt(sum(x * x for x in vecs_1[0]))
    assert math.isclose(norm, 1.0, rel_tol=1e-6, abs_tol=1e-6)


def test_bge_m3_embedder_loads_model_lazily(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("lms.agent.rag.embed.configure_cpu_threads", lambda: None)
    created: list[tuple[str, str]] = []
    encode_calls: list[dict[str, object]] = []

    class _FakeSentenceTransformer:
        def __init__(self, model_name: str, device: str = "cpu") -> None:
            created.append((model_name, device))

        def encode(
            self,
            texts: list[str],
            *,
            batch_size: int,
            normalize_embeddings: bool,
            show_progress_bar: bool,
        ) -> list[list[float]]:
            encode_calls.append(
                {
                    "texts": texts,
                    "batch_size": batch_size,
                    "normalize_embeddings": normalize_embeddings,
                    "show_progress_bar": show_progress_bar,
                }
            )
            return [[0.25] * EMBEDDING_DIM for _ in texts]

    fake_module = ModuleType("sentence_transformers")
    fake_module.SentenceTransformer = _FakeSentenceTransformer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_module)

    embedder = BgeM3Embedder(batch_size=16)
    assert created == []
    assert embedder.embed([]) == []
    assert created == []

    first = embedder.embed(["a", "b"])
    second = embedder.embed(["c"])

    assert created == [("BAAI/bge-m3", "cpu")]
    assert len(encode_calls) == 2
    assert encode_calls[0]["batch_size"] == 16
    assert encode_calls[0]["normalize_embeddings"] is True
    assert encode_calls[0]["show_progress_bar"] is False
    assert len(first) == 2 and len(first[0]) == EMBEDDING_DIM
    assert len(second) == 1 and len(second[0]) == EMBEDDING_DIM


def test_bge_m3_embedder_raises_clear_error_when_dependency_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    embedder = BgeM3Embedder()
    with pytest.raises(EmbeddingError, match="sentence-transformers"):
        embedder.embed(["hello"])


def test_bge_m3_embedder_validates_output_dimension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("lms.agent.rag.embed.configure_cpu_threads", lambda: None)

    class _BadSentenceTransformer:
        def __init__(self, model_name: str, device: str = "cpu") -> None:
            pass

        def encode(self, texts: list[str], **kwargs: object) -> list[list[float]]:
            return [[1.0, 2.0] for _ in texts]

    fake_module = ModuleType("sentence_transformers")
    fake_module.SentenceTransformer = _BadSentenceTransformer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_module)

    embedder = BgeM3Embedder()
    with pytest.raises(EmbeddingError, match="1024-dimensional"):
        embedder.embed(["hello"])
