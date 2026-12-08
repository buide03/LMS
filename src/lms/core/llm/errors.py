"""Provider-neutral failures and accounting metadata for terminal responses."""

from dataclasses import dataclass

from lms.core.config import ProviderName
from lms.core.llm.types import UnfinishedStatus, Usage


@dataclass(frozen=True)
class FailureUsage:
    provider: ProviderName
    model: str
    request_id: str
    stop_reason: str
    usage: Usage


class LLMError(Exception):
    """An LLM operation could not be completed."""

    usage_metadata: FailureUsage | None = None


class LLMRefusal(LLMError):
    def __init__(self, category: str | None, explanation: str | None) -> None:
        self.category = category
        self.explanation = explanation
        super().__init__("The model declined the request")


class LLMTruncated(LLMError):
    """The model reached the requested output token limit."""


class LLMAPIError(LLMError):
    def __init__(self, status_code: int, request_id: str | None) -> None:
        self.status_code = status_code
        self.request_id = request_id
        super().__init__(
            f"LLM API returned HTTP {status_code} (request ID: {request_id})"
        )


class LLMRateLimitError(LLMAPIError):
    """The provider's API rate limit was reached."""


class LLMConnectionError(LLMError):
    """The provider's API could not be reached."""


class LLMParseError(LLMError):
    """The structured response could not be validated."""


class LLMBatchError(LLMError):
    """A batch could not be matched with its locally stored metadata."""


class LLMBatchPending(LLMBatchError):
    """A submitted batch is still processing and can be polled again."""


class LLMBatchItemError(LLMError):
    def __init__(self, error_type: str, detail: str, request_id: str | None) -> None:
        self.error_type = error_type
        self.detail = detail
        self.request_id = request_id
        super().__init__(
            f"LLM batch item returned {error_type} (request ID: {request_id})"
        )


class LLMBatchItemNotCompleted(LLMError):
    def __init__(self, status: UnfinishedStatus) -> None:
        self.status = status
        super().__init__(f"LLM batch item was {status}")
