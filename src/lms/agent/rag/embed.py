"""Embedding interfaces and implementations for Vietnamese RAG chunks."""

from __future__ import annotations

import hashlib
import math
import struct
from collections.abc import Sequence
from threading import Lock
from typing import Any, Protocol, runtime_checkable

from lms.agent.rag.inference import configure_cpu_threads
from lms.agent.rag.models import EMBEDDING_DIM
from lms.core.tracing import current_span

DEFAULT_BGE_M3_MODEL = "BAAI/bge-m3"


class EmbeddingError(RuntimeError):
    """Raised when an embedding backend cannot be initialized or returns bad data."""


@runtime_checkable
class Embedder(Protocol):
    """Protocol for dense text embedders returning 1024-dimensional vectors."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a sequence of texts into fixed-width float vectors."""


def _hash_to_unit_vector(text: str, dim: int) -> list[float]:
    raw: list[float] = []
    block_idx = 0
    encoded = text.encode("utf-8")
    while len(raw) < dim:
        digest = hashlib.sha256(block_idx.to_bytes(4, "big") + b":" + encoded).digest()
        for offset in range(0, len(digest), 4):
            if len(raw) >= dim:
                break
            (value,) = struct.unpack(">I", digest[offset : offset + 4])
            # Map uint32 uniformly to [-1.0, 1.0].
            raw.append((value / 2147483647.5) - 1.0)
        block_idx += 1

    norm = math.sqrt(sum(x * x for x in raw))
    if norm == 0.0:
        unit = [0.0] * dim
        unit[0] = 1.0
        return unit
    return [x / norm for x in raw]


class FakeEmbedder:
    """Deterministic hash-based 1024-d embedder for offline tests."""

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        if dim <= 0:
            raise ValueError("Embedding dimension must be positive")
        self.dim = dim
        self.call_count = 0
        self.embedded_texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        items = list(texts)
        if not items:
            return []
        self.call_count += 1
        self.embedded_texts.extend(items)
        return [_hash_to_unit_vector(text, self.dim) for text in items]


class BgeM3Embedder:
    """Lazy-loading CPU embedder backed by sentence-transformers (BAAI/bge-m3)."""

    def __init__(
        self,
        model_name: str = DEFAULT_BGE_M3_MODEL,
        *,
        device: str = "cpu",
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        dim: int = EMBEDDING_DIM,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        if dim <= 0:
            raise ValueError("dim must be positive")
        self.model_name = model_name
        self.device = device
        self.batch_size = batch_size
        self.normalize_embeddings = normalize_embeddings
        self.dim = dim
        self._model: Any = None
        self._load_lock = Lock()

    def _load_model(self) -> Any:
        with self._load_lock:
            step = current_span()
            if step and step.name == "rag.embed":
                step.set(model_loaded=self._model is not None)
            if self._model is None:
                try:
                    from sentence_transformers import SentenceTransformer

                    if self.device == "cpu":
                        configure_cpu_threads()
                except ImportError as exc:
                    raise EmbeddingError(
                        "Thiếu thư viện sentence-transformers. "
                        "Cài đặt nhóm phụ thuộc rag bằng: uv sync --group rag"
                    ) from exc
                self._model = SentenceTransformer(self.model_name, device=self.device)
            return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        items = list(texts)
        if not items:
            return []
        model = self._load_model()
        encoded = model.encode(
            items,
            batch_size=self.batch_size,
            normalize_embeddings=self.normalize_embeddings,
            show_progress_bar=False,
        )
        vectors = [[float(component) for component in row] for row in encoded]
        if len(vectors) != len(items):
            raise EmbeddingError(
                f"Expected {len(items)} embeddings, got {len(vectors)}"
            )
        for vector in vectors:
            if len(vector) != self.dim:
                raise EmbeddingError(
                    f"Expected {self.dim}-dimensional embedding, got {len(vector)}"
                )
        return vectors
