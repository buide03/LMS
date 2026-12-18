"""Provider-neutral requests, responses, and conversation parts."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from lms.core.config import Effort, ProviderName

if TYPE_CHECKING:
    from lms.core.llm.errors import LLMError

DEFAULT_MAX_TOKENS = 16_000
DEFAULT_STREAM_MAX_TOKENS = 64_000


@dataclass(frozen=True)
class TextPart:
    text: str
    cache: bool = False


@dataclass(frozen=True)
class ImagePart:
    media_type: str
    data_b64: str


@dataclass(frozen=True)
class ToolCallPart:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResultPart:
    tool_call_id: str
    content: str | list[TextPart | ImagePart]
    is_error: bool = False


type MessagePart = TextPart | ImagePart | ToolCallPart | ToolResultPart
type SystemPrompt = str | Sequence[TextPart]
type UnfinishedStatus = Literal["canceled", "expired"]


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant", "system"]
    parts: Sequence[MessagePart]
    provider_state: dict[str, Any] | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True, kw_only=True)
class LLMRequest:
    task: str
    system: SystemPrompt
    messages: Sequence[Message]
    tools: Sequence[ToolSpec] | None = None
    output_model: type[BaseModel] | None = None
    effort: Effort | None = None
    max_tokens: int = DEFAULT_MAX_TOKENS
    ref: str | None = None
    include_reasoning: bool = False


@dataclass(frozen=True, kw_only=True)
class BatchRequest:
    custom_id: str
    system: SystemPrompt
    messages: Sequence[Message]
    tools: Sequence[ToolSpec] | None = None
    output_model: type[BaseModel] | None = None
    effort: Effort | None = None
    max_tokens: int = DEFAULT_MAX_TOKENS
    ref: str | None = None


@dataclass(frozen=True)
class Usage:
    """Token counts for one provider response.

    Input tokens processed without cache are counted in `input_tokens`.
    Cache reads and writes are separate input buckets. Long-TTL cache writes
    are a subset of all cache writes. Output tokens include reasoning tokens.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    reasoning_tokens: int = 0
    cache_creation_long_ttl_input_tokens: int = 0

    @property
    def total_input_tokens(self) -> int:
        """Count all input tokens, including cache reads and writes."""
        return (
            self.input_tokens
            + self.cache_read_input_tokens
            + self.cache_creation_input_tokens
        )


@dataclass(frozen=True, kw_only=True)
class LLMResponse:
    provider: ProviderName
    model: str
    request_id: str
    text: str
    tool_calls: list[ToolCallPart]
    stop: Literal["end_turn", "tool_use"]
    usage: Usage
    assistant_message: Message
    reasoning: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class BatchItemResult:
    status: Literal["succeeded", "errored", "canceled", "expired"]
    response: LLMResponse | None = None
    error: "LLMError | None" = None


@dataclass(frozen=True)
class StreamEvent:
    type: Literal["text_delta", "tool_input_delta"]
    delta: str
    call_id: str | None = None
