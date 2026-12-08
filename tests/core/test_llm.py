import json
import logging
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import anthropic
import httpx
import httpx2
import pytest
from anthropic.types.beta import BetaMessage
from anthropic.types.beta.messages import BetaMessageBatchIndividualResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from lms.core import llm
from lms.core.config import Settings
from lms.core.llm import router, usage
from lms.core.llm.providers.anthropic import AnthropicProvider
from lms.core.models import LLMBatch

SYSTEM = [llm.TextPart("Trả lời ngắn gọn.", cache=True)]
SYSTEM_WIRE = [
    {
        "type": "text",
        "text": "Trả lời ngắn gọn.",
        "cache_control": {"type": "ephemeral"},
    }
]
MESSAGES = [llm.Message("user", [llm.TextPart("Một cộng một bằng mấy?")])]
TOOL_WIRE = {
    "name": "lookup",
    "description": "Look up a number.",
    "input_schema": {
        "type": "object",
        "properties": {"number": {"type": "integer"}},
        "required": ["number"],
        "additionalProperties": False,
    },
}
TOOL = llm.ToolSpec(**TOOL_WIRE)


@pytest.fixture
def dependencies(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, MagicMock]:
    sdk = MagicMock()
    session = MagicMock()
    session.__enter__.return_value = session
    settings = Settings(
        _env_file=None,
        anthropic_model="configured-model",
        llm_effort_by_task={},
        llm_default_provider="anthropic",
        llm_provider_by_task={},
        llm_cross_provider_fallback=False,
        llm_pricing={},
    )
    monkeypatch.setattr(
        router, "_provider", lambda _: AnthropicProvider("unused", client=sdk)
    )
    monkeypatch.setattr(usage, "get_session", lambda: session)
    monkeypatch.setattr(router, "get_settings", lambda: settings)
    monkeypatch.setattr(usage, "get_settings", lambda: settings)
    return sdk.beta.messages, session


def response(
    stop_reason: str = "end_turn",
    *,
    text: str = "2",
    message_id: str = "msg_123",
    stop_details: dict | None = None,
    usage: dict | None = None,
) -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": message_id,
            "model": "serving-model",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "stop_details": stop_details,
            "usage": usage or {"input_tokens": 10, "output_tokens": 4},
        }
    )


def test_create_request_and_usage(dependencies) -> None:
    messages, session = dependencies
    final = response(
        usage={
            "input_tokens": 10,
            "output_tokens": 4,
            "cache_creation_input_tokens": 5,
            "cache_read_input_tokens": 3,
            "cache_creation": {
                "ephemeral_5m_input_tokens": 3,
                "ephemeral_1h_input_tokens": 2,
            },
        }
    )
    final._request_id = "req_provider"
    messages.create.return_value = final

    result = llm.create("kc", system=SYSTEM, messages=MESSAGES, ref="book-1")
    assert (result.text, result.provider, result.request_id) == (
        "2",
        "anthropic",
        "req_provider",
    )
    assert messages.create.call_args.kwargs == {
        "model": "configured-model",
        "system": SYSTEM_WIRE,
        "messages": [
            {
                "role": "user",
                "content": [{"type": "text", "text": MESSAGES[0].parts[0].text}],
            }
        ],
        "max_tokens": 16000,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "high"},
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",
    }
    row = session.add.call_args.args[0]
    assert (row.task, row.ref, row.model, row.request_id) == (
        "kc",
        "book-1",
        "serving-model",
        "req_provider",
    )
    assert (
        row.input_tokens,
        row.output_tokens,
        row.cache_creation_input_tokens,
        row.cache_read_input_tokens,
    ) == (10, 4, 5, 3)
    assert row.cost_usd_est == Decimal("0.0001516")
    session.begin.return_value.__exit__.assert_called_once_with(None, None, None)


def test_sdk_serializes_fallback_request_without_external_network(monkeypatch) -> None:
    session = MagicMock()
    session.__enter__.return_value = session
    settings = Settings(
        _env_file=None,
        anthropic_api_key="example-test-key",
        anthropic_model="configured-model",
        llm_effort_by_task={},
        llm_provider_by_task={},
        llm_default_provider="anthropic",
    )
    monkeypatch.setattr(router, "get_settings", lambda: settings)
    monkeypatch.setattr(usage, "get_session", lambda: session)
    original_factory = anthropic.Anthropic

    def send(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        assert request.url.host == "example.invalid"
        assert request.headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
        assert body["model"] == "configured-model"
        assert body["thinking"] == {"type": "adaptive"}
        assert body["output_config"] == {"effort": "high"}
        assert body["fallbacks"] == "default"
        assert body.keys().isdisjoint(
            {"temperature", "top_p", "top_k", "budget_tokens"}
        )
        return httpx2.Response(
            200, json=response().model_dump(), headers={"request-id": "req_wire_test"}
        )

    with httpx2.Client(transport=httpx2.MockTransport(send)) as http_client:
        factory = MagicMock(
            side_effect=lambda **kwargs: original_factory(
                **kwargs, http_client=http_client, base_url="https://example.invalid"
            )
        )
        monkeypatch.setattr(anthropic, "Anthropic", factory)
        router._client.cache_clear()
        try:
            result = llm.create("kc", system=SYSTEM, messages=MESSAGES)
            assert result.text == "2"
            assert result.request_id == "req_wire_test"
            assert session.add.call_args.args[0].request_id == "req_wire_test"
            factory.assert_called_once_with(api_key="example-test-key")
        finally:
            router._client.cache_clear()


def test_create_tool_use_and_explicit_effort(dependencies) -> None:
    messages, _ = dependencies
    messages.create.return_value = response("tool_use")

    result = llm.create(
        "kc", system=SYSTEM, messages=MESSAGES, tools=[TOOL], effort="low"
    )

    assert result.stop == "tool_use"
    kwargs = messages.create.call_args.kwargs
    assert kwargs["output_config"]["effort"] == "low"
    assert kwargs["tool_choice"] == {"type": "auto"}
    assert kwargs["tools"] == [{**TOOL_WIRE, "strict": True}]
    assert "strict" not in TOOL.input_schema


def test_prefill_rejected_before_call(dependencies) -> None:
    messages, _ = dependencies
    with pytest.raises(ValueError, match="must end with a user or system turn"):
        llm.create(
            "kc",
            system=SYSTEM,
            messages=[llm.Message("assistant", [llm.TextPart("2")])],
        )
    messages.create.assert_not_called()


@pytest.mark.parametrize(
    "details",
    [None, {"type": "refusal", "category": "general_harms", "explanation": "Refused."}],
)
def test_refusal_is_recorded(dependencies, details) -> None:
    messages, session = dependencies
    messages.create.return_value = response("refusal", stop_details=details)

    with pytest.raises(llm.LLMRefusal) as error:
        llm.create("tutor_chat", system=SYSTEM, messages=MESSAGES)

    assert error.value.category == (details["category"] if details else None)
    assert error.value.explanation == (details["explanation"] if details else None)
    assert session.add.call_args.args[0].stop_reason == "refusal"
    session.begin.return_value.__exit__.assert_called_once_with(None, None, None)


@pytest.mark.parametrize(
    ("stop_reason", "error"),
    [("max_tokens", llm.LLMTruncated), ("model_context_window_exceeded", llm.LLMError)],
)
def test_incomplete_output_is_recorded(dependencies, stop_reason, error) -> None:
    messages, session = dependencies
    messages.create.return_value = response(stop_reason)
    with pytest.raises(error):
        llm.create("ocr", system=SYSTEM, messages=MESSAGES)
    assert session.add.call_args.args[0].stop_reason == stop_reason
    messages.create.assert_called_once()


@pytest.mark.parametrize(
    ("status", "sdk_error", "error"),
    [
        (429, anthropic.RateLimitError, llm.LLMRateLimitError),
        (500, anthropic.APIStatusError, llm.LLMAPIError),
        (None, anthropic.APIConnectionError, llm.LLMConnectionError),
    ],
)
def test_sdk_errors_are_translated_without_retry(
    dependencies, status, sdk_error, error
) -> None:
    messages, session = dependencies
    request = httpx.Request("POST", "https://example.invalid")
    if status is None:
        messages.create.side_effect = sdk_error(request=request)
    else:
        http_response = httpx.Response(
            status, request=request, headers={"request-id": "req_test"}
        )
        messages.create.side_effect = sdk_error(
            "private data", response=http_response, body=None
        )

    with pytest.raises(error) as exc:
        llm.create("ocr", system=SYSTEM, messages=MESSAGES)

    if status is not None:
        assert exc.value.status_code == status
        assert exc.value.request_id == "req_test"
        assert "private data" not in str(exc.value)
    messages.create.assert_called_once()
    session.add.assert_not_called()


class Answer(BaseModel):
    number: int


def test_parse_validates_json(dependencies) -> None:
    messages, session = dependencies
    messages.create.return_value = response(text='{"number":2}')

    result = llm.parse(
        "question_extraction", system=SYSTEM, messages=MESSAGES, output_model=Answer
    )

    assert result == Answer(number=2)
    config = messages.create.call_args.kwargs["output_config"]
    assert config["effort"] == "medium"
    assert config["format"]["type"] == "json_schema"
    assert config["format"]["schema"]["additionalProperties"] is False
    session.add.assert_called_once()


@pytest.mark.parametrize(
    ("stop", "error"),
    [("end_turn", llm.LLMParseError), ("max_tokens", llm.LLMTruncated)],
)
def test_parse_accounts_before_validating(dependencies, stop, error) -> None:
    messages, session = dependencies
    messages.create.return_value = response(stop, text='{"number":')

    with pytest.raises(error):
        llm.parse("ocr", system=SYSTEM, messages=MESSAGES, output_model=Answer)

    session.add.assert_called_once()


@pytest.mark.parametrize("mode", ["create", "stream"])
def test_usage_write_failure_preserves_response_and_logs_metadata(
    dependencies, mode: str, caplog: pytest.LogCaptureFixture
) -> None:
    messages, session = dependencies
    final = response(
        text="private model response",
        usage={
            "input_tokens": 10,
            "output_tokens": 4,
            "cache_creation_input_tokens": 5,
            "cache_read_input_tokens": 3,
        },
    )
    final._request_id = "req_provider"
    messages.create.return_value = final
    source = messages.stream.return_value.__enter__.return_value
    source.get_final_message.return_value = final
    source.request_id = "req_provider"
    session.begin.return_value.__exit__.side_effect = SQLAlchemyError(
        "private SQL details"
    )
    kwargs = {
        "system": "private system prompt",
        "messages": MESSAGES,
        "ref": "book-1",
    }

    with caplog.at_level(logging.ERROR, logger=usage.__name__):
        if mode == "create":
            assert llm.create("tutor_chat", **kwargs).text == "private model response"
            messages.create.assert_called_once()
        else:
            with llm.stream("tutor_chat", **kwargs) as result:
                normalized = result.get_final_message()
                assert normalized.text == "private model response"
                assert result.get_final_message() is normalized
            source.get_final_message.assert_called_once_with()

    session.add.assert_called_once()
    (record,) = [entry for entry in caplog.records if entry.name == usage.__name__]
    assert record.levelno == logging.ERROR
    assert record.exc_info is None
    logged = record.getMessage()
    for field in (
        "task=tutor_chat",
        "ref=book-1",
        "request_id=req_provider",
        "input_tokens=10",
        "output_tokens=4",
        "cache_creation_input_tokens=5",
        "cache_read_input_tokens=3",
        "error_type=SQLAlchemyError",
    ):
        assert field in logged
    for private in (
        "private system prompt",
        "private model response",
        "private SQL details",
        MESSAGES[0].parts[0].text,
    ):
        assert private not in logged


def test_stream_uses_adaptive_thinking_and_records_once(dependencies) -> None:
    messages, session = dependencies
    stream = messages.stream.return_value.__enter__.return_value
    final = response("tool_use")
    event = SimpleNamespace(
        type="content_block_delta", delta=SimpleNamespace(type="text_delta", text="2")
    )
    stream.__iter__.return_value = iter([event, event])
    stream.get_final_message.return_value = final
    stream.request_id = "req_stream"

    with llm.stream(
        "tutor_chat", system=SYSTEM, messages=MESSAGES, tools=[TOOL]
    ) as result:
        assert next(iter(result)) == llm.StreamEvent("text_delta", "2")
        assert list(result.text_stream) == ["2"]
        normalized = result.get_final_message()
        assert normalized.stop == "tool_use"
        assert result.get_final_message() is normalized

    kwargs = messages.stream.call_args.kwargs
    assert kwargs["max_tokens"] == 64000
    assert kwargs["thinking"] == {"type": "adaptive"}
    assert kwargs["output_config"] == {"effort": "low"}
    assert kwargs["betas"] == ["server-side-fallback-2026-07-01"]
    assert kwargs["fallbacks"] == "default"
    assert kwargs["tools"] == [
        {**TOOL_WIRE, "strict": True, "eager_input_streaming": True}
    ]
    assert kwargs["tool_choice"] == {"type": "auto"}
    stream.get_final_message.assert_called_once_with()
    session.add.assert_called_once()
    assert session.add.call_args.args[0].request_id == "req_stream"
    messages.stream.return_value.__exit__.assert_called_once()


def test_stream_checks_terminal_response_on_exit(dependencies) -> None:
    messages, session = dependencies
    stream = messages.stream.return_value.__enter__.return_value
    stream.get_final_message.return_value = response("refusal")
    stream.request_id = None

    with (
        pytest.raises(llm.LLMRefusal),
        llm.stream("tutor_chat", system=SYSTEM, messages=MESSAGES),
    ):
        pass

    assert session.add.call_args.args[0].stop_reason == "refusal"
    messages.stream.return_value.__exit__.assert_called_once()


def batch_request(custom_id: str) -> llm.BatchRequest:
    return llm.BatchRequest(
        custom_id=custom_id, system=SYSTEM, messages=MESSAGES, ref=f"ref-{custom_id}"
    )


def batch_result(
    custom_id: str, message: BetaMessage
) -> BetaMessageBatchIndividualResponse:
    return BetaMessageBatchIndividualResponse.model_validate(
        {"custom_id": custom_id, "result": {"type": "succeeded", "message": message}}
    )


def neutral_batch_result(dependencies, raw: BetaMessageBatchIndividualResponse):
    messages, session = dependencies
    session.get.return_value = LLMBatch(
        id="batch_123", task="ocr", provider="anthropic", refs={raw.custom_id: None}
    )
    messages.batches.results.return_value.__iter__.return_value = [raw]
    return llm.batch_results("batch_123")[raw.custom_id]


@pytest.mark.parametrize("stop_reason", ["end_turn", "tool_use"])
def test_unwrap_batch_success_returns_message(dependencies, stop_reason: str) -> None:
    raw = batch_result("first", response(stop_reason))
    result = neutral_batch_result(dependencies, raw)
    assert llm.unwrap_batch_result(result) is result.response
    assert result.response.stop == stop_reason


@pytest.mark.parametrize(
    ("stop_reason", "error"),
    [
        ("refusal", llm.LLMRefusal),
        ("max_tokens", llm.LLMTruncated),
        ("model_context_window_exceeded", llm.LLMError),
    ],
)
def test_parse_batch_result_checks_stop_before_parsing_valid_json(
    dependencies, stop_reason: str, error: type[llm.LLMError]
) -> None:
    raw = batch_result("first", response(stop_reason, text='{"number":2}'))
    result = neutral_batch_result(dependencies, raw)
    with pytest.raises(error):
        llm.parse_batch_result(result, Answer)


def test_unwrap_batch_result_exposes_provider_error(dependencies) -> None:
    raw = BetaMessageBatchIndividualResponse.model_validate(
        {
            "custom_id": "first",
            "result": {
                "type": "errored",
                "error": {
                    "type": "error",
                    "request_id": "req_batch_test",
                    "error": {
                        "type": "invalid_request_error",
                        "message": "Invalid request.",
                    },
                },
            },
        }
    )
    result = neutral_batch_result(dependencies, raw)

    with pytest.raises(llm.LLMBatchItemError, match="invalid_request_error") as error:
        llm.unwrap_batch_result(result)

    assert error.value.error_type == "invalid_request_error"
    assert error.value.detail == "Invalid request."
    assert error.value.request_id == "req_batch_test"


@pytest.mark.parametrize("status", ["canceled", "expired"])
def test_unwrap_batch_result_raises_distinct_error_for_unfinished_item(
    dependencies,
    status: str,
) -> None:
    raw = BetaMessageBatchIndividualResponse.model_validate(
        {"custom_id": "first", "result": {"type": status}}
    )
    result = neutral_batch_result(dependencies, raw)
    with pytest.raises(llm.LLMBatchItemNotCompleted, match=status) as error:
        llm.unwrap_batch_result(result)
    assert error.value.status == status


def test_parse_batch_result_validates_json(dependencies) -> None:
    raw = batch_result("first", response(text='{"number":2}'))
    result = neutral_batch_result(dependencies, raw)
    assert llm.parse_batch_result(result, Answer) == Answer(number=2)


def test_parse_batch_result_rejects_json_with_wrong_schema(dependencies) -> None:
    raw = batch_result("first", response(text='{"number":"not an integer"}'))
    result = neutral_batch_result(dependencies, raw)
    with pytest.raises(llm.LLMParseError, match="did not match Answer"):
        llm.parse_batch_result(result, Answer)


def test_batch_results_match_custom_ids_and_write_idempotently(dependencies) -> None:
    messages, session = dependencies
    messages.batches.create.return_value = SimpleNamespace(id="batch_123")
    batch_id = llm.batch_submit(
        "ocr", [batch_request("first"), batch_request("second")]
    )
    assert batch_id == "batch_123"
    metadata = session.add.call_args.args[0]
    assert metadata.provider == "anthropic"
    assert metadata.refs == {"first": "ref-first", "second": "ref-second"}
    params = messages.batches.create.call_args.kwargs
    assert [request["custom_id"] for request in params["requests"]] == [
        "first",
        "second",
    ]
    for request in params["requests"]:
        assert request["params"]["thinking"] == {"type": "adaptive"}
        assert request["params"]["output_config"] == {"effort": "medium"}
        assert "fallbacks" not in request["params"]
    assert "betas" not in params

    first = batch_result("first", response("refusal", message_id="msg_first"))
    second = batch_result("second", response(message_id="msg_second"))
    decoder = messages.batches.results.return_value
    decoder.__iter__.return_value = [second, first]
    session.get.return_value = metadata

    results = llm.batch_results(batch_id)
    assert list(results) == ["second", "first"]
    assert llm.unwrap_batch_result(results["second"]).request_id == "msg_second"
    with pytest.raises(llm.LLMRefusal):
        llm.unwrap_batch_result(results["first"])
    session.get.assert_called_once_with(LLMBatch, batch_id)
    statement, rows = session.execute.call_args.args
    assert "ON CONFLICT (batch_id, request_id) DO NOTHING" in str(statement)
    assert [(row["request_id"], row["ref"], row["stop_reason"]) for row in rows] == [
        ("msg_second", "ref-second", "end_turn"),
        ("msg_first", "ref-first", "refusal"),
    ]
    assert all(
        row["batch_id"] == batch_id and row["cost_usd_est"] == Decimal("0.000060")
        for row in rows
    )
    decoder.close.assert_called_once_with()


def test_batch_error_results_do_not_create_usage(dependencies) -> None:
    messages, session = dependencies
    session.get.return_value = LLMBatch(
        id="batch_123", task="ocr", provider="anthropic", refs={"first": None}
    )
    expired = BetaMessageBatchIndividualResponse.model_validate(
        {"custom_id": "first", "result": {"type": "expired"}}
    )
    messages.batches.results.return_value.__iter__.return_value = [expired]

    assert llm.batch_results("batch_123") == {"first": llm.BatchItemResult("expired")}
    session.execute.assert_not_called()


@pytest.mark.parametrize("ids", [[], ["first", "first"], ["invalid id"]])
def test_batch_validates_ids_before_submitting(dependencies, ids) -> None:
    messages, _ = dependencies
    with pytest.raises(ValueError):
        llm.batch_submit("ocr", [batch_request(custom_id) for custom_id in ids])
    messages.batches.create.assert_not_called()


def test_batch_metadata_failure_exposes_submitted_id(dependencies) -> None:
    messages, session = dependencies
    messages.batches.create.return_value = SimpleNamespace(id="batch_123")
    session.add.side_effect = SQLAlchemyError()

    with pytest.raises(llm.LLMBatchError, match="anthropic accepted batch batch_123"):
        llm.batch_submit("ocr", [batch_request("first")])


def test_batch_results_require_metadata(dependencies) -> None:
    messages, session = dependencies
    session.get.return_value = None
    with pytest.raises(llm.LLMBatchError, match="No local metadata"):
        llm.batch_results("batch_123")
    messages.batches.results.assert_not_called()


@pytest.mark.parametrize("ids", [[], ["foreign"], ["first", "first"]])
def test_batch_rejects_incomplete_or_inconsistent_results(dependencies, ids) -> None:
    messages, session = dependencies
    session.get.return_value = LLMBatch(
        id="batch_123", task="ocr", provider="anthropic", refs={"first": None}
    )
    decoder = messages.batches.results.return_value
    decoder.__iter__.return_value = [
        batch_result(custom_id, response()) for custom_id in ids
    ]

    with pytest.raises(llm.LLMBatchError):
        llm.batch_results("batch_123")

    session.execute.assert_not_called()
    decoder.close.assert_called_once_with()
