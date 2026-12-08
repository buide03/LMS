import pytest

from lms.core import llm
from lms.core.config import get_settings


@pytest.mark.live
def test_live_create() -> None:
    key = get_settings().anthropic_api_key
    if key is None or key.get_secret_value().startswith("example-"):
        pytest.skip(
            "Set ANTHROPIC_API_KEY and migrate PostgreSQL before running the live test"
        )

    message = llm.create(
        "eval_judge",
        system="Trả lời ngắn gọn bằng tiếng Việt.",
        messages=[{"role": "user", "content": "Một cộng một bằng mấy?"}],
        max_tokens=1024,
        effort="low",
    )

    assert message.stop_reason == "end_turn"
    assert any(block.type == "text" and block.text for block in message.content)
