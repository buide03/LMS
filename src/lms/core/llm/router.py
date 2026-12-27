"""Resolve task configuration, keep conversations pinned, and account for calls."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from re import fullmatch
from typing import cast
from uuid import uuid4

from pydantic import BaseModel, SecretStr, ValidationError

from lms.core import tracing
from lms.core.config import Effort, ProviderName, get_settings
from lms.core.llm import usage
from lms.core.llm.errors import (
    FailureUsage,
    LLMAPIError,
    LLMBatchError,
    LLMBatchItemNotCompleted,
    LLMError,
    LLMParseError,
    LLMRefusal,
)
from lms.core.llm.providers.anthropic import AnthropicProvider
from lms.core.llm.providers.base import Provider, ResolvedRequest
from lms.core.llm.providers.openai import OpenAIProvider
from lms.core.llm.types import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_STREAM_MAX_TOKENS,
    BatchItemResult,
    BatchRequest,
    ImagePart,
    LLMRequest,
    LLMResponse,
    Message,
    StreamEvent,
    SystemPrompt,
    TextPart,
    ToolSpec,
    Usage,
)

_STATELESS_TASKS = frozenset({"ocr", "question_extraction", "kc", "eval_judge"})


@lru_cache(maxsize=2)
def _client(provider: ProviderName, key: SecretStr) -> Provider:
    if provider == "anthropic":
        return AnthropicProvider(key.get_secret_value())
    return OpenAIProvider(key.get_secret_value())


def _provider(name: ProviderName) -> Provider:
    key = getattr(get_settings(), f"{name}_api_key")
    if key is None or not key.get_secret_value().strip():
        raise LLMError(f"{name.upper()}_API_KEY is required to call {name}")
    return _client(name, key)


def _resolve(request: LLMRequest, provider: ProviderName) -> ResolvedRequest:
    settings = get_settings()
    model = getattr(settings, f"{provider}_model")
    if not model or not model.strip():
        raise LLMError(f"{provider.upper()}_MODEL is required to call {provider}")
    return ResolvedRequest(
        request, model, request.effort or settings.effort_for(request.task)
    )


def _routes(request: LLMRequest, override: ProviderName | None) -> list[ProviderName]:
    if not request.messages or request.messages[-1].role == "assistant":
        raise ValueError("Messages must end with a user or system turn")
    pinned: ProviderName | None = None
    for message in request.messages:
        if message.provider_state is None:
            continue
        owner = message.provider_state.get("provider")
        if message.role != "assistant" or owner not in ("anthropic", "openai"):
            raise LLMError("Invalid provider state on a conversation message")
        if (pinned and owner != pinned) or (override and owner != override):
            raise LLMError("Cannot change providers during a conversation")
        pinned = cast(ProviderName, owner)
    settings = get_settings()
    selected = (
        pinned
        or override
        or settings.llm_provider_by_task.get(
            request.task, settings.llm_default_provider
        )
    )
    if (
        override is None
        and settings.llm_cross_provider_fallback
        and request.task in _STATELESS_TASKS
        and not request.tools
        and len(request.messages) == 1
        and request.messages[0].role == "user"
        and all(
            isinstance(part, (TextPart, ImagePart))
            for part in request.messages[0].parts
        )
    ):
        return [selected, "openai" if selected == "anthropic" else "anthropic"]
    return [selected]


def _can_fallback(error: LLMError) -> bool:
    return isinstance(error, LLMRefusal) or (
        isinstance(error, LLMAPIError) and 500 <= error.status_code < 600
    )


def _record_failure(
    resolved: ResolvedRequest,
    provider: ProviderName,
    error: LLMError,
    *,
    include_http_error: bool,
) -> FailureUsage | None:
    metadata = error.usage_metadata
    if metadata is None and include_http_error and isinstance(error, LLMAPIError):
        metadata = FailureUsage(
            provider,
            resolved.model,
            error.request_id or uuid4().hex,
            "api_error",
            Usage(),
        )
    if metadata is not None:
        usage.record_usage(resolved.request.task, metadata, resolved.request.ref)
    return metadata


@contextmanager
def _call_span(resolved: ResolvedRequest, provider: ProviderName):
    task = resolved.request.task
    trace = tracing.current_trace()
    if trace and task in ("tutor_chat", "tutor_explain"):
        trace.fields.update(provider=provider, model=resolved.model)
    if trace and trace.agent in ("content", "teacher_upload"):
        trace.record_llm_round()
        if trace.agent == "content":
            # Content steps aggregate calls rather than collecting per-item spans.
            yield None
            return
    with tracing.span(
        "llm.call",
        task=task,
        provider=provider,
        model=resolved.model,
        effort=resolved.effort,
        round=tracing.llm_round.get(),
    ) as step:
        yield step


def create(
    task: str,
    *,
    system: SystemPrompt,
    messages: Sequence[Message],
    tools: Sequence[ToolSpec] | None = None,
    output_model: type[BaseModel] | None = None,
    effort: Effort | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    ref: str | None = None,
    provider: ProviderName | None = None,
    on_usage: Callable[[Usage], None] | None = None,
    include_reasoning: bool = False,
) -> LLMResponse:
    request = LLMRequest(
        task=task,
        system=system,
        messages=messages,
        tools=tools,
        output_model=output_model,
        effort=effort,
        max_tokens=max_tokens,
        ref=ref,
        include_reasoning=include_reasoning,
    )
    routes = _routes(request, provider)
    for attempt, name in enumerate(routes):
        resolved = _resolve(request, name)
        with _call_span(resolved, name) as step:
            try:
                response = _provider(name).create(resolved)
            except LLMError as exc:
                if step:
                    step.status = "error"
                    step.error_type = type(exc).__name__
                retry = attempt + 1 < len(routes) and _can_fallback(exc)
                metadata = _record_failure(
                    resolved, name, exc, include_http_error=retry or attempt > 0
                )
                if on_usage is not None and metadata is not None:
                    on_usage(metadata.usage)
                if not retry:
                    raise
            else:
                usage.record_usage(task, response, ref)
                if on_usage is not None:
                    on_usage(response.usage)
                return response
    raise AssertionError("The router must pick at least one provider")


def _parse_message[Output: BaseModel](
    response: LLMResponse, output_model: type[Output]
) -> Output:
    try:
        return output_model.model_validate_json(response.text)
    except ValidationError:
        raise LLMParseError(
            f"LLM response did not match {output_model.__name__}"
        ) from None


def parse[Output: BaseModel](
    task: str,
    *,
    system: SystemPrompt,
    messages: Sequence[Message],
    output_model: type[Output],
    effort: Effort | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    ref: str | None = None,
    provider: ProviderName | None = None,
    on_usage: Callable[[Usage], None] | None = None,
) -> Output:
    """Validate JSON after recording usage and handling refusal or truncation."""
    response = create(
        task,
        system=system,
        messages=messages,
        output_model=output_model,
        effort=effort,
        max_tokens=max_tokens,
        ref=ref,
        provider=provider,
        on_usage=on_usage,
    )
    return _parse_message(response, output_model)


class LLMStream:
    def __init__(self, request: LLMRequest, routes: list[ProviderName]) -> None:
        self._events = self._consume(request, routes)
        self._exposed_event = False
        self._response: LLMResponse | None = None
        self._error: LLMError | None = None

    def _consume(
        self, request: LLMRequest, routes: list[ProviderName]
    ) -> Iterator[StreamEvent | None]:
        try:
            for attempt, name in enumerate(routes):
                resolved = _resolve(request, name)
                with _call_span(resolved, name) as step:
                    try:
                        with _provider(name).stream(resolved) as source:
                            yield None  # The provider has opened the stream.
                            yield from source
                            response = source.get_final_message()
                    except LLMError as exc:
                        if step:
                            step.status = "error"
                            step.error_type = type(exc).__name__
                        retry = (
                            not self._exposed_event
                            and attempt + 1 < len(routes)
                            and _can_fallback(exc)
                        )
                        _record_failure(
                            resolved, name, exc, include_http_error=retry or attempt > 0
                        )
                        if not retry:
                            raise
                    else:
                        usage.record_usage(request.task, response, request.ref)
                        self._response = response
                        return
        except LLMError as exc:
            self._error = exc

    def __iter__(self) -> Iterator[StreamEvent]:
        for event in self._events:
            if event is not None:
                self._exposed_event = True
                yield event
        self._raise_error()

    @property
    def text_stream(self) -> Iterator[str]:
        for event in self._events:
            if event is not None and event.type == "text_delta":
                self._exposed_event = True
                yield event.delta
        self._raise_error()

    def _raise_error(self) -> None:
        if self._error is not None:
            raise self._error

    def get_final_message(self) -> LLMResponse:
        for _ in self._events:
            pass
        self._raise_error()
        assert self._response is not None
        return self._response


@contextmanager
def stream(
    task: str,
    *,
    system: SystemPrompt,
    messages: Sequence[Message],
    tools: Sequence[ToolSpec] | None = None,
    output_model: type[BaseModel] | None = None,
    effort: Effort | None = None,
    max_tokens: int = DEFAULT_STREAM_MAX_TOKENS,
    ref: str | None = None,
    provider: ProviderName | None = None,
    include_reasoning: bool = False,
) -> Iterator[LLMStream]:
    request = LLMRequest(
        task=task,
        system=system,
        messages=messages,
        tools=tools,
        output_model=output_model,
        effort=effort,
        max_tokens=max_tokens,
        ref=ref,
        include_reasoning=include_reasoning,
    )
    wrapped = LLMStream(request, _routes(request, provider))
    try:
        next(wrapped._events, None)
        wrapped._raise_error()
        yield wrapped
        if wrapped._error is None:
            wrapped.get_final_message()
    finally:
        wrapped._events.close()


def batch_submit(
    task: str, requests: Sequence[BatchRequest], *, provider: ProviderName | None = None
) -> str:
    """Submit to a single provider and persist the result routing and references."""
    refs = {request.custom_id: request.ref for request in requests}
    if not refs or len(refs) != len(requests):
        raise ValueError("A batch requires at least one request and unique custom IDs")
    if any(not fullmatch(r"[a-zA-Z0-9_-]{1,64}", custom_id) for custom_id in refs):
        raise ValueError("Batch custom IDs must match [a-zA-Z0-9_-]{1,64}")
    resolved = {}
    selected = provider
    for item in requests:
        request = LLMRequest(
            task=task,
            system=item.system,
            messages=item.messages,
            tools=item.tools,
            output_model=item.output_model,
            effort=item.effort,
            max_tokens=item.max_tokens,
            ref=item.ref,
        )
        selected = _routes(request, selected)[0]
        resolved[item.custom_id] = _resolve(request, selected)
    assert selected is not None
    batch_id = _provider(selected).batch_submit(resolved)
    usage.store_batch(batch_id, selected, task, refs)
    return batch_id


def batch_results(batch_id: str) -> dict[str, BatchItemResult]:
    """Match results by custom ID and account for each returned message once."""
    name, task, refs = usage.load_batch(batch_id)
    batch = _provider(name).batch_results(batch_id)
    results = batch.items
    if results.keys() - refs.keys():
        raise LLMBatchError(f"Unexpected custom ID in LLM batch {batch_id}")
    missing = refs.keys() - results.keys()
    if missing:
        if batch.missing_error is not None:
            results.update(
                (custom_id, BatchItemResult("errored", error=batch.missing_error))
                for custom_id in missing
            )
        elif batch.missing_status is not None:
            results.update(
                (custom_id, BatchItemResult(batch.missing_status))
                for custom_id in missing
            )
        else:
            raise LLMBatchError(f"Incomplete results for LLM batch {batch_id}")
    rows = []
    trace_id = tracing.current_trace_id()
    for custom_id, item in results.items():
        outcome = item.response
        if item.error is not None:
            outcome = item.error.usage_metadata
        if outcome is not None:
            values = usage.usage_values(task, outcome, refs[custom_id], batch_id)
            if trace_id is not None:
                values["trace_id"] = trace_id
            rows.append(values)
    usage.record_batch_usage(rows)
    return results


def batch_cleanup(batch_id: str) -> None:
    """Clean up provider files only after the caller has saved the batch results."""
    name, _, _ = usage.load_batch(batch_id)
    _provider(name).batch_cleanup(batch_id)


def unwrap_batch_result(result: BatchItemResult) -> LLMResponse:
    """Return a successful response or raise the individual item's neutral error."""
    if result.error is not None:
        raise result.error
    if result.status in ("canceled", "expired"):
        raise LLMBatchItemNotCompleted(result.status)
    if result.status == "succeeded" and result.response is not None:
        return result.response
    raise LLMBatchError(f"Missing response details for {result.status} batch item")


def parse_batch_result[Output: BaseModel](
    result: BatchItemResult, output_model: type[Output]
) -> Output:
    return _parse_message(unwrap_batch_result(result), output_model)
