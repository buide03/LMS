"""Opt-in smoke tests requiring real credentials."""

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
