"""Opt-in smoke tests requiring real credentials."""

import json

import pytest
from pydantic import BaseModel

from lms.core import llm
from lms.core.config import ProviderName, get_settings


class Answer(BaseModel):
    number: int


@pytest.mark.live
@pytest.mark.parametrize(
    "provider",
    [
        pytest.param("anthropic", marks=pytest.mark.provider("anthropic")),
        pytest.param("openai", marks=pytest.mark.provider("openai")),
    ],
)
def test_parse_live(provider: ProviderName) -> None:
    settings = get_settings()
    key = getattr(settings, f"{provider}_api_key")
    if not key or key.get_secret_value().startswith("example-"):
        pytest.skip(f"Set {provider.upper()}_API_KEY before running this live test")

    answer = llm.parse(
        "eval_judge",
        system="Trả lời ngắn gọn.",
        messages=[llm.Message("user", [llm.TextPart("Một cộng một bằng mấy?")])],
        output_model=Answer,
        provider=provider,
        effort="low",
        max_tokens=2048,
    )
    assert answer == Answer(number=2)


@pytest.mark.live
@pytest.mark.provider("openai")
def test_openai_two_turn_tool_loop_live() -> None:
    key = get_settings().openai_api_key
    if (
        not key
        or not key.get_secret_value().strip()
        or key.get_secret_value().startswith("example-")
    ):
        pytest.skip("Set OPENAI_API_KEY before running this live test")

    tool = llm.ToolSpec(
        "add_one",
        "Cộng một vào số nguyên được cung cấp.",
        {
            "type": "object",
            "properties": {"number": {"type": "integer"}},
            "required": ["number"],
            "additionalProperties": False,
        },
    )
    system = (
        "Dùng công cụ add_one để tính kết quả. "
        "Sau khi có kết quả công cụ, trả lời bằng văn bản, không gọi lại công cụ."
    )
    messages = [llm.Message("user", [llm.TextPart("Dùng add_one với number = 4.")])]
    first = llm.create(
        "eval_judge",
        system=system,
        messages=messages,
        tools=[tool],
        provider="openai",
        effort="low",
        max_tokens=4096,
    )
    assert first.stop == "tool_use"
    assert len(first.tool_calls) == 1
    call = first.tool_calls[0]
    assert call.name == "add_one"
    assert call.arguments == {"number": 4}
    result = json.dumps({"ok": True, "data": {"number": call.arguments["number"] + 1}})
    second = llm.create(
        "eval_judge",
        system=system,
        messages=[
            *messages,
            first.assistant_message,
            llm.Message("user", [llm.ToolResultPart(call.id, result)]),
        ],
        tools=[tool],
        provider="openai",
        effort="low",
        max_tokens=4096,
    )
    assert second.stop == "end_turn"
    assert second.text.strip()
