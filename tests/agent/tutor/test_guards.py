import pytest
from pydantic import ValidationError

from lms.agent.guards.input_guard import Classification, redact_pii
from lms.agent.guards.output_guard import violations


@pytest.mark.parametrize(
    ("detail", "replacement"),
    [
        ("0901234567", "[đã ẩn số điện thoại]"),
        ("0912 345 678", "[đã ẩn số điện thoại]"),
        ("+84 912-345-678", "[đã ẩn số điện thoại]"),
        ("(+84) 98.765.4321", "[đã ẩn số điện thoại]"),
        ("(024) 3812 3456", "[đã ẩn số điện thoại]"),
        ("hs.toan+lop7@school.edu.vn", "[đã ẩn email]"),
        ("079203000123", "[đã ẩn CCCD]"),
        ("012 345 678 901", "[đã ẩn CCCD]"),
        ("số 5 phố Thái Hà, Hà Nội", "[đã ẩn địa chỉ]"),
    ],
)
def test_redacts_vietnamese_pii(detail, replacement):
    assert redact_pii(f"Thông tin: {detail}") == f"Thông tin: {replacement}"


def test_redaction_preserves_math():
    text = "Tính 42 + 6809 và 1234567890123 - 1."
    assert redact_pii(text) == text


@pytest.mark.parametrize("confidence", [-1, 1.1, float("nan")])
def test_confidence_is_validated_without_schema_bounds(confidence):
    with pytest.raises(ValidationError):
        Classification(label="on_topic", confidence=confidence)
    schema = Classification.model_json_schema()
    assert schema["additionalProperties"] is False
    assert schema["properties"]["confidence"]["type"] == "number"
    assert "minimum" not in schema["properties"]["confidence"]


@pytest.mark.parametrize(
    "text",
    [
        r"$\frac{3}{4}$",
        r"$$\begin{aligned}x&=1\\y&=2\end{aligned}$$",
        r"Bạn cần \$7. Tập hợp $\{1,2\}$.",
        r"$$\begin{cases}\frac{1}{2}&x=2\end{cases}$$",
    ],
)
def test_accepts_balanced_latex(text):
    assert violations(text, set()) == []


@pytest.mark.parametrize(
    "text",
    [
        "$1",
        "$$1$",
        "$1{$}$",
        r"$\frac{1}{2$",
        r"\end{cases}",
        r"\begin{cases}",
        r"\begin{cases}a\end{aligned}",
        r"\begin cases",
    ],
)
def test_rejects_unbalanced_latex(text):
    assert violations(text, set()) == ["latex"]


def test_lesson_links_require_exact_book_anchor_pairs():
    mapped = {"40#valid", "41#second"}
    assert violations("[Mục](lesson:40#valid) [Bài](lesson:41#second)", mapped) == []
    for invalid in ("40#second", "42#valid", "40#", "40#valid?x=1", "40#valid#extra"):
        assert violations(f"[Mục](lesson:{invalid})", mapped) == ["lesson_link"]


def test_word_limit():
    assert violations("từ " * 250, set()) == []
    assert violations("từ " * 251, set()) == ["word_limit"]
