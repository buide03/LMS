import json

import pytest

from lms.agent.tutor.trace_payload import bounded_payload


@pytest.mark.parametrize(
    ("kind", "limit"), [("tool_io", 4096), ("answer", 32768), ("draft", 32768)]
)
def test_redact_nested_payload_before_utf8_truncation(kind, limit):
    value = {"test&#64;example.invalid": ["0901 234 567", 'đ\\"' * 33_000]}
    result = bounded_payload(kind, value)
    serialized = json.dumps(result, ensure_ascii=False)
    assert result["truncated"] is True
    assert "example.invalid" not in serialized and "0901 234 567" not in serialized
    assert len(serialized.encode()) <= limit
    assert "đ" in result["preview"]
