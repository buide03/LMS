"""Normalize LaTeX conventions shared by OCR evaluation and answer checks."""

import re
import unicodedata
from collections.abc import Iterator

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
        "boxed",
        "big",
        "bigg",
        "bigcup",
        "bigcap",
        "frac",
        "forall",
        "fbox",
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
_CONTROL_COMMAND = re.compile(r"[\a\b\f\n\r\t\v][A-Za-z]+")

type JsonValue = (
    str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]
)


def corrupted_latex_commands(text: str) -> Iterator[tuple[re.Match[str], str]]:
    """Find known LaTeX commands whose first letter became a control character."""
    for match in _CONTROL_COMMAND.finditer(text):
        raw = match.group()
        command = _CONTROL_ESCAPES[raw[0]] + raw[1:]
        if command not in _LATEX_COMMANDS:
            continue
        # A newline followed by a printed e) or e. is a subpart marker.
        if command == "ne" and text[match.end() : match.end() + 1] in {".", ")"}:
            continue
        yield match, command


def _repair_text(text: str) -> str:
    parts = []
    start = 0
    for match, command in corrupted_latex_commands(text):
        parts.extend((text[start : match.start()], "\\" + command))
        start = match.end()
    return "".join([*parts, text[start:]]) if parts else text


def repair_latex_escapes(value: JsonValue) -> JsonValue:
    """Repair string values in a structured LLM response before publishing it."""
    if isinstance(value, str):
        return _repair_text(value)
    if isinstance(value, list):
        return [repair_latex_escapes(item) for item in value]
    if isinstance(value, dict):
        return {key: repair_latex_escapes(item) for key, item in value.items()}
    return value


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
