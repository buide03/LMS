"""Cross-encoder reranking for Vietnamese RAG chunks."""

from collections.abc import Sequence
from typing import Protocol

from lms.core.tracing import current_span

DEFAULT_BGE_RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"


class Reranker(Protocol):
    """Score passages in input order, with higher scores ranked first."""

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        """Return one relevance score per passage."""


class FakeReranker:
    """Assign tied scores so offline runs preserve the candidate order."""

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        return [0.0] * len(passages)


class BgeRerankerV2M3:
    """Load the BGE cross-encoder only when there are passages to score."""

    def __init__(
        self,
        model_name: str = DEFAULT_BGE_RERANKER_MODEL,
        *,
        device: str = "cpu",
        batch_size: int = 16,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.model_name = model_name
        self.device = device
        self.batch_size = batch_size
        self._model = None

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        step = current_span()
        if step and step.name == "rag.rerank":
            step.set(model_loaded=self._model is not None)
        if self._model is None:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as exc:
                raise RuntimeError(
                    "Thiếu thư viện sentence-transformers. "
                    "Cài đặt nhóm phụ thuộc rag bằng: uv sync --group rag"
                ) from exc
            self._model = CrossEncoder(self.model_name, device=self.device)
        scores = self._model.predict(
            [(query, passage) for passage in passages],
            batch_size=self.batch_size,
            show_progress_bar=False,
        )
        return [float(score) for score in scores]
