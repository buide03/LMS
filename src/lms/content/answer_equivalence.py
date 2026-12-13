"""Compare answer formats without discarding labels, units, or required order."""

import re
from decimal import Decimal, InvalidOperation

from lms.content.grading import DECIMAL, list_style, short_answer_text
from lms.content.latex import normalize_latex
from lms.content.schemas import Answer

LEAD_IN = re.compile(
    r"^(?:(?:kết quả|đáp án)(?: đúng)? (?:là|bằng)\b|"
    r"các góc(?: còn lại)? là\b|(?:kết quả|đáp án|đáp số)\s*:)[\s:]*",
    re.IGNORECASE,
)
EXPLANATION = re.compile(r"[,;]\s*(?:vì|bởi vì)\b", re.IGNORECASE)
SCIENTIFIC_POWER = re.compile(
    r"\s*(?:\\times|×)\s*10\s*\^\s*(?:\{([+-]?[0-9]+)\}|([+-]?[0-9]+))"
)
SEPARATOR = re.compile(r";|,\s*và\b|\bvà\b|,\s+|(?<=°),", re.IGNORECASE)
LABEL_TUPLE = re.compile(r"^\(\s*([A-Z](?:\s*[;,]\s*[A-Z])+)\s*\)\s*=\s*(?=\()")
TERM = re.compile(
    rf"(?:(?:∠\s*)?(?P<label>[A-Z])\s*=\s*)?"
    rf"(?P<number>{DECIMAL}(?:[eE][+-]?[0-9]+)?)\s*(?P<unit>°?)"
)

type NumericTerm = tuple[str, Decimal, str]


def _numeric_terms(value: str) -> tuple[list[NumericTerm], str] | None:
    value = LEAD_IN.sub("", value)
    value = EXPLANATION.split(value, maxsplit=1)[0].strip()
    value = re.sub(r"(?<!\.)\.$", "", value)
    value = re.sub(r"\\(?:left|right)\b|\\[,; ]", "", value)
    value = re.sub(r"\^\s*(?:\{\s*\\circ\s*\}|\\circ\b)", "°", value)
    value = SCIENTIFIC_POWER.sub(lambda m: "e" + (m[1] or m[2]), value)
    value = value.replace("{,}", ",").replace("−", "-").replace(r"\angle", "∠")
    value = value.replace(r"\{", "{").replace(r"\}", "}")
    value = re.sub(r"\$+|\\[()\[\]]", " ", value).strip()

    labels = []
    if match := LABEL_TUPLE.match(value):
        labels = re.findall(r"[A-Z]", match[1])
        value = value[match.end() :]
    opening, closing = value[:1], value[-1:]
    if (opening, closing) in {("(", ")"), ("[", "]"), ("{", "}")}:
        value = value[1:-1].strip()
    else:
        opening = ""

    terms = []
    for part in SEPARATOR.split(value):
        match = TERM.fullmatch(part.strip())
        if match is None:
            return None
        try:
            number = Decimal(match["number"].replace(",", "."))
        except InvalidOperation:
            return None
        terms.append((match["label"] or "", number, match["unit"]))
    if labels:
        if len(labels) != len(terms) or any(label for label, _, _ in terms):
            return None
        terms = [
            (label, number, unit)
            for label, (_, number, unit) in zip(labels, terms, strict=True)
        ]
    labels = [label for label, _, _ in terms if label]
    if labels and len(set(labels)) != len(terms):
        return None
    return terms, opening


def equivalent_by_normalization(first: Answer, second: Answer, stem: str) -> bool:
    """Match unambiguous format variants before asking a model to compare them."""
    if first.value is None or second.value is None:
        return False
    left, right = short_answer_text(first.value), short_answer_text(second.value)
    if first.kind == "choice" or second.kind == "choice":
        return first.kind == second.kind and left.upper() == right.upper()

    left_numeric, right_numeric = _numeric_terms(left), _numeric_terms(right)
    if left_numeric and right_numeric:
        left_terms, left_wrapper = left_numeric
        right_terms, right_wrapper = right_numeric
        style = list_style(stem)
        wrappers = {left_wrapper, right_wrapper}
        if left_terms[0][0] and right_terms[0][0]:
            return sorted(left_terms) == sorted(right_terms)
        if left_wrapper and right_wrapper and left_wrapper != right_wrapper:
            return False
        if style == "ordered" or wrappers & {"(", "["}:
            return left_terms == right_terms
        if style == "set" or "{" in wrappers:
            return set(left_terms) == set(right_terms)
        return sorted(left_terms) == sorted(right_terms)
    if left_numeric or right_numeric:
        return False

    if (
        first.kind == "expression"
        or second.kind == "expression"
        or "\\" in left + right
    ):
        left, right = normalize_latex(left), normalize_latex(right)
    else:
        left, right = left.removesuffix("."), right.removesuffix(".")
    return bool(left and left == right)
