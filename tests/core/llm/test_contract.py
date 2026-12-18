"""Exercise the same public contract through each SDK's HTTP mock transport."""

import ast
import json
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import MagicMock

import anthropic
import httpx2
import openai
import pytest
from pydantic import BaseModel

from lms.core import llm, tracing
from lms.core.config import Settings
from lms.core.llm import router, usage
from lms.core.llm.providers.anthropic import AnthropicProvider
from lms.core.llm.providers.openai import OpenAIProvider

PROMPT = {
    "system": [llm.TextPart("Trả lời ngắn gọn.", cache=True)],
    "messages": [llm.Message("user", [llm.TextPart("Một cộng một bằng mấy?")])],
}
SCHEMA = {
    "type": "object",
    "properties": {"number": {"type": "integer"}},
    "required": ["number"],
    "additionalProperties": False,
}
TOOL = llm.ToolSpec("lookup", "Look up a number.", SCHEMA)


class Answer(BaseModel):
    number: int


@dataclass
class Wire:
    provider: str
    session: MagicMock
    sent: list[httpx2.Request] = field(default_factory=list)
    pending: deque[tuple[str, httpx2.Response | None]] = field(default_factory=deque)

    def send(self, req: httpx2.Request) -> httpx2.Response:
        self.sent.append(req)
        path, response = self.pending.popleft()
        assert req.url.path == path
        if response is None:
            raise httpx2.ConnectError("synthetic connection failure", request=req)
        return response

    @property
    def path(self) -> str:
        return "/v1/messages" if self.provider == "anthropic" else "/v1/responses"

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.sent if request.content]

    def response(
        self, text: str = "2", *, kind: str = "text", suffix: str = "1"
    ) -> dict:
        if self.provider == "anthropic":
            blocks = [{"type": "text", "text": text}]
            if kind == "tool":
                blocks = [
                    {
                        "type": "thinking",
                        "thinking": "summary",
                        "signature": "test-signature",
                    },
                    {
                        "type": "tool_use",
                        "id": "call_1",
                        "name": "lookup",
                        "input": {"number": 2},
                    },
                ]
            return {
                "id": f"msg_{suffix}",
                "model": "configured-claude",
                "type": "message",
                "role": "assistant",
                "content": blocks,
                "stop_reason": {
                    "tool": "tool_use",
                    "refusal": "refusal",
                    "truncated": "max_tokens",
                }.get(kind, "end_turn"),
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "cache_read_input_tokens": 3,
                    "output_tokens_details": {"thinking_tokens": 2},
                },
            }
        part = {"type": "output_text", "text": text, "annotations": []}
        if kind == "refusal":
            part = {"type": "refusal", "refusal": "Declined."}
        output = [
            {
                "id": f"msg_{suffix}",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [part],
            }
        ]
        if kind == "tool":
            output = [
                {
                    "id": "rs_1",
                    "type": "reasoning",
                    "summary": [{"type": "summary_text", "text": "summary"}],
                    "encrypted_content": "opaque",
                },
                {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "lookup",
                    "arguments": '{"number":2}',
                    "status": "completed",
                },
            ]
        return {
            "id": f"resp_{suffix}",
            "object": "response",
            "created_at": 1,
            "model": "configured-openai",
            "output": output,
            "status": "incomplete" if kind == "truncated" else "completed",
            "incomplete_details": {"reason": "max_output_tokens"}
            if kind == "truncated"
            else None,
            "error": None,
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
            "usage": {
                "input_tokens": 13,
                "output_tokens": 5,
                "total_tokens": 18,
                "input_tokens_details": {"cached_tokens": 3},
                "output_tokens_details": {"reasoning_tokens": 2},
            },
        }

    def reply(self, body: dict, *, path: str | None = None, status: int = 200) -> None:
        self.pending.append(
            (
                path or self.path,
                httpx2.Response(
                    status,
                    json=body,
                    headers={
                        "x-request-id"
                        if self.provider == "openai"
                        else "request-id": "req_http"
                    },
                ),
            )
        )

    def jsonl(self, path: str, entries: list[dict]) -> None:
        self.pending.append(
            (
                path,
                httpx2.Response(
                    200,
                    headers={"content-type": "application/jsonl"},
                    text="\n".join(json.dumps(entry) for entry in entries) + "\n",
                ),
            )
        )

    def sse(self, events: list[dict]) -> None:
        self.pending.append(
            (
                self.path,
                httpx2.Response(
                    200,
                    headers={"content-type": "text/event-stream"},
                    text="".join(
                        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                        for event in events
                    ),
                ),
            )
        )


@pytest.fixture(params=["anthropic", "openai"])
def wire(request, monkeypatch):
    provider = request.param
    settings = Settings(
        _env_file=None,
        anthropic_api_key="test-key",
        openai_api_key="test-key",
        anthropic_model="configured-claude",
        openai_model="configured-openai",
        llm_default_provider=provider,
        llm_provider_by_task={},
        llm_effort_by_task={"ocr": "high"},
        llm_cross_provider_fallback=False,
        llm_pricing={
            "openai": {
                "input_per_mtok": 1,
                "output_per_mtok": 2,
                "cache_read_per_mtok": 3,
            }
        },
    )
    session = MagicMock()
    session.__enter__.return_value = session
    wire = Wire(provider, session)
    monkeypatch.setattr(router, "get_settings", lambda: settings)
    monkeypatch.setattr(usage, "get_settings", lambda: settings)
    monkeypatch.setattr(usage, "get_session", lambda: session)
    with httpx2.Client(transport=httpx2.MockTransport(wire.send)) as http:
        sdk = anthropic.Anthropic if provider == "anthropic" else openai.OpenAI
        client = sdk(
            api_key="test-key",
            base_url="https://example.invalid"
            + ("/v1" if provider == "openai" else ""),
            http_client=http,
            max_retries=0,
        )
        adapter = (
            AnthropicProvider("unused", client=client)
            if provider == "anthropic"
            else OpenAIProvider("unused", client=client)
        )

        def get_adapter(name, _key):
            assert name == provider
            return adapter

        monkeypatch.setattr(router, "_client", get_adapter)
        yield wire
    assert not wire.pending


def test_text(wire: Wire) -> None:
    wire.reply(wire.response())
    result = llm.create("ocr", **PROMPT)
    assert (result.provider, result.stop, result.text, result.request_id) == (
        wire.provider,
        "end_turn",
        "2",
        "req_http",
    )
    assert result.tool_calls == []
    assert result.reasoning is None
    assert result.usage == llm.Usage(10, 5, 3, reasoning_tokens=2)
    recorded = wire.session.add.call_args.args[0]
    assert (recorded.provider, recorded.reasoning_tokens) == (wire.provider, 2)
    (body,) = wire.bodies
    if wire.provider == "openai":
        assert body["store"] is False
        assert body["reasoning"] == {"effort": "high"}
        assert body["max_output_tokens"] == 16000
        assert body["include"] == ["reasoning.encrypted_content"]
        assert str(recorded.cost_usd_est) == "0.000029"
    else:
        assert body["system"] == [
            {
                "type": "text",
                "text": PROMPT["system"][0].text,
                "cache_control": {"type": "ephemeral"},
            }
        ]


def test_assistant_history_without_provider_state(wire: Wire) -> None:
    wire.reply(wire.response())
    llm.create(
        "tutor_chat",
        system=PROMPT["system"],
        messages=[
            *PROMPT["messages"],
            llm.Message("assistant", [llm.TextPart("Lượt trả lời trước.")]),
            llm.Message("system", [llm.TextPart("Trả lời tiếp.")]),
            *PROMPT["messages"],
        ],
    )
    (body,) = wire.bodies
    if wire.provider == "openai":
        history = body["input"]
        assert history[1] == {
            "role": "assistant",
            "content": [
                {
                    "type": "output_text",
                    "text": "Lượt trả lời trước.",
                    "annotations": [],
                }
            ],
        }
        assert history[0]["content"][0]["type"] == "input_text"
        assert history[2] == {
            "role": "developer",
            "content": [{"type": "input_text", "text": "Trả lời tiếp."}],
        }
        assert history[3]["content"][0]["type"] == "input_text"
    else:
        assert body["messages"][1] == {
            "role": "assistant",
            "content": [{"type": "text", "text": "Lượt trả lời trước."}],
        }


@pytest.mark.parametrize("wire", ["openai"], indirect=True)
def test_openai_cache_write_pricing(wire: Wire) -> None:
    raw = wire.response()
    raw["usage"]["input_tokens_details"].update(
        cache_write_tokens=5,
        cache_write_tokens_details={"ttl_30m_tokens": 3, "ttl_12h_tokens": 2},
    )
    pricing = router.get_settings().llm_pricing.openai
    pricing.cache_creation_30m_per_mtok = 4
    pricing.cache_creation_12h_per_mtok = 6
    wire.reply(raw)
    result = llm.create("ocr", **PROMPT)
    assert result.usage == llm.Usage(5, 5, 3, 5, 2, 2)
    row = wire.session.add.call_args.args[0]
    assert str(row.cost_usd_est) == "0.000048"


@pytest.mark.parametrize("text", ['{"number":2}', '{"number":"wrong"}'])
def test_structured_output(wire: Wire, text: str) -> None:
    wire.reply(wire.response(text))
    usage = []
    options = {"output_model": Answer, "on_usage": usage.append}
    if text == '{"number":2}':
        assert llm.parse("ocr", **PROMPT, **options) == Answer(number=2)
    else:
        with pytest.raises(llm.LLMParseError, match="Answer"):
            llm.parse("ocr", **PROMPT, **options)
    wire.session.add.assert_called_once()
    assert len(usage) == 1 and usage[0].output_tokens == 5
    (body,) = wire.bodies
    if wire.provider == "openai":
        assert body["store"] is False
        output_format = body["text"]["format"]
        assert output_format["strict"] is True
        assert output_format["name"] == "Answer"
    else:
        output_format = body["output_config"]["format"]
    assert output_format["type"] == "json_schema"
    schema = output_format["schema"]
    assert schema["required"] == ["number"]
    assert schema["additionalProperties"] is False


def test_tool_loop(wire: Wire) -> None:
    first = wire.response(kind="tool")
    wire.reply(first)
    wire.reply(wire.response("Kết quả là 2."))
    turn = llm.create("tutor_chat", **PROMPT, tools=[TOOL], include_reasoning=True)
    assert turn.stop == "tool_use"
    assert turn.reasoning == "summary"
    assert turn.text == ""
    assert turn.tool_calls == [llm.ToolCallPart("call_1", "lookup", {"number": 2})]
    assistant = turn.assistant_message
    result_json = '{"ok":true,"data":{"number":2}}'
    answer = llm.create(
        "tutor_chat",
        system=PROMPT["system"],
        tools=[TOOL],
        messages=[
            *PROMPT["messages"],
            assistant,
            llm.Message("user", [llm.ToolResultPart("call_1", result_json)]),
        ],
    )
    assert (answer.text, answer.stop, answer.tool_calls) == (
        "Kết quả là 2.",
        "end_turn",
        [],
    )
    initial, continuation = wire.bodies
    assert initial["tools"][0]["strict"] is True
    if wire.provider == "openai":
        assert initial["reasoning"]["summary"] == "auto"
        assert initial["tools"][0]["parameters"] == SCHEMA
        assert initial["tool_choice"] == "auto"
        assert continuation["store"] is False
        assert "previous_response_id" not in continuation
        assert continuation["input"][1:3] == first["output"]
        assert continuation["input"][3] == {
            "type": "function_call_output",
            "call_id": "call_1",
            "output": result_json,
        }
        assert assistant.provider_state["items"] == first["output"]
    else:
        assert initial["thinking"] == {"type": "adaptive", "display": "summarized"}
        assert initial["tool_choice"] == {"type": "auto"}
        assert continuation["messages"][1] == {
            "role": "assistant",
            "content": first["content"],
        }
        assert continuation["messages"][2] == {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": result_json,
                    "is_error": False,
                }
            ],
        }
        assert assistant.provider_state["items"] == first["content"]


def test_image_and_mid_conversation_system(wire: Wire) -> None:
    wire.reply(wire.response())
    llm.create(
        "ocr",
        system="Đọc ảnh.",
        messages=[
            llm.Message(
                "user",
                [llm.TextPart("Ảnh trang sách"), llm.ImagePart("image/png", "aQ==")],
            ),
            llm.Message("system", [llm.TextPart("Giữ nguyên định dạng.")]),
        ],
    )
    (body,) = wire.bodies
    if wire.provider == "openai":
        image = body["input"][0]["content"][1]
        assert image == {
            "type": "input_image",
            "image_url": "data:image/png;base64,aQ==",
            "detail": "high",
        }
        assert body["input"][1]["role"] == "developer"
    else:
        image = body["messages"][0]["content"][1]
        assert image == {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": "aQ=="},
        }
        assert body["messages"][1]["role"] == "system"


@pytest.mark.parametrize(
    ("kind", "error", "stop"),
    [
        ("refusal", llm.LLMRefusal, "refusal"),
        ("truncated", llm.LLMTruncated, "max_tokens"),
    ],
)
def test_terminal_errors(wire: Wire, kind, error, stop) -> None:
    wire.reply(wire.response(kind=kind))
    with pytest.raises(error):
        llm.create("ocr", **PROMPT)
    assert wire.session.add.call_args.args[0].stop_reason == stop


@pytest.mark.parametrize(
    ("status", "error"), [(429, llm.LLMRateLimitError), (503, llm.LLMAPIError)]
)
def test_http_errors(wire: Wire, status, error) -> None:
    wire.reply(
        {"error": {"message": "provider-private", "type": "api_error"}}, status=status
    )
    with pytest.raises(error) as exc:
        llm.create("ocr", **PROMPT)
    assert exc.value.status_code == status
    assert exc.value.request_id == "req_http"
    assert "provider-private" not in str(exc.value)
    wire.session.add.assert_not_called()


def test_connection_error(wire: Wire) -> None:
    wire.pending.append((wire.path, None))
    with pytest.raises(llm.LLMConnectionError, match="Connection"):
        llm.create("ocr", **PROMPT)
    wire.session.add.assert_not_called()


@pytest.mark.parametrize(
    ("kind", "error"),
    [
        ("text", None),
        ("refusal", llm.LLMRefusal),
        ("truncated", llm.LLMTruncated),
    ],
)
def test_stream_terminal_status(wire: Wire, kind, error) -> None:
    final = wire.response(kind=kind)
    if wire.provider == "openai":

        def event(name, **fields):
            return {"type": f"response.{name}", "sequence_number": 0, **fields}

        events = [
            event("created", response={**final, "output": [], "status": "in_progress"})
        ]
        if kind != "refusal":
            events.append(
                event(
                    "output_text.delta",
                    item_id="msg_1",
                    output_index=0,
                    content_index=0,
                    delta="2",
                    logprobs=[],
                )
            )
        events.append(event(final["status"], response=final))
    else:
        events = [
            {
                "type": "message_start",
                "message": {**final, "content": [], "stop_reason": None},
            },
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "2"},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": final["stop_reason"]},
                "usage": {"output_tokens": 5},
            },
            {"type": "message_stop"},
        ]
    wire.sse(events)
    with llm.stream("tutor_chat", **PROMPT) as result:
        if error is None:
            assert list(result.text_stream) == ["2"]
            assert result.get_final_message().text == "2"
        else:
            with pytest.raises(error):
                result.get_final_message()
    wire.session.add.assert_called_once()
    (body,) = wire.bodies
    assert body["stream"] is True
    if wire.provider == "openai":
        assert body["store"] is False
        assert body["max_output_tokens"] == 64000


def test_stream_tool_loop_accounts_for_cache_in_each_response(wire: Wire) -> None:
    path = Path(__file__).with_name("fixtures") / "tutor_tool_cache.json"
    for round_events in json.loads(path.read_text(encoding="utf-8"))[wire.provider]:
        wire.sse(round_events)

    with tracing.trace_context():
        trace = tracing.start_trace("tutor")
        with llm.stream("tutor_chat", tools=[TOOL], **PROMPT) as stream:
            (delta,) = list(stream)
            assert (delta.type, delta.delta, delta.call_id) == (
                "tool_input_delta",
                '{"number":2}',
                "call_1",
            )
            first = stream.get_final_message()
        (call,) = first.tool_calls
        assert call == llm.ToolCallPart("call_1", "lookup", {"number": 2})
        with llm.stream(
            "tutor_explain",
            tools=[TOOL],
            system=PROMPT["system"],
            messages=[
                *PROMPT["messages"],
                first.assistant_message,
                llm.Message("user", [llm.ToolResultPart(call.id, "2")]),
            ],
        ) as stream:
            assert list(stream.text_stream) == ["2"]
            second = stream.get_final_message()

    assert first.usage == llm.Usage(3, 70, 3371, 389, 55, 100)
    assert first.usage.total_input_tokens == 3763
    assert second.usage == llm.Usage(110, 90, 3600, reasoning_tokens=34)
    assert second.usage.total_input_tokens == 3710
    first_cost, second_cost = (
        (Decimal("0.0043312"), Decimal("0.00296"))
        if wire.provider == "anthropic"
        else (Decimal("0.010645"), Decimal("0.01109"))
    )
    first_row, second_row = (item.args[0] for item in wire.session.add.call_args_list)
    assert first_row.cost_usd_est == first_cost
    assert second_row.cost_usd_est == second_cost
    assert trace.cost_usd_est == first_cost + second_cost
    for span, reply, row in zip(
        trace.spans, (first, second), (first_row, second_row), strict=True
    ):
        assert span.name == "llm.call"
        assert span.attrs["total_input_tokens"] == reply.usage.total_input_tokens
        assert Decimal(span.attrs["cost_usd_est"]) == row.cost_usd_est
        for attr in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "reasoning_tokens",
        ):
            assert span.attrs[attr] == getattr(row, attr) == getattr(reply.usage, attr)
        assert (
            span.attrs["cache_read_tokens"]
            == row.cache_read_input_tokens
            == reply.usage.cache_read_input_tokens
        )
        assert (
            span.attrs["cache_creation_long_ttl_input_tokens"]
            == reply.usage.cache_creation_long_ttl_input_tokens
        )


def _claude_batch(wire: Wire, batch_id: str) -> None:
    path = "/v1/messages/batches"
    batch = {
        "id": batch_id,
        "type": "message_batch",
        "processing_status": "ended",
        "created_at": "2026-01-01T00:00:00Z",
        "expires_at": "2026-01-02T00:00:00Z",
        "request_counts": {
            "succeeded": 2,
            "errored": 1,
            "expired": 1,
            "processing": 0,
            "canceled": 0,
        },
        "results_url": f"https://example.invalid{path}/{batch_id}/results",
    }
    wire.reply(batch, path=path)
    wire.reply(batch, path=f"{path}/{batch_id}")
    wire.jsonl(
        f"{path}/{batch_id}/results",
        [
            {
                "custom_id": "second",
                "result": {
                    "type": "succeeded",
                    "message": wire.response("B", suffix="b"),
                },
            },
            {
                "custom_id": "first",
                "result": {
                    "type": "succeeded",
                    "message": wire.response("A", suffix="a"),
                },
            },
            {"custom_id": "expired", "result": {"type": "expired"}},
            {
                "custom_id": "error",
                "result": {
                    "type": "errored",
                    "error": {
                        "type": "error",
                        "error": {
                            "type": "invalid_request_error",
                            "message": "Invalid request",
                        },
                    },
                },
            },
        ],
    )


def _openai_batch(
    wire: Wire,
    batch_id: str,
    *,
    status="expired",
    errors=True,
) -> None:
    wire.reply(
        {
            "id": "file_in",
            "object": "file",
            "bytes": 100,
            "created_at": 1,
            "filename": "lms-requests.jsonl",
            "purpose": "batch",
            "status": "processed",
        },
        path="/v1/files",
    )
    batch = {
        "id": batch_id,
        "object": "batch",
        "status": status,
        "created_at": 1,
        "input_file_id": "file_in",
        "endpoint": "/v1/responses",
        "completion_window": "24h",
        "output_file_id": "file_out",
        "error_file_id": "file_errors" if errors else None,
    }
    wire.reply(batch, path="/v1/batches")
    wire.reply(batch, path=f"/v1/batches/{batch_id}")
    wire.jsonl(
        "/v1/files/file_out/content",
        [
            {
                "custom_id": custom_id,
                "response": {
                    "status_code": 200,
                    "request_id": "req_" + custom_id,
                    "body": wire.response(text, suffix=custom_id),
                },
            }
            for custom_id, text in (("second", "B"), ("first", "A"))
        ],
    )
    if errors:
        wire.jsonl(
            "/v1/files/file_errors/content",
            [
                {
                    "custom_id": "expired",
                    "error": {"code": "batch_expired", "message": "Expired"},
                },
                {
                    "custom_id": "error",
                    "response": {
                        "status_code": 400,
                        "request_id": "req_error",
                        "body": {
                            "error": {
                                "code": "invalid_request_error",
                                "message": "Invalid request",
                            },
                        },
                    },
                },
            ],
        )


def test_batch_by_custom_id(wire: Wire) -> None:
    batch_id = "batch_contract"
    if wire.provider == "openai":
        _openai_batch(wire, batch_id)
    else:
        _claude_batch(wire, batch_id)
    order = ["first", "second", "error", "expired"]
    requests = [
        llm.BatchRequest(
            custom_id=custom_id, ref="ref-" + custom_id, output_model=Answer, **PROMPT
        )
        for custom_id in order
    ]
    assert llm.batch_submit("ocr", requests) == batch_id
    metadata = wire.session.add.call_args.args[0]
    assert metadata.provider == wire.provider
    wire.session.get.return_value = metadata

    # Fetch using persisted routing after the operator changes task routing.
    settings = router.get_settings()
    settings.llm_provider_by_task = {
        "ocr": "openai" if wire.provider == "anthropic" else "anthropic"
    }
    result = llm.batch_results(batch_id)
    assert list(result)[:2] == ["second", "first"]
    assert {key: llm.unwrap_batch_result(result[key]).text for key in order[:2]} == {
        "first": "A",
        "second": "B",
    }
    with pytest.raises(llm.LLMBatchItemError, match="invalid_request_error"):
        llm.unwrap_batch_result(result["error"])
    with pytest.raises(llm.LLMBatchItemNotCompleted, match="expired"):
        llm.unwrap_batch_result(result["expired"])
    _, rows = wire.session.execute.call_args.args
    assert [row["ref"] for row in rows] == ["ref-second", "ref-first"]
    for key, row in zip(("second", "first"), rows, strict=True):
        tokens = llm.unwrap_batch_result(result[key]).usage
        assert tokens.total_input_tokens == 13
        assert row["cache_read_input_tokens"] == tokens.cache_read_input_tokens == 3
        assert row["reasoning_tokens"] == tokens.reasoning_tokens == 2
        expected_cost = (
            Decimal("0.0000145") if wire.provider == "openai" else Decimal("0.0000703")
        )
        assert row["cost_usd_est"] == expected_cost
    if wire.provider == "openai":
        upload = wire.sent[0]
        mime = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {upload.headers['content-type']}\r\n\r\n".encode()
            + upload.content
        )
        purpose, batch_file = mime.iter_parts()
        assert purpose.get_payload() == "batch"
        lines = [
            json.loads(line)
            for line in batch_file.get_payload(decode=True).splitlines()
        ]
        assert [line["custom_id"] for line in lines] == order
        assert all(
            line["method"] == "POST" and line["url"] == "/v1/responses"
            for line in lines
        )
        assert all(line["body"]["store"] is False for line in lines)
        assert all(line["body"]["text"]["format"]["strict"] is True for line in lines)
        assert json.loads(wire.sent[1].content) == {
            "input_file_id": "file_in",
            "endpoint": "/v1/responses",
            "completion_window": "24h",
        }
    else:
        assert "anthropic-beta" not in wire.sent[0].headers


@pytest.mark.parametrize("wire", ["openai"], indirect=True)
def test_missing_batch_items_follow_terminal_status(wire: Wire) -> None:
    _openai_batch(wire, "batch_canceled", status="cancelled", errors=False)
    requests = [
        llm.BatchRequest(custom_id=custom_id, **PROMPT)
        for custom_id in (
            "first",
            "second",
            "canceled",
        )
    ]
    batch_id = llm.batch_submit("ocr", requests)
    wire.session.get.return_value = wire.session.add.call_args.args[0]
    assert llm.batch_results(batch_id)["canceled"] == llm.BatchItemResult("canceled")


@pytest.mark.parametrize("wire", ["openai"], indirect=True)
def test_openai_batch_results_can_be_read_twice(wire: Wire) -> None:
    _openai_batch(wire, "batch_repeat", status="completed", errors=False)
    batch_id = llm.batch_submit(
        "ocr",
        [
            llm.BatchRequest(custom_id=custom_id, **PROMPT)
            for custom_id in ("first", "second")
        ],
    )
    wire.session.get.return_value = wire.session.add.call_args.args[0]
    wire.pending.extend(list(wire.pending))

    results = llm.batch_results(batch_id)
    assert results.keys() == {"first", "second"}
    assert llm.batch_results(batch_id) == results
    assert all(request.method == "GET" for request in wire.sent[2:])
    assert not wire.pending


@pytest.mark.parametrize("wire", ["openai"], indirect=True)
@pytest.mark.parametrize("delete_failure", [False, True])
def test_openai_batch_file_cleanup(wire: Wire, caplog, delete_failure) -> None:
    _openai_batch_status(
        wire, "completed", output_file_id="file_out", error_file_id="file_errors"
    )
    router.get_settings().llm_provider_by_task = {"ocr": "anthropic"}
    file_ids = ("file_in", "file_out", "file_errors")
    for file_id in file_ids:
        if delete_failure and file_id == "file_in":
            wire.reply(
                {"error": {"message": "sensitive file content", "type": "error"}},
                path=f"/v1/files/{file_id}",
                status=400,
            )
        else:
            wire.reply(
                {"id": file_id, "object": "file", "deleted": True},
                path=f"/v1/files/{file_id}",
            )

    assert llm.batch_cleanup("batch_status") is None

    assert [(request.method, request.url.path) for request in wire.sent] == [
        ("GET", "/v1/batches/batch_status"),
        *(("DELETE", f"/v1/files/{file_id}") for file_id in file_ids),
    ]
    warnings = [record for record in caplog.records if record.levelname == "WARNING"]
    assert len(warnings) == int(delete_failure)
    if delete_failure:
        assert "Failed to delete OpenAI batch file" in warnings[0].message
        assert "BadRequestError" in warnings[0].message
        assert "sensitive file content" not in caplog.text


@pytest.mark.parametrize("wire", ["openai"], indirect=True)
@pytest.mark.parametrize(
    ("status", "output_file_id", "error_file_id"),
    [
        ("failed", None, None),
        ("expired", None, None),
        ("cancelled", "file_in", "file_in"),
    ],
)
def test_openai_batch_cleanup_skips_missing_and_duplicate_files(
    wire: Wire, status, output_file_id, error_file_id
) -> None:
    _openai_batch_status(
        wire, status, output_file_id=output_file_id, error_file_id=error_file_id
    )
    wire.reply(
        {"id": "file_in", "object": "file", "deleted": True}, path="/v1/files/file_in"
    )

    llm.batch_cleanup("batch_status")

    assert [(request.method, request.url.path) for request in wire.sent] == [
        ("GET", "/v1/batches/batch_status"),
        ("DELETE", "/v1/files/file_in"),
    ]


@pytest.mark.parametrize("wire", ["anthropic"], indirect=True)
def test_anthropic_batch_cleanup_is_noop(wire: Wire) -> None:
    wire.session.get.return_value = MagicMock(provider="anthropic", task="ocr", refs={})
    router.get_settings().llm_provider_by_task = {"ocr": "openai"}

    assert llm.batch_cleanup("batch_status") is None

    wire.session.get.assert_called_once()
    assert not wire.sent


def _openai_batch_status(
    wire: Wire, status: str, errors=None, *, output_file_id=None, error_file_id=None
) -> None:
    wire.reply(
        {
            "id": "batch_status",
            "object": "batch",
            "status": status,
            "created_at": 1,
            "input_file_id": "file_in",
            "endpoint": "/v1/responses",
            "completion_window": "24h",
            "errors": errors,
            "output_file_id": output_file_id,
            "error_file_id": error_file_id,
        },
        path="/v1/batches/batch_status",
    )
    wire.session.get.return_value = MagicMock(
        provider="openai", task="ocr", refs={"first": None, "second": None}
    )


@pytest.mark.parametrize("wire", ["openai"], indirect=True)
@pytest.mark.parametrize(
    ("errors", "error_type"),
    [
        (None, "batch_failed"),
        ({"data": []}, "batch_failed"),
        ({"data": [{"message": "Validation failed"}]}, "batch_failed"),
        (
            {"data": [{"code": "invalid_json_line", "message": "Invalid JSON"}]},
            "invalid_json_line",
        ),
    ],
)
def test_failed_openai_batch_returns_every_item(wire: Wire, errors, error_type) -> None:
    _openai_batch_status(wire, "failed", errors)
    results = llm.batch_results("batch_status")
    assert results.keys() == {"first", "second"}
    for item in results.values():
        assert item.status == "errored"
        assert item.response is None
        with pytest.raises(llm.LLMBatchItemError) as caught:
            llm.unwrap_batch_result(item)
        assert caught.value.error_type == error_type
    wire.session.execute.assert_not_called()
    assert len(wire.sent) == 1


@pytest.mark.parametrize("wire", ["openai"], indirect=True)
@pytest.mark.parametrize(
    "status", ["validating", "in_progress", "finalizing", "cancelling"]
)
@pytest.mark.parametrize("operation", [llm.batch_results, llm.batch_cleanup])
def test_unfinished_openai_batch_raises(wire: Wire, status, operation) -> None:
    _openai_batch_status(wire, status)
    error = llm.LLMBatchPending if operation is llm.batch_results else llm.LLMBatchError
    with pytest.raises(error, match=f"not finished.*{status}"):
        operation("batch_status")
    assert len(wire.sent) == 1


@pytest.mark.parametrize("wire", ["anthropic"], indirect=True)
@pytest.mark.parametrize("status", ["in_progress", "canceling"])
def test_unfinished_claude_batch_raises_pending(wire: Wire, status: str) -> None:
    wire.session.get.return_value = MagicMock(
        provider="anthropic", task="ocr", refs={"first": None}
    )
    wire.reply(
        {
            "id": "batch_status",
            "type": "message_batch",
            "processing_status": status,
            "created_at": "2026-01-01T00:00:00Z",
            "expires_at": "2026-01-02T00:00:00Z",
            "request_counts": {
                "succeeded": 0,
                "errored": 0,
                "expired": 0,
                "processing": 1,
                "canceled": 0,
            },
            "results_url": None,
        },
        path="/v1/messages/batches/batch_status",
    )
    with pytest.raises(llm.LLMBatchPending):
        llm.batch_results("batch_status")
    assert len(wire.sent) == 1


@pytest.mark.parametrize("wire", ["openai"], indirect=True)
def test_openai_batch_parse_failure_keeps_files(wire: Wire) -> None:
    _openai_batch_status(
        wire, "completed", output_file_id="file_out", error_file_id="file_errors"
    )
    wire.jsonl("/v1/files/file_out/content", [{"custom_id": "first", "error": {}}])
    wire.pending.append(
        ("/v1/files/file_errors/content", httpx2.Response(200, text="invalid JSON"))
    )
    with pytest.raises(llm.LLMBatchError, match="Invalid result file"):
        llm.batch_results("batch_status")
    assert all(request.method == "GET" for request in wire.sent)


def test_provider_sdks_only_imported_inside_adapters() -> None:
    source = Path(__file__).resolve().parents[3] / "src"
    providers = source / "lms/core/llm/providers"
    violations = []
    for path in source.rglob("*.py"):
        if path.is_relative_to(providers):
            continue
        for node in ast.walk(
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        ):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            if any(name.split(".")[0] in {"anthropic", "openai"} for name in modules):
                violations.append(f"{path.relative_to(source)}:{node.lineno}")
    assert not violations
