"""Cross-encoder reranking for Vietnamese RAG chunks."""

from collections.abc import Sequence
from threading import Lock
from typing import Protocol

from lms.agent.rag.inference import configure_cpu_threads
from lms.core.tracing import current_span

DEFAULT_BGE_RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"
DEFAULT_MAX_LENGTH = 512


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
        max_length: int = DEFAULT_MAX_LENGTH,
    ) -> None:
        if max_length <= 0:
            raise ValueError("max_length must be positive")
        self.model_name = model_name
        self.device = device
        self.max_length = max_length
        self._model = None
        self._load_lock = Lock()

    def _load_model(self):
        with self._load_lock:
            step = current_span()
            if step and step.name == "rag.rerank":
                step.set(model_loaded=self._model is not None)
            if self._model is None:
                from sentence_transformers import CrossEncoder

                if self.device == "cpu":
                    configure_cpu_threads()
                self._model = CrossEncoder(
                    self.model_name, device=self.device, max_length=self.max_length
                )
            return self._model

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        try:
            import torch

            model = self._load_model()
        except ImportError as exc:
            raise RuntimeError(
                "Thiếu thư viện sentence-transformers. "
                "Cài đặt nhóm phụ thuộc rag bằng: uv sync --group rag"
            ) from exc
        with torch.inference_mode():
            scores = model.predict(
                [(query, passage) for passage in passages],
                batch_size=len(passages),
                show_progress_bar=False,
            )
        return [float(score) for score in scores]
