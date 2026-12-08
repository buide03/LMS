"""The project's Claude SDK interface and usage accounting."""

import logging
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from re import fullmatch
from typing import Literal

import anthropic
from anthropic.lib.streaming import BetaMessageStream, BetaMessageStreamEvent
from anthropic.types.beta import (
    BetaJSONOutputFormatParam,
    BetaMessageParam,
    BetaTextBlockParam,
    BetaToolParam,
)
from anthropic.types.beta import (
    BetaMessage as Message,
)
from anthropic.types.beta.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.beta.messages import BetaMessageBatchResult as Result
from anthropic.types.beta.messages.batch_create_params import Request
from pydantic import BaseModel, ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from lms.core.config import Effort, get_settings
from lms.core.db import get_session
from lms.core.models import LLMBatch, LLMUsage

FALLBACK_BETA = "server-side-fallback-2026-07-01"
DEFAULT_MAX_TOKENS = 16000
DEFAULT_STREAM_MAX_TOKENS = 64000
type SystemPrompt = str | Sequence[BetaTextBlockParam]

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """A Claude operation could not be completed."""


class LLMRefusal(LLMError):
    def __init__(self, category: str | None, explanation: str | None) -> None:
        self.category = category
        self.explanation = explanation
        super().__init__("Claude declined the request")


class LLMTruncated(LLMError):
    """Claude reached the requested output token limit."""


class LLMAPIError(LLMError):
    def __init__(self, status_code: int, request_id: str | None) -> None:
        self.status_code = status_code
        self.request_id = request_id
        super().__init__(
            f"Claude API returned HTTP {status_code} (request ID: {request_id})"
        )


class LLMRateLimitError(LLMAPIError):
    """The Claude API rate limit was reached."""


class LLMConnectionError(LLMError):
    """The Claude API could not be reached."""


class LLMParseError(LLMError):
    """The structured response could not be validated."""


class LLMBatchError(LLMError):
    """The batch could not be associated with its locally stored metadata."""


class LLMBatchItemError(LLMError):
    """Claude returned an API error for an individual batch request."""

    def __init__(self, error_type: str, detail: str, request_id: str | None) -> None:
        self.error_type = error_type
        self.detail = detail
        self.request_id = request_id
        super().__init__(
            f"Claude batch item returned {error_type} (request ID: {request_id})"
        )


class LLMBatchItemNotCompleted(LLMError):
    """A canceled or expired batch request can be considered for resubmission."""

    def __init__(self, status: Literal["canceled", "expired"]) -> None:
        self.status = status
        super().__init__(f"Claude batch item was {status}")


@dataclass(frozen=True, kw_only=True)
class BatchRequest:
    custom_id: str
    system: SystemPrompt
    messages: Sequence[BetaMessageParam]
    tools: Sequence[BetaToolParam] | None = None
    output_format: BetaJSONOutputFormatParam | None = None
    effort: Effort | None = None
    max_tokens: int = DEFAULT_MAX_TOKENS
    ref: str | None = None


@lru_cache
def _get_client() -> anthropic.Anthropic:
    key = get_settings().anthropic_api_key
    if key is None:
        raise LLMError("ANTHROPIC_API_KEY is required to call Claude")
    return anthropic.Anthropic(api_key=key.get_secret_value())


@contextmanager
def _sdk_errors() -> Iterator[None]:
    try:
        yield
    except anthropic.RateLimitError as exc:
        raise LLMRateLimitError(exc.status_code, exc.request_id) from None
    except anthropic.APIStatusError as exc:
        raise LLMAPIError(exc.status_code, exc.request_id) from None
    except anthropic.APIConnectionError:
        raise LLMConnectionError("Connection to the Claude API failed") from None
    except anthropic.AnthropicError:
        raise LLMError("The Claude SDK could not complete the operation") from None


def _message_params(
    task: str,
    *,
    system: SystemPrompt,
    messages: Sequence[BetaMessageParam],
    tools: Sequence[BetaToolParam] | None,
    output_format: BetaJSONOutputFormatParam | None,
    effort: Effort | None,
    max_tokens: int,
    streaming: bool = False,
) -> MessageCreateParamsNonStreaming:
    if not messages or messages[-1]["role"] != "user":
        raise ValueError("Claude messages must end with a user turn")

    settings = get_settings()
    params = MessageCreateParamsNonStreaming(
        model=settings.llm_model,
        system=system,
        messages=messages,
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        output_config={"effort": effort or settings.effort_for(task)},
    )
    if output_format is not None:
        params["output_config"]["format"] = output_format
    if tools:
        client_tools = [BetaToolParam(**tool) for tool in tools]
        for tool in client_tools:
            tool["strict"] = True
            if streaming:
                tool["eager_input_streaming"] = True
        params["tools"] = client_tools
        params["tool_choice"] = {"type": "auto"}
    return params


def _usage_values(
    task: str,
    message: Message,
    *,
    ref: str | None,
    batch_id: str | None = None,
    request_id: str | None = None,
) -> dict[str, str | int | Decimal | None]:
    usage = message.usage
    cache_creation = usage.cache_creation_input_tokens or 0
    cache_read = usage.cache_read_input_tokens or 0
    cache_creation_1h = (
        usage.cache_creation.ephemeral_1h_input_tokens if usage.cache_creation else 0
    )
    pricing = get_settings().llm_pricing
    estimated_cost = (
        usage.input_tokens * pricing.input_per_mtok
        + usage.output_tokens * pricing.output_per_mtok
        + (cache_creation - cache_creation_1h) * pricing.cache_creation_5m_per_mtok
        + cache_creation_1h * pricing.cache_creation_1h_per_mtok
        + cache_read * pricing.cache_read_per_mtok
    ) / 1_000_000
    if batch_id is not None:
        estimated_cost *= pricing.batch_multiplier
    return {
        "task": task,
        "ref": ref,
        "model": message.model,
        "request_id": request_id or message.id,
        "batch_id": batch_id,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_creation_input_tokens": cache_creation,
        "cache_read_input_tokens": cache_read,
        "stop_reason": message.stop_reason,
        "cost_usd_est": estimated_cost,
    }


def _record_response(
    task: str, message: Message, ref: str | None, request_id: str | None
) -> None:
    values = _usage_values(task, message, ref=ref, request_id=request_id)
    try:
        with get_session() as session, session.begin():
            session.add(LLMUsage(**values))
    except SQLAlchemyError as exc:
        logger.error(
            "Failed to record LLM usage task=%s ref=%s request_id=%s "
            "input_tokens=%s output_tokens=%s cache_creation_input_tokens=%s "
            "cache_read_input_tokens=%s error_type=%s",
            task,
            ref,
            values["request_id"],
            values["input_tokens"],
            values["output_tokens"],
            values["cache_creation_input_tokens"],
            values["cache_read_input_tokens"],
            type(exc).__name__,
        )


def _check_stop(message: Message) -> Message:
    if message.stop_reason == "refusal":
        details = message.stop_details
        raise LLMRefusal(
            details.category if details else None,
            details.explanation if details else None,
        )
    if message.stop_reason == "max_tokens":
        raise LLMTruncated("Claude reached max_tokens")
    if message.stop_reason in ("end_turn", "tool_use"):
        return message
    raise LLMError(f"Claude stopped unexpectedly: {message.stop_reason}")


def create(
    task: str,
    *,
    system: SystemPrompt,
    messages: Sequence[BetaMessageParam],
    tools: Sequence[BetaToolParam] | None = None,
    output_format: BetaJSONOutputFormatParam | None = None,
    effort: Effort | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    ref: str | None = None,
) -> Message:
    params = _message_params(
        task,
        system=system,
        messages=messages,
        tools=tools,
        output_format=output_format,
        effort=effort,
        max_tokens=max_tokens,
    )
    with _sdk_errors():
        message = _get_client().beta.messages.create(
            **params, betas=[FALLBACK_BETA], fallbacks="default"
        )
    _record_response(task, message, ref, getattr(message, "_request_id", None))
    return _check_stop(message)


def parse[Output: BaseModel](
    task: str,
    *,
    system: SystemPrompt,
    messages: Sequence[BetaMessageParam],
    output_model: type[Output],
    effort: Effort | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    ref: str | None = None,
) -> Output:
    """Validate JSON after recording usage and handling refusal or truncation."""
    message = create(
        task,
        system=system,
        messages=messages,
        output_format={
            "type": "json_schema",
            "schema": anthropic.transform_schema(output_model),
        },
        effort=effort,
        max_tokens=max_tokens,
        ref=ref,
    )
    return _parse_message(message, output_model)


def _parse_message[Output: BaseModel](
    message: Message, output_model: type[Output]
) -> Output:
    output = "".join(block.text for block in message.content if block.type == "text")
    try:
        return output_model.model_validate_json(output)
    except ValidationError:
        raise LLMParseError(
            f"Claude response did not match {output_model.__name__}"
        ) from None


class LLMStream:
    def __init__(self, source: BetaMessageStream, task: str, ref: str | None) -> None:
        self._source = source
        self._task = task
        self._ref = ref
        self._final_message: Message | None = None

    def __iter__(self) -> Iterator[BetaMessageStreamEvent]:
        with _sdk_errors():
            yield from self._source

    @property
    def text_stream(self) -> Iterator[str]:
        with _sdk_errors():
            yield from self._source.text_stream

    def get_final_message(self) -> Message:
        if self._final_message is None:
            with _sdk_errors():
                message = self._source.get_final_message()
            _record_response(self._task, message, self._ref, self._source.request_id)
            self._final_message = message
        return _check_stop(self._final_message)


@contextmanager
def stream(
    task: str,
    *,
    system: SystemPrompt,
    messages: Sequence[BetaMessageParam],
    tools: Sequence[BetaToolParam] | None = None,
    output_format: BetaJSONOutputFormatParam | None = None,
    effort: Effort | None = None,
    max_tokens: int = DEFAULT_STREAM_MAX_TOKENS,
    ref: str | None = None,
) -> Iterator[LLMStream]:
    params = _message_params(
        task,
        system=system,
        messages=messages,
        tools=tools,
        output_format=output_format,
        effort=effort,
        max_tokens=max_tokens,
        streaming=True,
    )
    with (
        _sdk_errors(),
        _get_client().beta.messages.stream(
            **params, betas=[FALLBACK_BETA], fallbacks="default"
        ) as source,
    ):
        wrapped = LLMStream(source, task, ref)
        yield wrapped
        if wrapped._final_message is None:
            wrapped.get_final_message()


def batch_submit(task: str, requests: list[BatchRequest]) -> str:
    """Submit a batch and keep its task and references for later accounting."""
    refs = {request.custom_id: request.ref for request in requests}
    if not refs or len(refs) != len(requests):
        raise ValueError("A batch requires at least one request and unique custom IDs")
    if any(not fullmatch(r"[a-zA-Z0-9_-]{1,64}", custom_id) for custom_id in refs):
        raise ValueError("Batch custom IDs must match [a-zA-Z0-9_-]{1,64}")

    batch_requests = [
        Request(
            custom_id=request.custom_id,
            params=_message_params(
                task,
                system=request.system,
                messages=request.messages,
                tools=request.tools,
                output_format=request.output_format,
                effort=request.effort,
                max_tokens=request.max_tokens,
            ),
        )
        for request in requests
    ]
    # The Messages Batches API rejects a fallbacks parameter on an item.
    with _sdk_errors():
        batch = _get_client().beta.messages.batches.create(requests=batch_requests)
    try:
        with get_session() as session, session.begin():
            session.add(LLMBatch(id=batch.id, task=task, refs=refs))
    except SQLAlchemyError as exc:
        raise LLMBatchError(
            f"Claude accepted batch {batch.id}, but saving its metadata failed"
        ) from exc
    return batch.id


def batch_results(batch_id: str) -> dict[str, Result]:
    """Read results by custom ID and account for returned messages exactly once."""
    with get_session() as session:
        batch = session.get(LLMBatch, batch_id)
        if batch is None:
            raise LLMBatchError(f"No local metadata for Claude batch {batch_id}")
        task, refs = batch.task, batch.refs

    results: dict[str, Result] = {}
    rows = []
    with (
        _sdk_errors(),
        closing(_get_client().beta.messages.batches.results(batch_id)) as entries,
    ):
        for entry in entries:
            if entry.custom_id not in refs or entry.custom_id in results:
                raise LLMBatchError(f"Unexpected custom ID in Claude batch {batch_id}")
            results[entry.custom_id] = entry.result
            if entry.result.type == "succeeded":
                rows.append(
                    _usage_values(
                        task,
                        entry.result.message,
                        ref=refs[entry.custom_id],
                        batch_id=batch_id,
                    )
                )
    if results.keys() != refs.keys():
        raise LLMBatchError(f"Incomplete results for Claude batch {batch_id}")
    if rows:
        statement = insert(LLMUsage).on_conflict_do_nothing(
            index_elements=[LLMUsage.batch_id, LLMUsage.request_id]
        )
        with get_session() as session, session.begin():
            session.execute(statement, rows)
    return results


def unwrap_batch_result(result: Result) -> Message:
    """Check an individual batch outcome before handing off its message."""
    if result.type == "succeeded":
        return _check_stop(result.message)
    if result.type == "errored":
        error = result.error.error
        raise LLMBatchItemError(error.type, error.message, result.error.request_id)
    raise LLMBatchItemNotCompleted(result.type)


def parse_batch_result[Output: BaseModel](
    result: Result, output_model: type[Output]
) -> Output:
    """Validate a successful batch response against its Pydantic model."""
    return _parse_message(unwrap_batch_result(result), output_model)
