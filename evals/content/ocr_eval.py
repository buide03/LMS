"""Evaluate OCR output against teacher-verified Markdown + LaTeX gold pages."""

from __future__ import annotations

import json
import re
import unicodedata
import warnings
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from lms.content.ocr import OCRArtifact
from lms.content.schemas import PageBlocks

CER_THRESHOLD = 0.03
FORMULA_ACCURACY_THRESHOLD = 0.95
HEADING_LABEL_ACCURACY_THRESHOLD = 0.98
MAX_WORST_ERRORS = 10

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---(?:\n|\Z)", re.DOTALL)
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*(?::?-{2,}:?\s*\|?)?\s*$")
_HR_RE = re.compile(r"^\s*-{3,}\s*$")
_HEADING_RE = re.compile(r"^\s*(#{1,4})\s+(.+?)\s*$")
_ANY_HEADING_RE = re.compile(r"^\s*#{1,6}(?:\s|$)")
_BOLD_LABEL_RE = re.compile(r"^\s*(?:>\s*)*\*\*([^*\n]+?)\*\*(?=\s|$|[.:])")
_LEADING_BOLD_LABEL_RE = re.compile(r"^\s*\*\*([^*\n]+?)\*\*[.:]?(?=\s|$)")
_HEADING_PREFIX_RE = re.compile(
    r"^(?:"
    r"chương\s+(?:\d+|[ivxlcdm]+)(?:[.:)]|\s)\s*"
    r"|bài\s+\d+(?:[.:)]|\s)\s*"
    r"|\d+(?:\.\d+)*(?:[.:)]|\s)\s*"
    r"|[ivxlcdm]+[.)]\s+"
    r"|[a-zđ][.)]\s+"
    r")",
    re.IGNORECASE,
)

_MAX_LABEL_CHARS = 50
_MAX_LABEL_WORDS = 6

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

_VI_TONE_PAIRS: dict[tuple[str, str], tuple[str, str]] = {
    ("ò", "a"): ("o", "à"),
    ("ó", "a"): ("o", "á"),
    ("ỏ", "a"): ("o", "ả"),
    ("õ", "a"): ("o", "ã"),
    ("ọ", "a"): ("o", "ạ"),
    ("Ò", "a"): ("O", "à"),
    ("Ó", "a"): ("O", "á"),
    ("Ỏ", "a"): ("O", "ả"),
    ("Õ", "a"): ("O", "ã"),
    ("Ọ", "a"): ("O", "ạ"),
    ("Ò", "A"): ("O", "À"),
    ("Ó", "A"): ("O", "Á"),
    ("Ỏ", "A"): ("O", "Ả"),
    ("Õ", "A"): ("O", "Ã"),
    ("Ọ", "A"): ("O", "Ạ"),
    ("ò", "A"): ("o", "À"),
    ("ó", "A"): ("o", "Á"),
    ("ỏ", "A"): ("o", "Ả"),
    ("õ", "A"): ("o", "Ã"),
    ("ọ", "A"): ("o", "Ạ"),
    ("ò", "e"): ("o", "è"),
    ("ó", "e"): ("o", "é"),
    ("ỏ", "e"): ("o", "ẻ"),
    ("õ", "e"): ("o", "ẽ"),
    ("ọ", "e"): ("o", "ẹ"),
    ("Ò", "e"): ("O", "è"),
    ("Ó", "e"): ("O", "é"),
    ("Ỏ", "e"): ("O", "ẻ"),
    ("Õ", "e"): ("O", "ẽ"),
    ("Ọ", "e"): ("O", "ẹ"),
    ("Ò", "E"): ("O", "È"),
    ("Ó", "E"): ("O", "É"),
    ("Ỏ", "E"): ("O", "Ẻ"),
    ("Õ", "E"): ("O", "Ẽ"),
    ("Ọ", "E"): ("O", "Ẹ"),
    ("ò", "E"): ("o", "È"),
    ("ó", "E"): ("o", "É"),
    ("ỏ", "E"): ("o", "Ẻ"),
    ("õ", "E"): ("o", "Ẽ"),
    ("ọ", "E"): ("o", "Ẹ"),
    ("ù", "y"): ("u", "ỳ"),
    ("ú", "y"): ("u", "ý"),
    ("ủ", "y"): ("u", "ỷ"),
    ("ũ", "y"): ("u", "ỹ"),
    ("ụ", "y"): ("u", "ỵ"),
    ("Ù", "y"): ("U", "ỳ"),
    ("Ú", "y"): ("U", "ý"),
    ("Ủ", "y"): ("U", "ỷ"),
    ("Ũ", "y"): ("U", "ỹ"),
    ("Ụ", "y"): ("U", "ỵ"),
    ("Ù", "Y"): ("U", "Ỳ"),
    ("Ú", "Y"): ("U", "Ý"),
    ("Ủ", "Y"): ("U", "Ỷ"),
    ("Ũ", "Y"): ("U", "Ỹ"),
    ("Ụ", "Y"): ("U", "Ỵ"),
    ("ù", "Y"): ("u", "Ỳ"),
    ("ú", "Y"): ("u", "Ý"),
    ("ủ", "Y"): ("u", "Ỷ"),
    ("ũ", "Y"): ("u", "Ỹ"),
    ("ụ", "Y"): ("u", "Ỵ"),
}


class GoldFrontmatter(BaseModel):
    model_config = ConfigDict(extra="allow")

    book_id: str
    page_no: int
    printed_page: str | int | None = None
    status: str = "draft"
    verified_by: str | None = None
    verified_at: Any = None
    verified_note: str | None = None


@dataclass(frozen=True)
class GoldPage:
    path: Path
    book_id: str
    page_no: int
    body: str
    frontmatter: GoldFrontmatter


@dataclass(frozen=True)
class HeadingOrLabel:
    kind: Literal["heading", "label"]
    text: str
    level: int | None = None

    def format_short(self) -> str:
        if self.kind == "heading":
            return f"{'#' * (self.level or 1)} {self.text}"
        return f"**{self.text}**"


@dataclass(frozen=True)
class WorstError:
    book_id: str
    page_no: int
    kind: str
    block: str
    gold: str
    ocr: str
    score: float


@dataclass(frozen=True)
class PageEvalResult:
    book_id: str
    page_no: int
    cer: float
    edits: int
    ref_chars: int
    formula_matched: int
    formula_total: int
    heading_matched: int
    heading_total: int
    sub_heading_matched: int = 0
    sub_heading_total: int = 0
    missing_ocr: bool = False


@dataclass(frozen=True)
class OCREvalReport:
    suite: str
    timestamp: str
    status: Literal["passed", "failed", "skipped"]
    books: list[str]
    pages_evaluated: int
    skipped_draft_paths: list[str]
    cer: float
    cer_edits: int
    cer_ref_chars: int
    cer_passed: bool
    formula_accuracy: float
    formula_matched: int
    formula_total: int
    formula_passed: bool
    heading_label_accuracy: float
    heading_label_matched: int
    heading_label_total: int
    heading_label_passed: bool
    missing_ocr_pages: int
    per_page: list[PageEvalResult]
    worst_errors: list[WorstError]
    sub_heading_accuracy: float = 1.0
    sub_heading_matched: int = 0
    sub_heading_total: int = 0
    result_path: str | None = None

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "suite": self.suite,
            "timestamp": self.timestamp,
            "status": self.status,
            "books": self.books,
            "pages_evaluated": self.pages_evaluated,
            "skipped_draft_pages": self.skipped_draft_paths,
            "missing_ocr_pages": self.missing_ocr_pages,
            "metrics": {
                "cer": {
                    "value": self.cer,
                    "threshold": CER_THRESHOLD,
                    "passed": self.cer_passed,
                    "edits": self.cer_edits,
                    "ref_chars": self.cer_ref_chars,
                },
                "formula_accuracy": {
                    "value": self.formula_accuracy,
                    "threshold": FORMULA_ACCURACY_THRESHOLD,
                    "passed": self.formula_passed,
                    "matched": self.formula_matched,
                    "total": self.formula_total,
                },
                "heading_label_accuracy": {
                    "value": self.heading_label_accuracy,
                    "threshold": HEADING_LABEL_ACCURACY_THRESHOLD,
                    "passed": self.heading_label_passed,
                    "matched": self.heading_label_matched,
                    "total": self.heading_label_total,
                },
                "sub_heading_accuracy": {
                    "value": self.sub_heading_accuracy,
                    "threshold": None,
                    "passed": True,
                    "advisory": True,
                    "matched": self.sub_heading_matched,
                    "total": self.sub_heading_total,
                },
            },
            "per_page": [asdict(page) for page in self.per_page],
            "worst_errors": [asdict(err) for err in self.worst_errors],
        }


def _normalize_newlines(text: str) -> str:
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def parse_gold_markdown(text: str) -> tuple[GoldFrontmatter | None, str]:
    """Split optional YAML frontmatter from the Markdown body."""
    normalized = _normalize_newlines(text)
    match = _FRONTMATTER_RE.match(normalized)
    if match is None:
        return None, normalized
    raw_yaml = match.group(1)
    body = normalized[match.end() :]
    loaded = yaml.safe_load(raw_yaml) or {}
    if not isinstance(loaded, dict):
        raise TypeError("Frontmatter YAML phải là một mapping.")
    return GoldFrontmatter.model_validate(loaded), body


def strip_frontmatter(text: str) -> str:
    normalized = _normalize_newlines(text)
    match = _FRONTMATTER_RE.match(normalized)
    return normalized[match.end() :] if match is not None else normalized


def strip_images(text: str) -> str:
    return _IMAGE_RE.sub("", text)


def normalize_vietnamese_tones(text: str) -> str:
    """Canonicalize old-style vs new-style Vietnamese tone placement (òa/oà, óa/oá, ùy/uỳ, etc.)."""
    s = unicodedata.normalize("NFC", text)
    if len(s) < 2:
        return s
    chars = list(s)
    n = len(chars)
    i = 0
    while i < n - 1:
        pair = (chars[i], chars[i + 1])
        replacement = _VI_TONE_PAIRS.get(pair)
        if replacement is not None and (i + 2 >= n or not chars[i + 2].isalpha()):
            chars[i], chars[i + 1] = replacement
            i += 2
            continue
        i += 1
    return "".join(chars)


def _scan_formulas(text: str) -> list[tuple[int, int, str]]:
    """Find ($...$) and ($$...$$) spans in order, respecting escaped $ and \\$."""
    spans: list[tuple[int, int, str]] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\":
            i += 2 if i + 1 < n else 1
            continue
        if text[i] != "$":
            i += 1
            continue
        if i + 1 < n and text[i + 1] == "$":
            j = i + 2
            closed = False
            while j < n:
                if text[j] == "\\":
                    j += 2 if j + 1 < n else 1
                    continue
                if j + 1 < n and text[j] == "$" and text[j + 1] == "$":
                    spans.append((i, j + 2, text[i + 2 : j]))
                    i = j + 2
                    closed = True
                    break
                j += 1
            if not closed:
                i += 2
            continue
        j = i + 1
        closed = False
        while j < n and text[j] != "\n":
            if text[j] == "\\":
                j += 2 if j + 1 < n else 1
                continue
            if text[j] == "$":
                if j > i + 1:
                    spans.append((i, j + 1, text[i + 1 : j]))
                    i = j + 1
                    closed = True
                break
            j += 1
        if not closed:
            i += 1
    return spans


def strip_formulas(text: str) -> str:
    """Replace inline and display math spans with single spaces."""
    spans = _scan_formulas(text)
    if not spans:
        return text
    parts: list[str] = []
    pos = 0
    for start, end, _ in spans:
        parts.append(text[pos:start])
        parts.append(" ")
        pos = end
    parts.append(text[pos:])
    return "".join(parts)


def extract_formulas(text: str) -> list[str]:
    """Extract inline ($...$) and display ($$...$$) LaTeX segments in order."""
    cleaned = strip_images(strip_frontmatter(unicodedata.normalize("NFC", text)))
    return [segment for _, _, segment in _scan_formulas(cleaned)]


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


def _is_short_label(label: str) -> bool:
    stripped = label.strip()
    return (
        bool(stripped)
        and len(stripped) <= _MAX_LABEL_CHARS
        and len(stripped.split()) <= _MAX_LABEL_WORDS
    )


def normalize_text_for_cer(text: str, *, strip_bold_labels: bool = True) -> str:
    """Normalize prose text (excluding images, frontmatter, headings, math, and optional bold labels)."""
    s = normalize_vietnamese_tones(text)
    s = strip_images(strip_frontmatter(s))
    s = strip_formulas(s)

    kept_lines: list[str] = []
    for raw_line in s.split("\n"):
        line = re.sub(r"^\s*(?:>\s*)+", "", raw_line)
        if (
            _TABLE_SEP_RE.match(line)
            or _HR_RE.match(line)
            or _ANY_HEADING_RE.match(line)
        ):
            continue
        if strip_bold_labels:
            label_match = _LEADING_BOLD_LABEL_RE.match(line)
            if label_match and _is_short_label(label_match.group(1)):
                line = line[label_match.end() :]
        line = re.sub(r"^\s*-\s+", "", line)
        line = line.replace("|", " ")
        line = re.sub(r"[#>*]", "", line)
        if line.strip():
            kept_lines.append(line)

    return re.sub(r"\s+", " ", " ".join(kept_lines)).strip()


def levenshtein_distance(a: str, b: str) -> int:
    """Compute exact character-level Levenshtein edit distance in O(min(|a|, |b|)) space."""
    if a == b:
        return 0
    prefix = 0
    limit = min(len(a), len(b))
    while prefix < limit and a[prefix] == b[prefix]:
        prefix += 1
    a_end = len(a)
    b_end = len(b)
    while a_end > prefix and b_end > prefix and a[a_end - 1] == b[b_end - 1]:
        a_end -= 1
        b_end -= 1

    s1 = a[prefix:a_end]
    s2 = b[prefix:b_end]
    if not s1:
        return len(s2)
    if not s2:
        return len(s1)
    if len(s1) < len(s2):
        s1, s2 = s2, s1

    previous = list(range(len(s2) + 1))
    for i, ch1 in enumerate(s1, start=1):
        current = [i]
        for j, ch2 in enumerate(s2, start=1):
            cost = 0 if ch1 == ch2 else 1
            current.append(
                min(
                    current[j - 1] + 1,
                    previous[j] + 1,
                    previous[j - 1] + cost,
                )
            )
        previous = current
    return previous[-1]


def compute_cer(reference: str, hypothesis: str) -> tuple[float, int, int]:
    """Return (cer, edits, ref_len) on already-normalized strings."""
    edits = levenshtein_distance(reference, hypothesis)
    ref_len = len(reference)
    if ref_len == 0:
        return (0.0 if edits == 0 else 1.0), edits, 0
    return edits / ref_len, edits, ref_len


def normalize_heading_text(text: str) -> str:
    s = normalize_vietnamese_tones(text)
    s = re.sub(r"^\s*#{1,6}\s*", "", s)
    s = s.replace("*", "")
    s = re.sub(r"\s+", " ", s).strip()
    prefix_match = _HEADING_PREFIX_RE.match(s)
    if prefix_match:
        remainder = s[prefix_match.end() :].strip()
        if remainder:
            s = remainder
    return s.casefold()


def normalize_label_text(text: str) -> str:
    s = normalize_vietnamese_tones(text)
    s = s.replace("*", "")
    s = re.sub(r"\s+", " ", s).strip().rstrip(".:").strip()
    return s.casefold()


def combine_ocr_heading_text(label: str | None, text_md: str) -> str:
    """Combine OCR heading label and text_md without duplicating an already-present prefix."""
    title = re.sub(r"^\s*#{1,6}\s*", "", text_md.strip())
    if not label:
        return title
    lbl = label.strip()
    if not lbl:
        return title
    if not title:
        return lbl
    lbl_core = lbl.rstrip(".:").strip()
    if lbl_core and re.match(
        rf"^{re.escape(lbl_core)}(?:[.:)]|\s|$)", title, re.IGNORECASE
    ):
        return title
    if re.fullmatch(r"[A-Za-zĐđ]", lbl):
        return f"{lbl}. {title}"
    return f"{lbl} {title}"


def extract_gold_headings_and_labels(
    markdown: str, *, include_level4: bool = False
) -> list[HeadingOrLabel]:
    cleaned = strip_images(strip_frontmatter(_normalize_newlines(markdown)))
    items: list[HeadingOrLabel] = []
    for line in cleaned.split("\n"):
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            if level == 4 and not include_level4:
                continue
            items.append(
                HeadingOrLabel(
                    kind="heading",
                    level=level,
                    text=normalize_heading_text(heading_match.group(2)),
                )
            )
            continue
        label_match = _BOLD_LABEL_RE.match(line)
        if label_match and _is_short_label(label_match.group(1)):
            items.append(
                HeadingOrLabel(
                    kind="label",
                    text=normalize_label_text(label_match.group(1)),
                )
            )
    return items


def extract_ocr_headings_and_labels(
    page: PageBlocks, *, include_level4: bool = False
) -> list[HeadingOrLabel]:
    items: list[HeadingOrLabel] = []
    for block in page.blocks:
        if block.kind == "figure":
            continue
        if block.kind == "heading":
            level = block.heading_level or 1
            if level == 4 and not include_level4:
                continue
            items.append(
                HeadingOrLabel(
                    kind="heading",
                    level=level,
                    text=normalize_heading_text(
                        combine_ocr_heading_text(block.label, block.text_md)
                    ),
                )
            )
        elif block.label:
            items.append(
                HeadingOrLabel(
                    kind="label",
                    text=normalize_label_text(block.label),
                )
            )
    return items


def extract_gold_subheadings(markdown: str) -> list[HeadingOrLabel]:
    """Extract level-4 (####) headings from gold Markdown as an advisory sub-metric."""
    return [
        item
        for item in extract_gold_headings_and_labels(markdown, include_level4=True)
        if item.kind == "heading" and item.level == 4
    ]


def extract_ocr_subheadings(page: PageBlocks) -> list[HeadingOrLabel]:
    """Extract level-4 headings from OCR blocks as an advisory sub-metric."""
    return [
        item
        for item in extract_ocr_headings_and_labels(page, include_level4=True)
        if item.kind == "heading" and item.level == 4
    ]


def lcs_align[T](
    gold: Sequence[T], ocr: Sequence[T]
) -> tuple[int, list[tuple[T | None, T | None]]]:
    """Align two sequences via LCS and return (matched_count, mismatch_pairs)."""
    m, n = len(gold), len(ocr)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            if gold[i] == ocr[j]:
                dp[i][j] = 1 + dp[i + 1][j + 1]
            else:
                dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])

    mismatches: list[tuple[T | None, T | None]] = []
    pending_deletes: list[T] = []
    pending_inserts: list[T] = []

    def _flush() -> None:
        nonlocal pending_deletes, pending_inserts
        paired = min(len(pending_deletes), len(pending_inserts))
        for idx in range(paired):
            mismatches.append((pending_deletes[idx], pending_inserts[idx]))
        for item in pending_deletes[paired:]:
            mismatches.append((item, None))
        for item in pending_inserts[paired:]:
            mismatches.append((None, item))
        pending_deletes = []
        pending_inserts = []

    i = j = 0
    while i < m or j < n:
        if i < m and j < n and gold[i] == ocr[j]:
            _flush()
            i += 1
            j += 1
        elif i < m and (j == n or dp[i + 1][j] >= dp[i][j + 1]):
            pending_deletes.append(gold[i])
            i += 1
        else:
            pending_inserts.append(ocr[j])
            j += 1
    _flush()
    return dp[0][0], mismatches


def load_ocr_page(path: Path) -> PageBlocks:
    raw = path.read_text(encoding="utf-8")
    try:
        return OCRArtifact.model_validate_json(raw)
    except ValidationError:
        return PageBlocks.model_validate_json(raw)


def ocr_text_from_blocks(page: PageBlocks) -> str:
    return "\n".join(block.text_md for block in page.blocks if block.kind != "figure")


def ocr_text_for_cer(page: PageBlocks) -> str:
    """Build OCR prose text for CER, excluding figures, headings, and duplicated block labels."""
    parts: list[str] = []
    for block in page.blocks:
        if block.kind in ("figure", "heading"):
            continue
        text = block.text_md
        if block.label:
            lbl_core = block.label.strip().rstrip(".:").strip()
            if lbl_core:
                text = re.sub(
                    rf"^\s*(?:>\s*)*\*\*{re.escape(lbl_core)}[.:]?\*\*[.:]?(?:\s+|$)",
                    "",
                    text,
                    flags=re.IGNORECASE,
                )
        if text.strip():
            parts.append(text)
    return "\n".join(parts)


def discover_gold_pages(
    gold_dir: Path, book_id: str | None = None
) -> tuple[list[GoldPage], list[Path]]:
    """Return (verified_pages, skipped_draft_paths) under gold_dir."""
    if not gold_dir.exists():
        return [], []

    book_dirs = (
        [gold_dir / book_id]
        if book_id is not None
        else sorted(p for p in gold_dir.iterdir() if p.is_dir())
    )
    verified: list[GoldPage] = []
    skipped_drafts: list[Path] = []

    for bdir in book_dirs:
        if not bdir.is_dir():
            continue
        for md_path in sorted(bdir.glob("p*.md")):
            frontmatter, body = parse_gold_markdown(md_path.read_text(encoding="utf-8"))
            if frontmatter is None:
                raise ValueError(f"Thiếu frontmatter YAML trong file gold: {md_path}")
            if frontmatter.status != "verified":
                warnings.warn(
                    f"Bỏ qua trang gold chưa verified ({frontmatter.status}): {md_path}",
                    UserWarning,
                    stacklevel=2,
                )
                skipped_drafts.append(md_path)
                continue
            verified.append(
                GoldPage(
                    path=md_path,
                    book_id=frontmatter.book_id,
                    page_no=frontmatter.page_no,
                    body=body,
                    frontmatter=frontmatter,
                )
            )
    verified.sort(key=lambda page: (page.book_id, page.page_no))
    return verified, skipped_drafts


def _diff_snippet(gold: str, ocr: str, radius: int = 40) -> tuple[str, str]:
    idx = 0
    limit = min(len(gold), len(ocr))
    while idx < limit and gold[idx] == ocr[idx]:
        idx += 1
    start = max(0, idx - 15)
    g_snip = gold[start : start + radius * 2]
    o_snip = ocr[start : start + radius * 2]
    if start > 0:
        g_snip = f"…{g_snip}"
        o_snip = f"…{o_snip}"
    if start + radius * 2 < len(gold):
        g_snip = f"{g_snip}…"
    if start + radius * 2 < len(ocr):
        o_snip = f"{o_snip}…"
    return g_snip, o_snip


def evaluate_page(
    gold: GoldPage, ocr_path: Path
) -> tuple[PageEvalResult, list[WorstError]]:
    gold_text_norm = normalize_text_for_cer(gold.body, strip_bold_labels=True)
    gold_formulas = [normalize_latex(f) for f in extract_formulas(gold.body)]
    gold_headings = extract_gold_headings_and_labels(gold.body)
    gold_subheadings = extract_gold_subheadings(gold.body)

    if not ocr_path.is_file():
        cer_val, edits, ref_len = compute_cer(gold_text_norm, "")
        result = PageEvalResult(
            book_id=gold.book_id,
            page_no=gold.page_no,
            cer=cer_val,
            edits=edits,
            ref_chars=ref_len,
            formula_matched=0,
            formula_total=len(gold_formulas),
            heading_matched=0,
            heading_total=len(gold_headings),
            sub_heading_matched=0,
            sub_heading_total=len(gold_subheadings),
            missing_ocr=True,
        )
        error = WorstError(
            book_id=gold.book_id,
            page_no=gold.page_no,
            kind="missing_ocr",
            block="page",
            gold=f"Trang p{gold.page_no:04} đã verified",
            ocr=f"Thiếu file OCR: {ocr_path}",
            score=10.0,
        )
        return result, [error]

    page_blocks = load_ocr_page(ocr_path)
    ocr_raw = ocr_text_from_blocks(page_blocks)
    ocr_text_norm = normalize_text_for_cer(
        ocr_text_for_cer(page_blocks), strip_bold_labels=False
    )
    ocr_formulas = [normalize_latex(f) for f in extract_formulas(ocr_raw)]
    ocr_headings = extract_ocr_headings_and_labels(page_blocks)
    ocr_subheadings = extract_ocr_subheadings(page_blocks)

    cer_val, edits, ref_len = compute_cer(gold_text_norm, ocr_text_norm)
    formula_matched, formula_mismatches = lcs_align(gold_formulas, ocr_formulas)
    formula_total = max(len(gold_formulas), len(ocr_formulas))
    heading_matched, heading_mismatches = lcs_align(gold_headings, ocr_headings)
    heading_total = max(len(gold_headings), len(ocr_headings))
    sub_heading_matched, _ = lcs_align(gold_subheadings, ocr_subheadings)
    sub_heading_total = max(len(gold_subheadings), len(ocr_subheadings))

    errors: list[WorstError] = []
    if edits > 0:
        g_snip, o_snip = _diff_snippet(gold_text_norm, ocr_text_norm)
        errors.append(
            WorstError(
                book_id=gold.book_id,
                page_no=gold.page_no,
                kind="cer",
                block=f"text (CER={cer_val * 100:.2f}%)",
                gold=g_snip,
                ocr=o_snip,
                score=1.0 + cer_val,
            )
        )
    for idx, (g_f, o_f) in enumerate(formula_mismatches, start=1):
        errors.append(
            WorstError(
                book_id=gold.book_id,
                page_no=gold.page_no,
                kind="formula",
                block=f"formula#{idx}",
                gold=g_f if g_f is not None else "<thiếu trong gold>",
                ocr=o_f if o_f is not None else "<thiếu trong OCR>",
                score=0.8,
            )
        )
    for idx, (g_h, o_h) in enumerate(heading_mismatches, start=1):
        errors.append(
            WorstError(
                book_id=gold.book_id,
                page_no=gold.page_no,
                kind="heading_label",
                block=f"heading/label#{idx}",
                gold=g_h.format_short() if g_h is not None else "<thiếu trong gold>",
                ocr=o_h.format_short() if o_h is not None else "<thiếu trong OCR>",
                score=0.9,
            )
        )

    result = PageEvalResult(
        book_id=gold.book_id,
        page_no=gold.page_no,
        cer=cer_val,
        edits=edits,
        ref_chars=ref_len,
        formula_matched=formula_matched,
        formula_total=formula_total,
        heading_matched=heading_matched,
        heading_total=heading_total,
        sub_heading_matched=sub_heading_matched,
        sub_heading_total=sub_heading_total,
        missing_ocr=False,
    )
    return result, errors


def run_ocr_eval(
    data_dir: Path,
    book_id: str | None = None,
    results_dir: Path | None = None,
) -> OCREvalReport:
    """Run content OCR evaluation and persist results JSON when evaluated."""
    gold_dir = data_dir / "eval" / "ocr_gold"
    verified_pages, skipped_drafts = discover_gold_pages(gold_dir, book_id=book_id)
    now = datetime.now(UTC)
    timestamp = now.isoformat()

    if not verified_pages:
        return OCREvalReport(
            suite="content",
            timestamp=timestamp,
            status="skipped",
            books=[],
            pages_evaluated=0,
            skipped_draft_paths=[str(p) for p in skipped_drafts],
            cer=0.0,
            cer_edits=0,
            cer_ref_chars=0,
            cer_passed=True,
            formula_accuracy=1.0,
            formula_matched=0,
            formula_total=0,
            formula_passed=True,
            heading_label_accuracy=1.0,
            heading_label_matched=0,
            heading_label_total=0,
            heading_label_passed=True,
            sub_heading_accuracy=1.0,
            sub_heading_matched=0,
            sub_heading_total=0,
            missing_ocr_pages=0,
            per_page=[],
            worst_errors=[],
            result_path=None,
        )

    per_page: list[PageEvalResult] = []
    all_errors: list[WorstError] = []
    for gold in verified_pages:
        ocr_path = data_dir / "work" / gold.book_id / "ocr" / f"p{gold.page_no:04}.json"
        page_res, page_errors = evaluate_page(gold, ocr_path)
        per_page.append(page_res)
        all_errors.extend(page_errors)

    total_edits = sum(p.edits for p in per_page)
    total_ref = sum(p.ref_chars for p in per_page)
    overall_cer = (
        (total_edits / total_ref)
        if total_ref > 0
        else (0.0 if total_edits == 0 else 1.0)
    )

    total_f_matched = sum(p.formula_matched for p in per_page)
    total_f_total = sum(p.formula_total for p in per_page)
    formula_acc = (total_f_matched / total_f_total) if total_f_total > 0 else 1.0

    total_h_matched = sum(p.heading_matched for p in per_page)
    total_h_total = sum(p.heading_total for p in per_page)
    heading_acc = (total_h_matched / total_h_total) if total_h_total > 0 else 1.0

    total_s_matched = sum(p.sub_heading_matched for p in per_page)
    total_s_total = sum(p.sub_heading_total for p in per_page)
    sub_heading_acc = (total_s_matched / total_s_total) if total_s_total > 0 else 1.0

    missing_ocr_pages = sum(1 for p in per_page if p.missing_ocr)
    cer_passed = overall_cer <= CER_THRESHOLD
    formula_passed = formula_acc >= FORMULA_ACCURACY_THRESHOLD
    heading_passed = heading_acc >= HEADING_LABEL_ACCURACY_THRESHOLD
    overall_passed = (
        cer_passed and formula_passed and heading_passed and missing_ocr_pages == 0
    )

    all_errors.sort(key=lambda e: (-e.score, e.book_id, e.page_no, e.block))
    worst_errors = all_errors[:MAX_WORST_ERRORS]
    books = sorted({p.book_id for p in verified_pages})

    out_dir = results_dir or (Path(__file__).resolve().parent / "results")
    out_dir.mkdir(parents=True, exist_ok=True)
    file_ts = now.strftime("%Y%m%dT%H%M%SZ")
    result_file = out_dir / f"{file_ts}.json"

    report = OCREvalReport(
        suite="content",
        timestamp=timestamp,
        status="passed" if overall_passed else "failed",
        books=books,
        pages_evaluated=len(per_page),
        skipped_draft_paths=[str(p) for p in skipped_drafts],
        cer=overall_cer,
        cer_edits=total_edits,
        cer_ref_chars=total_ref,
        cer_passed=cer_passed,
        formula_accuracy=formula_acc,
        formula_matched=total_f_matched,
        formula_total=total_f_total,
        formula_passed=formula_passed,
        heading_label_accuracy=heading_acc,
        heading_label_matched=total_h_matched,
        heading_label_total=total_h_total,
        heading_label_passed=heading_passed,
        sub_heading_accuracy=sub_heading_acc,
        sub_heading_matched=total_s_matched,
        sub_heading_total=total_s_total,
        missing_ocr_pages=missing_ocr_pages,
        per_page=per_page,
        worst_errors=worst_errors,
        result_path=str(result_file),
    )
    result_file.write_text(
        json.dumps(report.to_json_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report


def format_report(report: OCREvalReport) -> str:
    lines: list[str] = []
    for skipped in report.skipped_draft_paths:
        lines.append(f"Cảnh báo: Bỏ qua trang chưa verified: {skipped}")

    if report.status == "skipped":
        lines.append(
            "Cảnh báo: Không tìm thấy trang gold 'verified' nào; bỏ qua eval OCR."
        )
        return "\n".join(lines)

    sub_value = (
        f"{report.sub_heading_accuracy * 100:>11.2f}%"
        if report.sub_heading_total > 0
        else f"{'N/A':>12}"
    )

    lines.append(
        f"Kết quả eval OCR ({report.pages_evaluated} trang verified, "
        f"sách: {', '.join(report.books)}):"
    )
    lines.append(
        f"{'Chỉ số':<26} {'Giá trị':>12} {'Ngưỡng':>12} "
        f"{'Chi tiết':>18} {'Trạng thái':>12} {'Chỉ số phụ':>16}"
    )
    lines.append("-" * 100)
    lines.append(
        f"{'CER văn bản':<26} {report.cer * 100:>11.2f}% "
        f"{'<= ' + f'{CER_THRESHOLD * 100:.0f}%':>12} "
        f"{f'{report.cer_edits}/{report.cer_ref_chars}':>18} "
        f"{'ĐẠT' if report.cer_passed else 'KHÔNG ĐẠT':>12} "
        f"{'-':>16}"
    )
    lines.append(
        f"{'Công thức LaTeX':<26} {report.formula_accuracy * 100:>11.2f}% "
        f"{'>= ' + f'{FORMULA_ACCURACY_THRESHOLD * 100:.0f}%':>12} "
        f"{f'{report.formula_matched}/{report.formula_total}':>18} "
        f"{'ĐẠT' if report.formula_passed else 'KHÔNG ĐẠT':>12} "
        f"{'-':>16}"
    )
    lines.append(
        f"{'Heading / nhãn':<26} {report.heading_label_accuracy * 100:>11.2f}% "
        f"{'>= ' + f'{HEADING_LABEL_ACCURACY_THRESHOLD * 100:.0f}%':>12} "
        f"{f'{report.heading_label_matched}/{report.heading_label_total}':>18} "
        f"{'ĐẠT' if report.heading_label_passed else 'KHÔNG ĐẠT':>12} "
        f"{f'#### {report.sub_heading_matched}/{report.sub_heading_total}':>16}"
    )
    lines.append(
        f"{'Tiểu mục #### (phụ)':<26} {sub_value} "
        f"{'-':>12} "
        f"{f'{report.sub_heading_matched}/{report.sub_heading_total}':>18} "
        f"{'CHỈ SỐ PHỤ':>12} "
        f"{sub_value.strip():>16}"
    )

    lines.append("")
    lines.append("CER theo trang:")
    for page in report.per_page:
        note = " (thiếu OCR)" if page.missing_ocr else ""
        lines.append(
            f"  - {page.book_id} p{page.page_no:04}: "
            f"CER={page.cer * 100:.2f}% ({page.edits}/{page.ref_chars}), "
            f"công thức {page.formula_matched}/{page.formula_total}, "
            f"heading/nhãn {page.heading_matched}/{page.heading_total}, "
            f"tiểu mục #### {page.sub_heading_matched}/{page.sub_heading_total}{note}"
        )

    if report.worst_errors:
        lines.append("")
        lines.append(f"Top {len(report.worst_errors)} lỗi tệ nhất:")
        for idx, err in enumerate(report.worst_errors, start=1):
            lines.append(
                f"  {idx}. [{err.book_id} p{err.page_no:04} | {err.block}] "
                f"gold={err.gold!r} | ocr={err.ocr!r}"
            )

    if report.result_path:
        lines.append("")
        lines.append(f"Đã lưu kết quả: {report.result_path}")
    return "\n".join(lines)
