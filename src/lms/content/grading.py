"""Identify questions and answer formats that Moodle can grade by exact matching."""

import re
import unicodedata
from fractions import Fraction

from lms.content.latex import normalize_latex
from lms.content.qa import _unbalanced_bracket
from lms.content.schemas import Answer

MANUAL_STEM = re.compile(
    r"\b(?:chứng minh|giải thích|vì sao|tại sao|lập luận|biện luận|"
    r"trình bày (?:lời giải|cách|lí do|lý do)|nêu (?:ví dụ|nhận xét|ý kiến|lí do|lý do)|"
    r"kiểm tra (?:lại|bằng)|"
    r"dựng (?:(?:một|các) )?(?:hình|đường|tam giác|đồ thị)|vẽ(?! (?:sau|bên)\b)|"
    r"(?:bất kỳ|bất kì|tùy ý|tuỳ ý|theo ý em)|"
    r"chọn (?:các|nhiều|(?:tất cả|hai|ba|bốn|[2-9])(?: các)?) (?:phương án|đáp án|lựa chọn))\b"
)
OPEN_SELECTION = re.compile(
    r"\b(?:viết|tìm|nêu|chọn|lấy|liệt kê|cho) (?:ra )?(?:một vài|một số|"
    r"một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|[1-9][0-9]*)\s+"
    r"[^.!?\n]*?(?:liên tiếp|lớn hơn|nhỏ hơn|nằm giữa|thuộc|"
    r"(?:thoả|thỏa)(?: mãn)?(?: (?:điều kiện|các yêu cầu|yêu cầu))?|sao cho|chia hết|"
    r"có (?:mẫu(?: số)?|tử(?: số)?|tính chất))\b"
)
ORDERED_LIST = re.compile(r"\b(?:sắp xếp|xếp) .*?(?:thứ tự|tăng dần|giảm dần)\b")
EXHAUSTIVE_LIST = re.compile(
    r"\b(?:liệt kê|tìm|viết|nêu) (?:tất cả|toàn bộ|tập nghiệm|"
    r"các (?:ước|bội|phần tử|số|nghiệm))\b"
)
SUBPART = re.compile(r"(?:^|\s|;)([a-z])\)")
PAIR_STEM = re.compile(r"\b(?:cặp|tọa độ|toạ độ|hệ phương trình)\b")
SHORT_VERDICTS = {
    "có",
    "không",
    "đúng",
    "sai",
    "vô nghiệm",
    "hệ vô nghiệm",
    "phương trình vô nghiệm",
    "vô số nghiệm",
    "hệ có vô số nghiệm",
    "phương trình có vô số nghiệm",
}
DECIMAL = r"[+\-−]?(?:\d+(?:[.,]\d+)?|[.,]\d+)"
REPEATING_DECIMAL = re.compile(r"[+\-−]?\d+[.,]\d*\(\d+\)")
MATH_COMMAND = re.compile(
    r"\\(?:frac|sqrt|times|cdot|div|pm|pi|infty|emptyset|varnothing|"
    r"neq|leq|geq|circ|%|\{|\})(?![a-zA-Z])"
)
MATH_CHARACTERS = re.compile(r"[a-zA-Z0-9{}()[\]+\-−*/×÷=<>≤≥≠^_.,:%|±∅√π]+")


def _plain_stem(stem: str) -> str:
    return " ".join(unicodedata.normalize("NFC", stem).casefold().split())


def requires_manual_grading(stem: str, *, multiple_choice: bool) -> bool:
    """Catch explicit open-ended tasks even when extraction predicts auto."""
    plain = _plain_stem(stem)
    plain = re.sub(r"\b(hình|đồ thị|biểu đồ) vẽ\b", r"\1", plain)
    if MANUAL_STEM.search(plain):
        return True
    if multiple_choice:
        return False
    # A defining equation can determine a single number, including "tìm một số".
    if OPEN_SELECTION.search(plain) and not re.search(r"\bbiết rằng\b", plain):
        return True
    return bool(re.search(r"\bliệt kê\b", plain) and list_style(stem) is None)


def has_subparts(stem: str) -> bool:
    return len(set(SUBPART.findall(stem))) > 1


def list_style(stem: str) -> str | None:
    """Identify an ordered list or a set whose members must all be supplied."""
    plain = _plain_stem(stem)
    if ORDERED_LIST.search(plain):
        return "ordered"
    if EXHAUSTIVE_LIST.search(plain):
        return "set"
    return None


def short_answer_text(value: str) -> str:
    """Normalize Unicode and whitespace and unwrap an outer math delimiter."""
    value = " ".join(unicodedata.normalize("NFC", value).split())
    for left, right in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        if (
            value.startswith(left)
            and value.endswith(right)
            and len(value) > len(left + right)
        ):
            inner = value[len(left) : -len(right)].strip()
            if left not in inner and right not in inner:
                return inner
    return value


def _math_component(value: str) -> bool:
    value = normalize_latex(value)
    bare = MATH_COMMAND.sub("0", value)
    return bool(
        MATH_CHARACTERS.fullmatch(bare)
        and not re.search(r"[A-Za-z]{3,}|\.{2,}", bare)
        and _unbalanced_bracket(value, 0, len(value)) is None
    )


def _list_parts(value: str, delimiter: str) -> list[str] | None:
    parts = [short_answer_text(part) for part in value.split(delimiter)]
    if all(part and _math_component(part) for part in parts):
        return parts
    return None


def _sequence(value: str) -> list[str] | None:
    value = re.sub(r"^(?:[A-Z](?:\([^)]*\))?|Ư\([^)]*\))\s*=\s*(?=\{|\\\{)", "", value)
    value = value.replace(r"\{", "{").replace(r"\}", "}")
    if (value[:1], value[-1:]) in {("{", "}"), ("[", "]"), ("(", ")")}:
        value = value[1:-1].strip()
    # A bare decimal comma belongs to the number. Semicolons disambiguate lists.
    if ";" in value:
        return _list_parts(value, ";")
    if re.fullmatch(DECIMAL, value):
        return [value]
    if re.search(r",\s+", value):
        return _list_parts(re.sub(r",\s+", ";", value), ";")
    return _list_parts(value, ",")


def _number(value: str) -> Fraction:
    value = normalize_latex(value).replace(",", ".").replace("−", "-")
    if fraction := re.fullmatch(r"\\frac\{([+-]?\d+)\}\{([+-]?\d+)\}", value):
        return Fraction(int(fraction[1]), int(fraction[2]))
    return Fraction(value)


def normalized_list(stem: str, value: str) -> str | None:
    """Use semicolon-space separators and a stable order for complete numeric sets."""
    style = list_style(stem)
    if not style or not (parts := _sequence(short_answer_text(value))):
        return None
    if style == "set":
        try:
            parts = sorted(dict.fromkeys(parts), key=_number)
        except (ValueError, ZeroDivisionError):
            return None
    return "; ".join(normalize_latex(part) for part in parts)


def _pair(stem: str, value: str) -> tuple[str, str] | None:
    spaced_comma = re.search(r",\s+", value)
    value = normalize_latex(value)
    value, named_pair = re.subn(r"^\([a-z][;,][a-z]\)=", "", value)
    if not (value.startswith("(") and value.endswith(")")):
        return None
    inside = value[1:-1]
    if ";" in inside:
        delimiter = ";"
    elif spaced_comma or named_pair or PAIR_STEM.search(_plain_stem(stem)):
        delimiter = ","
    else:
        return None
    parts = _list_parts(inside, delimiter)
    if parts and len(parts) == 2:
        return parts[0], parts[1]
    return None


def matchable_short_answer(
    stem: str, answer: Answer, *, scalar_only: bool = False
) -> Answer | None:
    """Keep one comparable answer and canonicalize lists as plain text."""
    if answer.value is None:
        return None
    value = short_answer_text(answer.value)
    if list_style(stem):
        if not scalar_only and (value := normalized_list(stem, value)) is not None:
            return Answer(kind="text", value=value, tolerance=None)
        return None
    if _pair(stem, value):
        return None if scalar_only else answer
    if has_subparts(stem) or re.search(r"\d\s+\d", value):
        return None
    if value.casefold().rstrip(".") in SHORT_VERDICTS:
        return Answer(kind="text", value=value.rstrip("."), tolerance=None)
    compact = normalize_latex(value)
    if scalar_only and compact.count("=") > 1:
        return None
    decimal = (
        compact[1:-1] if compact.startswith("(") and compact.endswith(")") else compact
    )
    if (
        ";" not in value
        and (
            "," not in compact
            or re.fullmatch(DECIMAL, decimal)
            or REPEATING_DECIMAL.fullmatch(compact)
        )
        and _math_component(value)
    ):
        return answer
    return None


def short_answer_variants(stem: str, value: str) -> list[str]:
    """Return exact-match alternatives without turning multiplication into a wildcard."""
    value = short_answer_text(value)
    variants = [value]
    items = []
    wrapper = ("", "")
    if canonical := normalized_list(stem, value):
        items = canonical.split("; ")
    elif pair := _pair(stem, value):
        items = list(pair)
        wrapper = ("(", ")")
    if items:
        for separator in (";", "; ", ",", ", "):
            if separator == "," and any("," in part for part in items):
                continue
            variants.append(wrapper[0] + separator.join(items) + wrapper[1])
    if _math_component(value):
        variants.append(normalize_latex(value))
    return list(dict.fromkeys(re.sub(r"(?<!\\)\*", r"\\*", item) for item in variants))
