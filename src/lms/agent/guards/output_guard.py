"""Validate complete Tutor replies before delivering any model text."""

import re
from collections.abc import Set as AbstractSet

_LATEX = re.compile(
    r"\\(?P<env>begin|end)\s*\{(?P<name>[a-zA-Z]+\*?)\}"
    r"|\\(?:begin|end)\b|\\[\\\${}]|\$\$?|[{}]"
)
_LESSON_TARGET = re.compile(r"\blesson:([^\s)<>]*)", re.IGNORECASE)
_LESSON_CITATION = re.compile(r"(?<!!)\[[^\]\n]+\]\(lesson:([1-9]\d*#[^\s)#<>]+)\)")
_GENERIC_EXERCISE = re.compile(
    r"^(?:mình (?:có thể|sẵn sàng|sẽ|chỉ có thể) (?:giúp|hỗ trợ) bạn học toán\b"
    r"|bạn muốn cùng xem lại phần nào của bài\b)",
    re.IGNORECASE,
)

_ERRORS = {
    "latex": "Cân bằng dấu $ hoặc $$, ngoặc nhọn và cặp \\begin/\\end của LaTeX.",
    "lesson_link": "Chỉ dùng liên kết lesson: tới mục đã xác minh trong ngữ cảnh và kết quả tra cứu. Bỏ liên kết không có mục tương ứng.",
    "reading_source": "Chỉ dẫn một link Markdown từ <reading_sources> khi mục trực tiếp hỗ trợ câu trả lời.",
    "exercise_context": "Dựa vào một dữ kiện hoặc thao tác cụ thể trong <attempt_detail> cho câu đang làm.",
    "answer_leak": "Hãy bám vào đề và cho một gợi ý ở đúng bậc. Bỏ đáp án, kết luận, công thức cần tìm và mọi đường dẫn có thể tiết lộ chúng.",
    "word_limit": "Rút gọn câu trả lời còn tối đa 250 từ.",
}


def _balanced_latex(text: str) -> bool:
    stack: list[str] = []
    math: str | None = None
    for match in _LATEX.finditer(text):
        token = match[0]
        if match["env"] == "begin":
            stack.append(match["name"])
        elif match["env"] == "end":
            if not stack or stack.pop() != match["name"]:
                return False
        elif token in {r"\begin", r"\end"}:
            return False
        elif token == "{":
            stack.append("}")
        elif token == "}":
            if not stack or stack.pop() != token:
                return False
        elif token in {"$", "$$"}:
            if math is None:
                math = token
                stack.append(token)
            else:
                if not stack or stack.pop() != token:
                    return False
                math = None
    return not stack


def violations(text: str, lesson_links: AbstractSet[str]) -> list[str]:
    rules = []
    if not _balanced_latex(text):
        rules.append("latex")
    if lesson_targets(text) - lesson_links:
        rules.append("lesson_link")
    if len(text.split()) > 250:
        rules.append("word_limit")
    return rules


def lesson_citations(text: str) -> set[str]:
    return set(_LESSON_CITATION.findall(text))


def lesson_targets(text: str) -> set[str]:
    return set(_LESSON_TARGET.findall(text))


def generic_exercise_reply(text: str) -> bool:
    return bool(_GENERIC_EXERCISE.match(text.lstrip()))


def correction(rules: list[str]) -> str:
    return "Hãy viết lại câu trả lời. " + " ".join(_ERRORS[rule] for rule in rules)
