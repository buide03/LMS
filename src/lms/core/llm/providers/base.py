"""Protocol shared by adapters and the router."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from lms.core.config import Effort
from lms.core.llm.errors import LLMBatchItemError, LLMError
from lms.core.llm.types import (
    BatchItemResult,
    LLMRequest,
    LLMResponse,
    StreamEvent,
    UnfinishedStatus,
)


@dataclass(frozen=True)
class ResolvedRequest:
    request: LLMRequest
    model: str
    effort: Effort


@dataclass(frozen=True)
class BatchResults:
    items: dict[str, BatchItemResult]
    missing_status: UnfinishedStatus | None = None
    missing_error: LLMBatchItemError | None = None


class ProviderStream(Protocol):
    def __iter__(self) -> Iterator[StreamEvent]: ...

    def get_final_message(self) -> LLMResponse: ...


class Provider(Protocol):
    def create(self, req: ResolvedRequest) -> LLMResponse: ...

    def stream(
        self, req: ResolvedRequest
    ) -> AbstractContextManager[ProviderStream]: ...

    def batch_submit(self, requests: Mapping[str, ResolvedRequest]) -> str: ...

    def batch_results(self, batch_id: str) -> BatchResults: ...

    def batch_cleanup(self, batch_id: str) -> None: ...


def batch_response[Raw](
    normalize: Callable[[Raw, str | None], LLMResponse],
    response: Raw,
    request_id: str | None,
) -> BatchItemResult:
    """An accepted batch item can finish with a model refusal or truncation."""
    try:
        return BatchItemResult("succeeded", response=normalize(response, request_id))
    except LLMError as exc:
        return BatchItemResult("succeeded", error=exc)
