from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from lms.core import llm
from lms.core.config import Settings
from lms.core.llm import router, usage
from lms.core.llm.errors import FailureUsage

SYSTEM = "Phân tích yêu cầu."
USER = llm.Message("user", [llm.TextPart("Nội dung giả lập.")])


def _response(provider, model):
    return llm.LLMResponse(
        provider=provider,
        model=model,
        request_id=f"req_{provider}",
        text="Kết quả.",
        tool_calls=[],
        stop="end_turn",
        usage=llm.Usage(1, 2),
        assistant_message=llm.Message(
            "assistant",
            [llm.TextPart("Kết quả.")],
            {
                "provider": provider,
                "items": [],
            },
        ),
    )


@pytest.fixture
def services(monkeypatch):
    settings = Settings(
        _env_file=None,
        anthropic_api_key="test-claude",
        openai_api_key="test-openai",
        openai_model="configured-openai",
        anthropic_model="claude-opus-5-5",
        llm_effort_by_task={},
        llm_provider_by_task={},
        llm_default_provider="anthropic",
        llm_cross_provider_fallback=False,
        llm_pricing={},
    )
    session = MagicMock()
    session.__enter__.return_value = session
    adapters = {name: MagicMock() for name in ("anthropic", "openai")}
    adapters["anthropic"].create.return_value = _response(
        "anthropic", settings.anthropic_model
    )
    adapters["openai"].create.return_value = _response("openai", settings.openai_model)
    monkeypatch.setattr(router, "get_settings", lambda: settings)
    monkeypatch.setattr(usage, "get_settings", lambda: settings)
    monkeypatch.setattr(usage, "get_session", lambda: session)
    monkeypatch.setattr(router, "_client", lambda name, _: adapters[name])
    return SimpleNamespace(settings=settings, session=session, **adapters)


def _create(task, messages=None, **kwargs):
    return llm.create(task, system=SYSTEM, messages=messages or [USER], **kwargs)


def test_default_task_and_explicit_override(services):
    assert _create("ocr").provider == "anthropic"
    services.settings.llm_provider_by_task = {"ocr": "openai"}
    services.settings.llm_effort_by_task = {"ocr": "high"}
    assert _create("ocr").provider == "openai"
    resolved = services.openai.create.call_args.args[0]
    assert (resolved.model, resolved.effort) == ("configured-openai", "high")
    assert _create("ocr", provider="anthropic", effort="low").provider == "anthropic"
    resolved = services.anthropic.create.call_args.args[0]
    assert (resolved.model, resolved.effort) == ("claude-opus-5-5", "low")
    services.settings.llm_default_provider = "openai"
    assert _create("tutor_chat").provider == "openai"


@pytest.mark.parametrize(
    ("attribute", "env_name"),
    [
        ("openai_model", "OPENAI_MODEL"),
        ("openai_api_key", "OPENAI_API_KEY"),
        ("anthropic_api_key", "ANTHROPIC_API_KEY"),
    ],
)
def test_missing_configuration(services, attribute, env_name):
    services.settings.llm_provider_by_task = {"ocr": attribute.split("_")[0]}
    setattr(services.settings, attribute, None)
    with pytest.raises(llm.LLMError, match=env_name):
        _create("ocr")
    services.anthropic.create.assert_not_called()
    services.openai.create.assert_not_called()


def test_conversation_pins_provider(services):
    first = _create("tutor_chat")
    services.settings.llm_provider_by_task = {"tutor_chat": "openai"}
    history = [USER, first.assistant_message, USER]
    assert _create("tutor_chat", history).provider == "anthropic"
    with pytest.raises(llm.LLMError, match="Cannot change"):
        _create("tutor_chat", history, provider="openai")
    other = services.openai.create.return_value.assistant_message
    with pytest.raises(llm.LLMError, match="Cannot change"):
        _create("tutor_chat", [*history, other, USER])
    services.openai.create.assert_not_called()


def _refusal(provider="anthropic"):
    error = llm.LLMRefusal(None, None)
    error.usage_metadata = FailureUsage(
        provider, "first-model", "req_refused", "refusal", llm.Usage(2, 1)
    )
    return error


@pytest.mark.parametrize("kind", ["refusal", "server_error"])
@pytest.mark.parametrize(
    "first,second", [("anthropic", "openai"), ("openai", "anthropic")]
)
def test_cross_provider_fallback_accounts_for_both(services, kind, first, second):
    services.settings.llm_cross_provider_fallback = True
    services.settings.llm_default_provider = first
    first_adapter = getattr(services, first)
    if kind == "refusal":
        first_adapter.create.side_effect = _refusal(first)
        first_usage = ("refusal", "req_refused", 2)
    else:
        first_adapter.create.side_effect = llm.LLMAPIError(503, "req_503")
        first_usage = ("api_error", "req_503", 0)
    result = _create("ocr", ref="synthetic-page")
    assert result.provider == second
    (first_call, second_call) = services.session.add.call_args_list
    row = first_call.args[0]
    assert (row.provider, row.stop_reason, row.request_id, row.input_tokens) == (
        first,
        *first_usage,
    )
    row = second_call.args[0]
    assert (row.provider, row.stop_reason, row.ref) == (
        second,
        "end_turn",
        "synthetic-page",
    )
    first_adapter.create.assert_called_once()
    getattr(services, second).create.assert_called_once()


@pytest.mark.parametrize(
    "task,enabled,history,override",
    [
        ("ocr", False, [USER], None),
        ("tutor_chat", True, [USER], None),
        (
            "ocr",
            True,
            [USER, llm.Message("assistant", [llm.TextPart("Lượt cũ.")]), USER],
            None,
        ),
        ("ocr", True, [USER], "anthropic"),
        (
            "ocr",
            True,
            [llm.Message("user", [llm.ToolResultPart("call_1", '{"ok":true}')])],
            None,
        ),
    ],
)
def test_cross_provider_fallback_is_limited(services, task, enabled, history, override):
    services.settings.llm_cross_provider_fallback = enabled
    services.anthropic.create.side_effect = _refusal()
    with pytest.raises(llm.LLMRefusal):
        _create(task, history, provider=override)
    services.openai.create.assert_not_called()
    services.session.add.assert_called_once()


@pytest.mark.parametrize(
    "error", [llm.LLMRateLimitError(429, "req_429"), llm.LLMTruncated()]
)
def test_cross_provider_does_not_retry_other_errors(services, error):
    services.settings.llm_cross_provider_fallback = True
    services.anthropic.create.side_effect = error
    with pytest.raises(type(error)):
        _create("ocr")
    services.openai.create.assert_not_called()


@pytest.mark.parametrize("read_text", [True, False])
def test_stream_cross_provider_only_before_output(services, read_text):
    services.settings.llm_cross_provider_fallback = True

    @contextmanager
    def failing_stream(_):
        source = MagicMock()
        source.__iter__.return_value = [llm.StreamEvent("text_delta", "Dở dang")]
        source.get_final_message.side_effect = _refusal()
        yield source

    @contextmanager
    def successful_stream(_):
        source = MagicMock()
        source.get_final_message.return_value = services.openai.create.return_value
        yield source

    services.anthropic.stream.side_effect = failing_stream
    services.openai.stream.side_effect = successful_stream
    with llm.stream("ocr", system=SYSTEM, messages=[USER]) as response:
        if read_text:
            deltas = response.text_stream
            assert next(deltas) == "Dở dang"
            with pytest.raises(llm.LLMRefusal):
                next(deltas)
            services.openai.stream.assert_not_called()
        else:
            assert response.get_final_message().provider == "openai"
            services.openai.stream.assert_called_once()
    assert services.session.add.call_count == (1 if read_text else 2)
