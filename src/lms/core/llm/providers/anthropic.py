"""Translate neutral requests to the Claude Messages and Message Batches APIs."""

from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from typing import Any

import anthropic
from anthropic.lib.streaming import BetaMessageStream
from anthropic.types.beta import BetaMessage

from lms.core.llm.errors import (
    FailureUsage,
    LLMAPIError,
    LLMBatchError,
    LLMBatchItemError,
    LLMBatchPending,
    LLMConnectionError,
    LLMError,
    LLMRateLimitError,
    LLMRefusal,
    LLMTruncated,
)
from lms.core.llm.providers.base import BatchResults, ResolvedRequest, batch_response
from lms.core.llm.types import (
    BatchItemResult,
    ImagePart,
    LLMResponse,
    Message,
    StreamEvent,
    TextPart,
    ToolCallPart,
    ToolResultPart,
    Usage,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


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


def _content(part: TextPart | ImagePart) -> dict[str, Any]:
    if isinstance(part, ImagePart):
        return {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": part.media_type,
                "data": part.data_b64,
            },
        }
    block = {"type": "text", "text": part.text}
    if part.cache:
        return {**block, "cache_control": {"type": "ephemeral"}}
    return block


def _replay_blocks(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Claude only accepts reasoning and client calls from the final model after
    # a mid-stream fallback. Keep the original items in provider_state.
    boundary = max(
        (index for index, block in enumerate(items) if block["type"] == "fallback"),
        default=0,
    )
    paired_ids = {block.get("tool_use_id") for block in items}
    discarded = {"thinking", "redacted_thinking", "connector_text", "tool_use"}
    return [
        block
        for index, block in enumerate(items)
        if index >= boundary
        or (
            block["type"] not in discarded
            and (block["type"] != "server_tool_use" or block.get("id") in paired_ids)
        )
    ]


def _message(message: Message) -> dict[str, Any]:
    if message.provider_state is not None:
        return {
            "role": "assistant",
            "content": _replay_blocks(message.provider_state["items"]),
        }
    blocks = []
    for part in message.parts:
        if isinstance(part, (TextPart, ImagePart)):
            if message.role == "system" and isinstance(part, ImagePart):
                raise ValueError("A system message must contain only text")
            blocks.append(_content(part))
        elif isinstance(part, ToolResultPart) and message.role == "user":
            content = part.content
            blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": part.tool_call_id,
                    "content": content
                    if isinstance(content, str)
                    else [_content(block) for block in content],
                    "is_error": part.is_error,
                }
            )
        elif isinstance(part, ToolCallPart) and message.role == "assistant":
            blocks.append(
                {
                    "type": "tool_use",
                    "id": part.id,
                    "name": part.name,
                    "input": part.arguments,
                }
            )
        else:
            raise ValueError(f"Invalid message part for {message.role} turn")
    return {"role": message.role, "content": blocks}


def _params(resolved: ResolvedRequest, *, streaming: bool = False) -> dict[str, Any]:
    req = resolved.request
    config: dict[str, Any] = {"effort": resolved.effort}
    if req.output_model is not None:
        config["format"] = {
            "type": "json_schema",
            "schema": anthropic.transform_schema(req.output_model),
        }
    params = {
        "model": resolved.model,
        "system": req.system
        if isinstance(req.system, str)
        else [_content(part) for part in req.system],
        "messages": [_message(message) for message in req.messages],
        "max_tokens": req.max_tokens,
        "thinking": {"type": "adaptive"},
        "output_config": config,
    }
    if req.include_reasoning:
        params["thinking"]["display"] = "summarized"
    if req.tools:
        params["tools"] = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
                "strict": True,
                **({"eager_input_streaming": True} if streaming else {}),
            }
            for tool in req.tools
        ]
        params["tool_choice"] = {"type": "auto"}
    return params


def _normalize(message: BetaMessage, request_id: str | None = None) -> LLMResponse:
    raw = message.usage
    usage = Usage(
        # Messages reports uncached input separately from cache reads and writes.
        input_tokens=raw.input_tokens,
        output_tokens=raw.output_tokens,
        cache_read_input_tokens=raw.cache_read_input_tokens or 0,
        cache_creation_input_tokens=raw.cache_creation_input_tokens or 0,
        cache_creation_long_ttl_input_tokens=(
            raw.cache_creation.ephemeral_1h_input_tokens if raw.cache_creation else 0
        ),
        reasoning_tokens=(
            raw.output_tokens_details.thinking_tokens
            if raw.output_tokens_details
            else 0
        ),
    )
    request_id = request_id or message.id
    stop = message.stop_reason
    if stop not in ("end_turn", "tool_use"):
        if stop == "refusal":
            details = message.stop_details
            error = LLMRefusal(
                details.category if details else None,
                details.explanation if details else None,
            )
        elif stop == "max_tokens":
            error = LLMTruncated("Claude reached max_tokens")
        else:
            error = LLMError(f"Claude stopped unexpectedly: {stop}")
        error.usage_metadata = FailureUsage(
            "anthropic", message.model, request_id, stop or "unknown", usage
        )
        raise error

    items = [
        block.model_dump(mode="json", by_alias=True, exclude_unset=True)
        for block in message.content
    ]
    parts = []
    for block in _replay_blocks(items):
        if block["type"] == "text":
            parts.append(TextPart(block["text"]))
        elif block["type"] == "tool_use":
            parts.append(ToolCallPart(block["id"], block["name"], block["input"]))
    return LLMResponse(
        provider="anthropic",
        model=message.model,
        request_id=request_id,
        text="".join(part.text for part in parts if isinstance(part, TextPart)),
        tool_calls=[part for part in parts if isinstance(part, ToolCallPart)],
        stop=stop,
        usage=usage,
        assistant_message=Message(
            "assistant", parts, {"provider": "anthropic", "items": items}
        ),
        reasoning="\n\n".join(
            block["thinking"]
            for block in items
            if block["type"] == "thinking" and block.get("thinking")
        )
        or None,
    )


class _Stream:
    def __init__(self, source: BetaMessageStream) -> None:
        self._source = source

    def __iter__(self) -> Iterator[StreamEvent]:
        calls = {}
        for event in self._source:
            if (
                event.type == "content_block_start"
                and event.content_block.type == "tool_use"
            ):
                calls[event.index] = event.content_block.id
            if event.type != "content_block_delta":
                continue
            if event.delta.type == "text_delta":
                yield StreamEvent("text_delta", event.delta.text)
            elif event.delta.type == "input_json_delta":
                yield StreamEvent(
                    "tool_input_delta", event.delta.partial_json, calls.get(event.index)
                )

    def get_final_message(self) -> LLMResponse:
        return _normalize(self._source.get_final_message(), self._source.request_id)


class AnthropicProvider:
    def __init__(self, key: str, *, client: anthropic.Anthropic | None = None) -> None:
        self._client = (
            client if client is not None else anthropic.Anthropic(api_key=key)
        )

    def create(self, req: ResolvedRequest) -> LLMResponse:
        with _sdk_errors():
            response = self._client.beta.messages.create(
                **_params(req), betas=[FALLBACK_BETA], fallbacks="default"
            )
        return _normalize(response, getattr(response, "_request_id", None))

    @contextmanager
    def stream(self, req: ResolvedRequest) -> Iterator[_Stream]:
        with (
            _sdk_errors(),
            self._client.beta.messages.stream(
                **_params(req, streaming=True),
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as source,
        ):
            yield _Stream(source)

    def batch_submit(self, requests: Mapping[str, ResolvedRequest]) -> str:
        # Neither the fallback parameter nor its beta header belongs on a batch.
        with _sdk_errors():
            batch = self._client.beta.messages.batches.create(
                requests=[
                    {"custom_id": custom_id, "params": _params(req)}
                    for custom_id, req in requests.items()
                ]
            )
        return batch.id

    def batch_results(self, batch_id: str) -> BatchResults:
        results = {}
        with (
            _sdk_errors(),
            closing(self._batch_entries(batch_id)) as entries,
        ):
            for entry in entries:
                if entry.custom_id in results:
                    raise LLMBatchError(
                        f"Unexpected custom ID in Claude batch {batch_id}"
                    )
                result = entry.result
                if result.type == "succeeded":
                    item = batch_response(_normalize, result.message, None)
                elif result.type == "errored":
                    item = BatchItemResult(
                        "errored",
                        error=LLMBatchItemError(
                            result.error.error.type,
                            result.error.error.message,
                            result.error.request_id,
                        ),
                    )
                else:
                    item = BatchItemResult(result.type)
                results[entry.custom_id] = item
        return BatchResults(results)

    def _batch_entries(self, batch_id: str):
        try:
            return self._client.beta.messages.batches.results(batch_id)
        except anthropic.AnthropicError as exc:
            if (
                type(exc) is anthropic.AnthropicError
                and str(exc).startswith(
                    "No `results_url` for the given batch; Has it finished processing?"
                )
                and str(exc).endswith((" in_progress", " canceling"))
            ):
                raise LLMBatchPending(
                    f"Claude batch {batch_id} is not finished"
                ) from exc
            raise

    def batch_cleanup(self, batch_id: str) -> None:
        """No-op: Message Batches results expire on the provider's side."""
