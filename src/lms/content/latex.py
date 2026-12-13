"""Normalize LaTeX conventions shared by OCR evaluation and answer checks."""

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from typing import cast

_CONTROL_ESCAPES = dict(zip("\a\b\f\n\r\t\v", "abfnrtv", strict=True))
_LATEX_COMMANDS = frozenset(
    [
        "alpha",
        "approx",
        "angle",
        "ast",
        "bar",
        "begin",
        "beta",
        "binom",
        "box",
        "boxed",
        "bf",
        "big",
        "bigg",
        "bigcup",
        "bigcap",
        "frac",
        "forall",
        "fbox",
        "circ",
        "ne",
        "neq",
        "neg",
        "not",
        "ni",
        "notin",
        "nmid",
        "nleq",
        "ngeq",
        "newline",
        "right",
        "rangle",
        "rbrace",
        "rbrack",
        "rceil",
        "rfloor",
        "rho",
        "rm",
        "roman",
        "rvert",
        "rVert",
        "times",
        "text",
        "textbf",
        "textit",
        "textnormal",
        "textrm",
        "textsf",
        "texttt",
        "theta",
        "tan",
        "tfrac",
        "tau",
        "tilde",
        "to",
        "triangle",
        "top",
        "vec",
        "varepsilon",
        "varphi",
        "varnothing",
        "varrho",
        "varsigma",
        "vartheta",
        "varpi",
        "vdash",
        "vert",
        "vdots",
        "vphantom",
    ]
)
_CONTROL_COMMAND = re.compile(r"(?<=\^)\v(?![A-Za-z])|[\a\b\f\n\r\t\v][A-Za-z]+")
_UNEXPECTED_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
LATEX_UNRECOVERABLE = "latex_unrecoverable"

type JsonValue = (
    str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]
)


def corrupted_latex_commands(text: str) -> Iterator[tuple[re.Match[str], str]]:
    """Find known LaTeX commands whose first letter became a control character."""
    for match in _CONTROL_COMMAND.finditer(text):
        raw = match.group()
        # A legacy degree marker uses a vertical tab directly after the caret.
        command = "circ" if raw == "\v" else _CONTROL_ESCAPES[raw[0]] + raw[1:]
        if raw == "\firc":
            command = "circ"
        if command not in _LATEX_COMMANDS:
            continue
        # A newline followed by a printed e) or e. is a subpart marker.
        if command == "ne" and text[match.end() : match.end() + 1] in {".", ")"}:
            continue
        yield match, command


def _restore_commands(text: str) -> tuple[str, int]:
    parts = []
    start = 0
    for match, command in corrupted_latex_commands(text):
        parts.extend((text[start : match.start()], "\\" + command))
        start = match.end()
    if not parts:
        return text, 0
    parts.append(text[start:])
    return "".join(parts), len(parts) // 2


def repair_latex_escapes(value: JsonValue) -> JsonValue:
    """Repair string values in a structured LLM response before publishing it."""
    if isinstance(value, str):
        return _restore_commands(value)[0]
    if isinstance(value, list):
        return [repair_latex_escapes(item) for item in value]
    if isinstance(value, dict):
        return {key: repair_latex_escapes(item) for key, item in value.items()}
    return value


@dataclass
class LatexRepair:
    restored: int = 0
    removed: int = 0

    def repair[T: JsonValue](self, value: T) -> T:
        """Clean JSON string values and count restored commands and removed controls."""
        if isinstance(value, str):
            while True:
                value, restored = _restore_commands(value)
                value, removed = _UNEXPECTED_CONTROL.subn("", value)
                self.restored += restored
                self.removed += removed
                if not removed:
                    return cast(T, value)
        if isinstance(value, list):
            return cast(T, [self.repair(item) for item in value])
        if isinstance(value, dict):
            return cast(T, {key: self.repair(item) for key, item in value.items()})
        return value


def repair_kc_proposal(
    value: dict[str, JsonValue], repair: LatexRepair
) -> tuple[dict[str, JsonValue], list[str]]:
    """Return the repaired proposal and identifiers of KC items needing review."""
    lesson_id = value.get("lesson_id")
    kcs = value.get("kcs")
    if not isinstance(lesson_id, str) or not isinstance(kcs, list):
        raise TypeError("Invalid KC proposal")
    before = repair.removed
    result = repair.repair({key: item for key, item in value.items() if key != "kcs"})
    flagged = [lesson_id] if repair.removed > before else []
    repaired_kcs = []
    for item in kcs:
        if not isinstance(item, dict) or not isinstance(code := item.get("code"), str):
            raise TypeError("Invalid KC item")
        before = repair.removed
        repaired_kcs.append(repair.repair(item))
        if repair.removed > before:
            flagged.append(code)
    result["kcs"] = repaired_kcs
    return result, flagged


_DROP_LATEX_TOKENS = frozenset(
    {
        "\\ ",
        "\\,",
        "\\;",
        "\\quad",
        "\\qquad",
        "\\left",
        "\\right",
        "\\displaystyle",
    }
)
_ALIAS_LATEX_TOKENS = {
    "\\dfrac": "\\frac",
    "\\tfrac": "\\frac",
    "\\ne": "\\neq",
    "\\le": "\\leq",
    "\\ge": "\\geq",
}
_PUNCT_TOKENS = frozenset({".", ",", ";"})


def tokenize_latex(latex: str) -> list[str]:
    """Tokenize LaTeX math into commands, braces, and chars while dropping whitespace."""
    s = unicodedata.normalize("NFC", latex)
    tokens: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "\\":
            if i + 1 >= n:
                tokens.append("\\")
                i += 1
                continue
            nxt = s[i + 1]
            if nxt == "\\":
                tokens.append("\\\\")
                i += 2
            elif nxt.isalpha():
                j = i + 2
                while j < n and s[j].isalpha():
                    j += 1
                tokens.append(s[i:j])
                i = j
            else:
                tokens.append(s[i : i + 2])
                i += 2
            continue
        tokens.append(ch)
        i += 1
    return tokens


def _unwrap_text_commands(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        if tokens[i] in ("\\text", "\\mathrm") and i + 1 < n and tokens[i + 1] == "{":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if tokens[j] == "{":
                    depth += 1
                elif tokens[j] == "}":
                    depth -= 1
                j += 1
            if depth == 0:
                out.extend(_unwrap_text_commands(tokens[i + 2 : j - 1]))
                i = j
                continue
        out.append(tokens[i])
        i += 1
    return out


def _strip_trailing_punct(buf: list[str]) -> None:
    while buf and buf[-1] in _PUNCT_TOKENS:
        if len(buf) >= 3 and buf[-3:] == [".", ".", "."]:
            break
        buf.pop()


def normalize_latex(latex: str) -> str:
    """Normalize LaTeX conventions before exact ordered comparison."""
    tokens = tokenize_latex(latex)
    tokens = [
        _ALIAS_LATEX_TOKENS.get(tok, tok)
        for tok in tokens
        if tok not in _DROP_LATEX_TOKENS
    ]
    tokens = _unwrap_text_commands(tokens)

    collapsed: list[str] = []
    i = 0
    while i < len(tokens):
        if (
            i + 2 < len(tokens)
            and tokens[i] == "{"
            and tokens[i + 1] == ","
            and tokens[i + 2] == "}"
        ):
            collapsed.append(",")
            i += 3
        else:
            collapsed.append(tokens[i])
            i += 1

    cleaned: list[str] = []
    n = len(collapsed)
    for idx, tok in enumerate(collapsed):
        if tok == "\\\\" or (
            tok == "\\end"
            and idx + 7 < n
            and "".join(collapsed[idx : idx + 8]) == "\\end{cases}"
        ):
            _strip_trailing_punct(cleaned)
        cleaned.append(tok)
    _strip_trailing_punct(cleaned)
    return "".join(cleaned)
