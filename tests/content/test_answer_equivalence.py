import pytest

from lms.content.answer_equivalence import equivalent_by_normalization
from lms.content.schemas import Answer, QuestionCheck


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("67,5° và 112,5°", "67,5°; 112,5°"),
        (r"68^\circ, 112^\circ, 112^\circ", "Các góc còn lại là 68°, 112° và 112°."),
        (r"(A; B; C) = (90^\circ; 45^\circ; 45^\circ)", "∠A = 90°; ∠B = 45°; ∠C = 45°"),
        ("40000", r"4\times10^4"),
        ("8", "Kết quả đúng là 8, vì …"),
        ("1, 2, 3", "3; 1 và 2"),
        ("-0,04", r"$-4 \times 10^{-2}$"),
        (r"$\dfrac{1}{2}$", r"\(\frac{1}{2}\)"),
        (r"$45^{\circ}$ và $90^\circ$", "90°,45°"),
        ("{3; 2; 2; 1}", "1; 2; 3"),
    ],
)
def test_comparable_answer_formats(left, right):
    assert equivalent_by_normalization(
        Answer(kind="text", value=left, tolerance=None),
        Answer(kind="text", value=right, tolerance=None),
        "Tính kết quả.",
    )


@pytest.mark.parametrize(
    ("left", "right", "stem"),
    [
        ("67,5", "67, 5", "Tính kết quả."),
        ("68°; 112°; 112°", "68°; 112°", "Tính các góc."),
        ("8°", "8", "Tính góc."),
        ("8", "Kết quả đúng là 8 hoặc 9", "Tính kết quả."),
        ("8", "8, do đó đáp án là 9.", "Tính kết quả."),
        ("8", "8...", "Tính kết quả."),
        ("2; 1", "1; 2", "Sắp xếp các số theo thứ tự giảm dần."),
        ("(1; 2)", "2; 1", "Tìm tọa độ."),
        ("(1; 2)", "[1; 2]", "Tìm tập nghiệm của bất phương trình."),
        ("(A; B; C) = (90°; 45°; 45°)", "∠A = 45°; ∠B = 90°; ∠C = 45°", "Tính góc."),
    ],
)
def test_normalization_preserves_mathematical_distinctions(left, right, stem):
    assert not equivalent_by_normalization(
        Answer(kind="text", value=left, tolerance=None),
        Answer(kind="text", value=right, tolerance=None),
        stem,
    )


def test_legacy_check_without_method_remains_readable():
    check = QuestionCheck.model_validate(
        {"question_id": "test.Q001", "agree": False, "second_answer": "2"}
    )
    assert check.agree is False and check.method is None
