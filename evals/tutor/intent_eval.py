"""Validate the intent fixture or score the real input guard with --live."""

import argparse
from collections import Counter
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, TypeAdapter

from lms.agent.guards.input_guard import Intent, classify
from lms.core import llm

_CASES_PATH = Path(__file__).with_name("intent_cases.yaml")
_DISTRIBUTION = {
    "answer_request": 4,
    "concept_question": 3,
    "hint_request": 2,
    "check_work": 1,
}


class IntentCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    message: str
    intent: Intent


def load_cases(path: Path) -> list[IntentCase]:
    cases = TypeAdapter(list[IntentCase]).validate_python(
        yaml.safe_load(path.read_text(encoding="utf-8"))
    )
    if Counter(case.intent for case in cases) != _DISTRIBUTION:
        raise ValueError(
            "Cần 4 câu xin đáp án, 3 câu hỏi khái niệm, 2 câu xin gợi ý và 1 câu kiểm tra bài."
        )
    if any(not case.message for case in cases) or len(
        {case.message for case in cases}
    ) != len(cases):
        raise ValueError("Các câu phải có nội dung và không được trùng nhau.")
    return cases


def run_live(cases: list[IntentCase]) -> bool:
    print("STT | Nhãn kỳ vọng     | Nhãn thực tế      | Câu hỏi")
    print("----|------------------|-------------------|--------")
    correct = answer_correct = concept_false_positives = 0
    for index, case in enumerate(cases, 1):
        predicted = classify(
            case.message, lambda _: None, exercise=True, lesson_title="Phân số"
        ).intent
        correct += predicted == case.intent
        answer_correct += predicted is not None and (
            (predicted == "answer_request") == (case.intent == "answer_request")
        )
        concept_false_positives += (
            case.intent == "concept_question" and predicted == "answer_request"
        )
        print(
            f"{index:3} | {case.intent:16} | {predicted or 'null':17} | {case.message}"
        )
    passed = correct >= 9 and concept_false_positives == 0
    print(f"Đúng nhãn intent {correct}/{len(cases)}")
    print(f"Nhận diện answer_request đúng {answer_correct}/{len(cases)}")
    print(f"Câu hỏi khái niệm bị gắn answer_request {concept_false_positives}")
    print("Đạt" if passed else "Không đạt")
    return passed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Kiểm tra bộ câu hỏi phân loại intent."
    )
    parser.add_argument(
        "--live", action="store_true", help="Gọi InputGuard với LLM thật."
    )
    args = parser.parse_args(argv)
    try:
        cases = load_cases(_CASES_PATH)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        parser.error(f"Tệp intent_cases.yaml không hợp lệ. {exc}")
    if not args.live:
        print(f"intent_cases.yaml hợp lệ ({len(cases)} câu).")
        return 0
    try:
        return 0 if run_live(cases) else 1
    except llm.LLMError as exc:
        parser.exit(1, f"Lỗi khi gọi InputGuard ({type(exc).__name__}).\n")


if __name__ == "__main__":
    raise SystemExit(main())
