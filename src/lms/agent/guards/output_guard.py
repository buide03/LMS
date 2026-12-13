"""Validate complete Tutor replies before delivering any model text."""

import re
from collections.abc import Set as AbstractSet

_LATEX = re.compile(
    r"\\(?P<env>begin|end)\s*\{(?P<name>[a-zA-Z]+\*?)\}"
    r"|\\(?:begin|end)\b|\\[\\\${}]|\$\$?|[{}]"
)
_LESSON_TARGET = re.compile(r"\blesson:([^\s)<>]*)", re.IGNORECASE)

_ERRORS = {
    "latex": "Cân bằng dấu $ hoặc $$, ngoặc nhọn và cặp \\begin/\\end của LaTeX.",
    "lesson_link": "Chỉ dùng liên kết lesson: tới mục đã xác minh trong ngữ cảnh và kết quả tra cứu. Bỏ liên kết không có mục tương ứng.",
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
    if any(target not in lesson_links for target in _LESSON_TARGET.findall(text)):
        rules.append("lesson_link")
    if len(text.split()) > 250:
        rules.append("word_limit")
    return rules


def correction(rules: list[str]) -> str:
    return "Hãy viết lại câu trả lời. " + " ".join(_ERRORS[rule] for rule in rules)
