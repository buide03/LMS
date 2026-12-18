"""Translate neutral requests to OpenAI Responses and Batch API inputs."""

import json
import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import openai
from openai.types.responses import Response, ResponseStreamEvent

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

_ENDPOINT = "/v1/responses"
_UNFINISHED = {"batch_expired": "expired", "batch_cancelled": "canceled"}
logger = logging.getLogger(__name__)


def _response_error(code: str | None, request_id: str | None) -> LLMError:
    if code == "rate_limit_exceeded":
        return LLMRateLimitError(429, request_id)
    if code == "server_error":
        return LLMAPIError(500, request_id)
    return LLMError("OpenAI could not complete the response")


@contextmanager
def _sdk_errors() -> Iterator[None]:
    try:
        yield
    except openai.RateLimitError as exc:
        raise LLMRateLimitError(exc.status_code, exc.request_id) from None
    except openai.APIStatusError as exc:
        raise LLMAPIError(exc.status_code, exc.request_id) from None
    except openai.APIConnectionError:
        raise LLMConnectionError("Connection to the OpenAI API failed") from None
    except openai.APIError as exc:
        raise _response_error(exc.code, None) from None
    except openai.OpenAIError:
        raise LLMError("The OpenAI SDK could not complete the operation") from None


def _content(part: TextPart | ImagePart) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"type": "input_text", "text": part.text}
    return {
        "type": "input_image",
        "image_url": f"data:{part.media_type};base64,{part.data_b64}",
        "detail": "high",
    }


def _items(message: Message) -> Iterator[dict[str, Any]]:
    if message.provider_state is not None:
        yield from message.provider_state["items"]
        return
    role = "developer" if message.role == "system" else message.role
    content = []
    for part in message.parts:
        if isinstance(part, TextPart):
            content.append(
                {"type": "output_text", "text": part.text, "annotations": []}
                if role == "assistant"
                else _content(part)
            )
            continue
        if isinstance(part, ImagePart) and role == "user":
            content.append(_content(part))
            continue
        if content:
            yield {"role": role, "content": content}
            content = []
        if isinstance(part, ToolResultPart) and role == "user":
            # The JSON envelope carries the success/error flag in Responses.
            yield {
                "type": "function_call_output",
                "call_id": part.tool_call_id,
                "output": part.content
                if isinstance(part.content, str)
                else [_content(block) for block in part.content],
            }
        elif isinstance(part, ToolCallPart) and role == "assistant":
            yield {
                "type": "function_call",
                "call_id": part.id,
                "name": part.name,
                "arguments": json.dumps(part.arguments, ensure_ascii=False),
            }
        else:
            raise ValueError(f"Invalid message part for {message.role} turn")
    if content:
        yield {"role": role, "content": content}


def _params(resolved: ResolvedRequest) -> dict[str, Any]:
    req = resolved.request
    instructions = (
        req.system
        if isinstance(req.system, str)
        else "\n".join(part.text for part in req.system)
    )
    params = {
        "model": resolved.model,
        "instructions": instructions,
        "input": [item for message in req.messages for item in _items(message)],
        "max_output_tokens": req.max_tokens,
        "reasoning": {"effort": resolved.effort},
        "store": False,
        "include": ["reasoning.encrypted_content"],
    }
    if req.include_reasoning:
        params["reasoning"]["summary"] = "auto"
    if req.output_model is not None:
        schema = openai.pydantic_function_tool(req.output_model)["function"][
            "parameters"
        ]
        params["text"] = {
            "format": {
                "type": "json_schema",
                "name": req.output_model.__name__,
                "schema": schema,
                "strict": True,
            }
        }
    if req.tools:
        params["tools"] = [
            {
                "type": "function",
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
                "strict": True,
            }
            for tool in req.tools
        ]
        params["tool_choice"] = "auto"
    return params


def _usage(response: Response) -> Usage:
    if response.usage is None:
        return Usage()
    raw = response.usage
    details = raw.input_tokens_details
    cached = details.cached_tokens
    writes = getattr(details, "cache_write_tokens", None) or 0
    write_details = details.cache_write_tokens_details
    # Responses reports total input. Both cache buckets are included in it.
    return Usage(
        input_tokens=raw.input_tokens - cached - writes,
        output_tokens=raw.output_tokens,
        cache_read_input_tokens=cached,
        cache_creation_input_tokens=writes,
        cache_creation_long_ttl_input_tokens=(
            write_details.ttl_12h_tokens if write_details else 0
        ),
        reasoning_tokens=raw.output_tokens_details.reasoning_tokens,
    )


def _terminal_error(response: Response, request_id: str) -> tuple[LLMError, str] | None:
    for item in response.output or []:
        if item.type == "message":
            for part in item.content:
                if part.type == "refusal":
                    return LLMRefusal(None, part.refusal), "refusal"
    if response.status == "incomplete" and response.incomplete_details:
        if response.incomplete_details.reason == "max_output_tokens":
            return LLMTruncated("OpenAI reached max_output_tokens"), "max_tokens"
        if response.incomplete_details.reason == "content_filter":
            return LLMRefusal("content_filter", None), "refusal"
    if response.status != "completed":
        if response.error:
            return _response_error(response.error.code, request_id), "api_error"
        return LLMError(f"OpenAI response ended with status {response.status}"), (
            response.status or "unknown"
        )
    return None


def _normalize(response: Response, request_id: str | None = None) -> LLMResponse:
    request_id = request_id or response.id
    usage = _usage(response)
    terminal = _terminal_error(response, request_id)
    if terminal is not None:
        error, stop = terminal
        error.usage_metadata = FailureUsage(
            "openai", response.model, request_id, stop, usage
        )
        raise error

    parts = []
    summaries = []
    for item in response.output:
        if item.type == "message":
            parts.extend(
                TextPart(part.text)
                for part in item.content
                if part.type == "output_text"
            )
        elif item.type == "reasoning":
            summaries.extend(part.text for part in item.summary or [] if part.text)
        elif item.type == "function_call":
            try:
                arguments = json.loads(item.arguments)
            except (TypeError, ValueError):
                arguments = None
            if not isinstance(arguments, dict):
                error = LLMError("OpenAI returned invalid function arguments")
                error.usage_metadata = FailureUsage(
                    "openai", response.model, request_id, "tool_use", usage
                )
                raise error
            parts.append(ToolCallPart(item.call_id, item.name, arguments))

    tool_calls = [part for part in parts if isinstance(part, ToolCallPart)]
    items = [
        item.model_dump(mode="json", by_alias=True, exclude_unset=True)
        for item in response.output
    ]
    return LLMResponse(
        provider="openai",
        model=response.model,
        request_id=request_id,
        text="".join(part.text for part in parts if isinstance(part, TextPart)),
        tool_calls=tool_calls,
        stop="tool_use" if tool_calls else "end_turn",
        usage=usage,
        assistant_message=Message(
            "assistant", parts, {"provider": "openai", "items": items}
        ),
        reasoning="\n\n".join(summaries) or None,
    )


class _Stream:
    def __init__(self, source: openai.Stream[ResponseStreamEvent]) -> None:
        self._source = source
        self._final: Response | None = None
        self._request_id = source.response.headers.get("x-request-id")

    def __iter__(self) -> Iterator[StreamEvent]:
        calls = {}
        for event in self._source:
            if (
                event.type == "response.output_item.added"
                and event.item.type == "function_call"
            ):
                calls[event.item.id] = event.item.call_id
            elif event.type == "response.output_text.delta":
                yield StreamEvent("text_delta", event.delta)
            elif event.type == "response.function_call_arguments.delta":
                yield StreamEvent(
                    "tool_input_delta", event.delta, calls.get(event.item_id)
                )
            elif event.type in (
                "response.completed",
                "response.incomplete",
                "response.failed",
            ):
                self._final = event.response
            elif event.type == "error":
                raise _response_error(event.code, self._request_id)

    def get_final_message(self) -> LLMResponse:
        if self._final is None:
            raise LLMConnectionError("The OpenAI stream ended before a final response")
        return _normalize(self._final, self._request_id)


def _batch_item(entry: dict[str, Any]) -> BatchItemResult:
    result = entry.get("response") or {}
    body = result.get("body") or {}
    error = entry.get("error") or body.get("error") or {}
    status = result.get("status_code")
    request_id = result.get("request_id")
    code = error.get("code")
    if code in _UNFINISHED:
        return BatchItemResult(_UNFINISHED[code])
    if status is not None and 200 <= status < 300:
        # Older result files do not include cache writes. The SDK's strict
        # validation of batch JSON requires the field, unlike its HTTP parser.
        if raw_usage := body.get("usage"):
            raw_usage["input_tokens_details"].setdefault("cache_write_tokens", 0)
        return batch_response(_normalize, Response.model_validate(body), request_id)
    return BatchItemResult(
        "errored",
        error=LLMBatchItemError(
            code or error.get("type") or f"http_{status}",
            error.get("message", ""),
            request_id,
        ),
    )


class OpenAIProvider:
    def __init__(self, key: str, *, client: openai.OpenAI | None = None) -> None:
        self._client = client if client is not None else openai.OpenAI(api_key=key)

    def create(self, req: ResolvedRequest) -> LLMResponse:
        with _sdk_errors():
            response = self._client.responses.create(**_params(req))
        return _normalize(response, getattr(response, "_request_id", None))

    @contextmanager
    def stream(self, req: ResolvedRequest) -> Iterator[_Stream]:
        # The low-level Responses stream also exposes incomplete and failed
        # terminal events, which get_final_response() only handles for success.
        with (
            _sdk_errors(),
            self._client.responses.create(**_params(req), stream=True) as source,
        ):
            yield _Stream(source)

    def batch_submit(self, requests: Mapping[str, ResolvedRequest]) -> str:
        lines = [
            json.dumps(
                {
                    "custom_id": custom_id,
                    "method": "POST",
                    "url": _ENDPOINT,
                    "body": _params(req),
                },
                ensure_ascii=False,
            )
            for custom_id, req in requests.items()
        ]
        with _sdk_errors():
            uploaded = self._client.files.create(
                file=(
                    "lms-requests.jsonl",
                    ("\n".join(lines) + "\n").encode(),
                    "application/jsonl",
                ),
                purpose="batch",
            )
            batch = self._client.batches.create(
                input_file_id=uploaded.id, endpoint=_ENDPOINT, completion_window="24h"
            )
        return batch.id

    def batch_results(self, batch_id: str) -> BatchResults:
        with _sdk_errors():
            batch = self._client.batches.retrieve(batch_id)
            if batch.status == "failed":
                errors = batch.errors.data if batch.errors else None
                error = errors[0] if errors else None
                return BatchResults(
                    {},
                    missing_error=LLMBatchItemError(
                        (error.code if error else None) or "batch_failed",
                        (error.message if error else None) or "",
                        None,
                    ),
                )
            if batch.status not in ("completed", "expired", "cancelled"):
                raise LLMBatchPending(
                    f"OpenAI batch {batch_id} is not finished (status {batch.status})"
                )
            results = {}
            for file_id in dict.fromkeys((batch.output_file_id, batch.error_file_id)):
                if file_id is None:
                    continue
                contents = self._client.files.content(file_id).text
                try:
                    for line in contents.splitlines():
                        if not line.strip():
                            continue
                        entry = json.loads(line)
                        custom_id = entry["custom_id"]
                        if custom_id in results:
                            raise LLMBatchError(
                                f"Unexpected custom ID in OpenAI batch {batch_id}"
                            )
                        results[custom_id] = _batch_item(entry)
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    AttributeError,
                ):
                    raise LLMBatchError(
                        f"Invalid result file for OpenAI batch {batch_id}"
                    ) from None
        missing_status = {"expired": "expired", "cancelled": "canceled"}.get(
            batch.status
        )
        return BatchResults(results, missing_status)

    def batch_cleanup(self, batch_id: str) -> None:
        with _sdk_errors():
            batch = self._client.batches.retrieve(batch_id)
        if batch.status not in ("completed", "failed", "expired", "cancelled"):
            raise LLMBatchError(
                f"OpenAI batch {batch_id} is not finished (status {batch.status})"
            )
        for file_id in dict.fromkeys(
            (batch.input_file_id, batch.output_file_id, batch.error_file_id)
        ):
            if file_id is None:
                continue
            try:
                self._client.files.delete(file_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Failed to delete OpenAI batch file error_type=%s",
                    type(exc).__name__,
                )
