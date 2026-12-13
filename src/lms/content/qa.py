"""Check content artifacts and prioritize OCR pages for teacher review."""

import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, PositiveInt, TypeAdapter, ValidationError
from pylatexenc.latexwalker import (
    LatexWalker,
    LatexWalkerParseError,
    get_default_latex_context_db,
)
from pylatexenc.macrospec import EnvironmentSpec, MacroSpec

from lms.content.latex import JsonValue, corrupted_latex_commands
from lms.content.manifest import read_manifest, write_atomic, write_manifest
from lms.content.ocr import OCRArtifact
from lms.content.pages import _lock_book, book_manifest_path
from lms.content.schemas import Block, PageBlocks

Severity = Literal["info", "warn", "error"]
SEVERITY_WEIGHT: dict[Severity, int] = {"info": 1, "warn": 2, "error": 3}
DOLLARS = re.compile(r"\\[\\$]|\$\$?")
BRACKETS = re.compile(r"\\[\\{}()\[\]]|[{}()\[\]]")
CLOSERS = {"}": "{", ")": "(", "]": "["}
TEXT_COMMAND = re.compile(r"\\text\s*(?=\{)|\\[\s\S]")
VIETNAMESE_LETTER = re.compile(
    r"[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]",
    re.IGNORECASE,
)
NUMBER = r"\d+(?:[.,]\d+)?"
OPERAND = rf"(?:{NUMBER}[A-Za-z]?|[A-Za-z])"
MATH_SIGNAL = re.compile(
    rf"(?<!\w)(?:{OPERAND}\s*(?:[<>]=?|[=≤≥≠+−*×·÷/^\-])\s*[+−\-]?{OPERAND}"
    rf"|{NUMBER}[A-Za-z])(?!\w)"
)
LATEX_CONTEXT = get_default_latex_context_db()
LATEX_CONTEXT.add_context_category(
    "ocr_qa",
    macros=[
        MacroSpec("dfrac", "{{"),
        MacroSpec("tfrac", "{{"),
        MacroSpec("widehat", "{"),
        MacroSpec("widetilde", "{"),
        MacroSpec("overline", "{"),
        MacroSpec("underline", "{"),
        MacroSpec("overrightarrow", "{"),
    ],
    environments=[EnvironmentSpec("cases", is_math_mode=True)],
    prepend=True,
)


class QAError(Exception):
    """OCR QA could not complete."""


class Finding(BaseModel):
    page_no: PositiveInt | None
    block_id: str | None
    check: str
    severity: Severity
    message: str
    artifact: str | None = Field(default=None, exclude_if=lambda value: value is None)


class FigureIssue(BaseModel):
    block_id: str
    code: str
    message: str


class FigureSidecar(BaseModel):
    issues: list[FigureIssue]


@dataclass(frozen=True)
class PageSummary:
    page_no: int
    score: int
    errors: int
    warnings: int


@dataclass(frozen=True)
class QAResult:
    checked_pages: int
    summaries: list[PageSummary]
    failures: dict[int, str]
    artifact_findings: list[Finding]


REPORT = TypeAdapter(list[Finding])


def _math_spans(
    text: str,
) -> tuple[list[tuple[re.Match[str], re.Match[str]]], int | None]:
    spans = []
    opening = None
    mismatch = None
    for match in DOLLARS.finditer(text):
        token = match.group()
        if not token.startswith("$"):
            continue
        if opening is None:
            opening = match
        elif token == opening.group():
            spans.append((opening, match))
            opening = None
        elif mismatch is None:
            mismatch = match.start()
    if opening is not None:
        return spans, opening.start()
    return spans, mismatch


def _with_excerpt(message: str, text: str, position: int) -> str:
    width = 78  # Reserve room for ellipses at both ends.
    start = max(0, min(position - width // 2, len(text) - width))
    end = min(start + width, len(text))
    excerpt = "".join(char if char.isprintable() else " " for char in text[start:end])
    excerpt = excerpt.strip()
    if not excerpt:
        return message
    leading = "…" if start else ""
    trailing = "…" if end < len(text) else ""
    return f"{message} Trích đoạn ‹{leading}{excerpt}{trailing}›"


def _block_finding(
    page_no: int, block: Block, check: str, severity: Severity, message: str
) -> Finding:
    return Finding(
        page_no=page_no,
        block_id=block.id,
        check=check,
        severity=severity,
        message=message,
    )


def _walker(latex: str) -> LatexWalker:
    return LatexWalker(
        latex, latex_context=LATEX_CONTEXT, tolerant_parsing=False, strict_braces=True
    )


def latex_parse(page_no: int, block: Block) -> list[Finding]:
    findings = []
    text = block.text_md
    for index, (opening, closing) in enumerate(_math_spans(text)[0], 1):
        latex = text[opening.end() : closing.start()]
        walker = _walker(latex)
        try:
            walker.get_latex_nodes(
                parsing_state=walker.make_parsing_state(in_math_mode=True)
            )
        except (LatexWalkerParseError, RecursionError) as exc:
            message = f"Không phân tích được công thức thứ {index}."
            position = opening.end()
            if isinstance(exc, LatexWalkerParseError):
                position += exc.pos or 0
                prefix = "Unexpected end of stream, was expecting "
                expected = exc.msg.removeprefix(prefix)
                if expected.startswith(r"\end{"):
                    message = f"Công thức thứ {index} thiếu {expected}."
            findings.append(
                _block_finding(
                    page_no,
                    block,
                    "latex_parse",
                    "error",
                    _with_excerpt(message, text, position),
                )
            )
    return findings


def _unbalanced_bracket(text: str, start: int, end: int) -> int | None:
    stack = []
    for match in BRACKETS.finditer(text, start, end):
        token = match.group()
        if token in CLOSERS.values():
            stack.append(match)
        elif token in CLOSERS and (not stack or stack.pop().group() != CLOSERS[token]):
            return match.start()
    return stack[-1].start() if stack else None


def delimiters_balanced(page_no: int, block: Block) -> list[Finding]:
    text = block.text_md
    spans, position = _math_spans(text)
    message = "Dấu $ hoặc $$ không cân bằng."
    if position is None:
        message = "Ngoặc trong công thức không cân bằng."
        for opening, closing in spans:
            position = _unbalanced_bracket(text, opening.end(), closing.start())
            if position is not None:
                break
    if position is None:
        return []
    return [
        _block_finding(
            page_no,
            block,
            "delimiters_balanced",
            "error",
            _with_excerpt(message, text, position),
        )
    ]


def _bad_char_message(text: str, *, artifact: bool = False) -> str | None:
    bad = {}
    for position, char in enumerate(text):
        if char == "\ufffd" or (
            char not in "\n\r\t" and unicodedata.category(char) == "Cc"
        ):
            bad.setdefault(char, position)
    if artifact:
        for match, _ in corrupted_latex_commands(text):
            bad.setdefault(text[match.start()], match.start())
    if not bad:
        return None
    codes = ", ".join(f"U+{ord(char):04X}" for char in sorted(bad))
    source = "" if artifact else " OCR"
    return _with_excerpt(f"Ký tự{source} bất thường: {codes}.", text, min(bad.values()))


def bad_chars(page_no: int, block: Block) -> list[Finding]:
    message = _bad_char_message(block.text_md)
    return (
        [_block_finding(page_no, block, "bad_chars", "error", message)]
        if message
        else []
    )


def _json_strings(value: JsonValue, location: str = "$") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield location, value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _json_strings(item, f"{location}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _json_strings(item, f"{location}.{key}")


def _artifact_findings(work: Path) -> list[Finding]:
    findings = []
    files = sorted((*work.glob("kc/*.json"), *work.glob("questions/*.json")))
    for path in files:
        artifact = path.relative_to(work).as_posix()
        try:
            document = json.loads(path.read_bytes())
        except (OSError, ValueError, RecursionError):
            findings.append(
                Finding(
                    page_no=None,
                    block_id=None,
                    artifact=artifact,
                    check="invalid_json",
                    severity="error",
                    message="Không đọc được tệp JSON.",
                )
            )
            continue
        for location, value in _json_strings(document):
            if message := _bad_char_message(value, artifact=True):
                findings.append(
                    Finding(
                        page_no=None,
                        block_id=None,
                        artifact=artifact,
                        check="bad_chars",
                        severity="error",
                        message=f"{location} · {message}",
                    )
                )
    return findings


def low_confidence(page: PageBlocks) -> list[Finding]:
    findings = [
        _block_finding(
            page.page_no,
            block,
            "low_confidence",
            "warn",
            _with_excerpt(
                "Block OCR có độ tin cậy thấp.",
                block.text_md,
                block.text_md.find("[?]"),
            ),
        )
        for block in page.blocks
        if block.confidence == "low"
    ]
    characters = sum(len(block.text_md) for block in page.blocks)
    markers = sum(block.text_md.count("[?]") for block in page.blocks)
    if markers * 50 > characters:
        text = next(block.text_md for block in page.blocks if "[?]" in block.text_md)
        findings.append(
            Finding(
                page_no=page.page_no,
                block_id=None,
                check="low_confidence",
                severity="warn",
                message=_with_excerpt(
                    f"Tỉ lệ dấu [?] trên trang vượt 2% ({markers}/{characters} ký tự).",
                    text,
                    text.index("[?]"),
                ),
            )
        )
    return findings


def empty_content_page(page: PageBlocks) -> list[Finding]:
    if page.page_type != "content" or page.blocks:
        return []
    return [
        Finding(
            page_no=page.page_no,
            block_id=None,
            check="empty_content_page",
            severity="error",
            message="Trang nội dung không có block OCR.",
        )
    ]


def figure_issues(page_no: int, sidecar: FigureSidecar | None) -> list[Finding]:
    if sidecar is None:
        return []
    return [
        Finding(
            page_no=page_no,
            block_id=issue.block_id,
            check="figure_issues",
            severity="warn",
            message=f"{issue.code}: {issue.message}",
        )
        for issue in sidecar.issues
    ]


def math_signal(page_no: int, block: Block) -> list[Finding]:
    if block.kind not in {"exercise", "example", "practice"}:
        return []
    text = block.text_md
    spans, unbalanced = _math_spans(text)
    offset = 0
    for opening, closing in spans:
        match = MATH_SIGNAL.search(text, offset, opening.start())
        if match:
            break
        offset = closing.end()
    else:
        # An unmatched opener can only affect the text after the last closed span.
        end = (
            unbalanced if unbalanced is not None and unbalanced >= offset else len(text)
        )
        match = MATH_SIGNAL.search(text, offset, end)
    if match is None:
        return []
    return [
        _block_finding(
            page_no,
            block,
            "math_signal",
            "warn",
            _with_excerpt(
                "Có biểu thức toán nằm ngoài dấu $ hoặc $$.", text, match.start()
            ),
        )
    ]


def _vietnamese_outside_text(latex: str) -> re.Match[str] | None:
    offset = 0
    walker = _walker(latex)
    for match in TEXT_COMMAND.finditer(latex):
        if match.start() < offset or not match.group().startswith(r"\text"):
            continue
        try:
            _, position, length = walker.get_latex_braced_group(match.end())
        except (LatexWalkerParseError, RecursionError):
            continue
        letter = VIETNAMESE_LETTER.search(latex, offset, match.start())
        if letter is not None:
            return letter
        offset = position + length
    return VIETNAMESE_LETTER.search(latex, offset)


def latex_suspicious(page_no: int, block: Block) -> list[Finding]:
    findings = []
    text = block.text_md
    for index, (opening, closing) in enumerate(_math_spans(text)[0], 1):
        latex = unicodedata.normalize("NFC", text[opening.end() : closing.start()])
        letter = _vietnamese_outside_text(latex)
        if letter is None:
            continue
        findings.append(
            _block_finding(
                page_no,
                block,
                "latex_suspicious",
                "warn",
                _with_excerpt(
                    f"Công thức thứ {index} có chữ tiếng Việt có dấu bên ngoài \\text{{}}.",
                    latex,
                    letter.start(),
                ),
            )
        )
    return findings


def summarize(findings: list[Finding]) -> list[PageSummary]:
    counts: dict[int, Counter[Severity]] = defaultdict(Counter)
    for finding in findings:
        if finding.page_no is not None:
            counts[finding.page_no][finding.severity] += 1
    return sorted(
        (
            PageSummary(
                page_no,
                sum(
                    SEVERITY_WEIGHT[severity] * count
                    for severity, count in totals.items()
                ),
                totals["error"],
                totals["warn"],
            )
            for page_no, totals in counts.items()
        ),
        key=lambda summary: (-summary.score, summary.page_no),
    )


def _report_path(work_dir: Path) -> Path:
    return work_dir / "qa" / "report.json"


def read_qa_report(work_dir: Path) -> list[Finding]:
    path = _report_path(work_dir)
    try:
        return REPORT.validate_json(path.read_bytes())
    except FileNotFoundError:
        return []
    except ValidationError as exc:
        raise QAError("Báo cáo QA không hợp lệ; hãy chạy lại lệnh qa.") from exc


def _check_page(directory: Path, page_no: int, llm_sha256: str | None) -> list[Finding]:
    stem = f"p{page_no:04}"
    try:
        page = OCRArtifact.model_validate_json(
            (directory / f"{stem}.json").read_bytes()
        )
    except (OSError, ValidationError) as exc:
        raise QAError("Thiếu, không đọc được hoặc sai định dạng tệp OCR.") from exc
    if page.page_no != page_no or (
        llm_sha256 is not None and page.source_sha256 != llm_sha256
    ):
        raise QAError("Tệp OCR không khớp manifest; hãy chạy lại lệnh ocr.")
    try:
        sidecar = FigureSidecar.model_validate_json(
            (directory / f"{stem}.assets.json").read_bytes()
        )
    except FileNotFoundError:
        sidecar = None
    except (OSError, ValidationError) as exc:
        raise QAError("Không đọc được hoặc sai định dạng tệp kiểm tra hình.") from exc

    findings = []
    for block in page.blocks:
        for check in (
            latex_parse,
            delimiters_balanced,
            bad_chars,
            math_signal,
            latex_suspicious,
        ):
            findings.extend(check(page_no, block))
    findings.extend(low_confidence(page))
    findings.extend(empty_content_page(page))
    findings.extend(figure_issues(page_no, sidecar))
    return findings


def run_qa(book_id: str, data_dir: Path) -> QAResult:
    path = book_manifest_path(data_dir, book_id)
    with _lock_book(path.parent):
        manifest = read_manifest(path, book_id)
        if manifest is None:
            raise QAError(f"Chạy lms-content pages --book {book_id} trước.")

        findings_by_page = {}
        failures = {}
        for page in manifest.current_pages():
            if page.steps.get("ocr") != "done":
                page.steps["qa"] = "pending"
                continue
            try:
                findings_by_page[page.page_no] = _check_page(
                    path.parent / "ocr", page.page_no, page.llm_sha256
                )
            except QAError as exc:
                failures[page.page_no] = str(exc)
                page.steps["qa"] = "failed"
            else:
                page.steps["qa"] = "done"

        summaries = summarize(
            [finding for findings in findings_by_page.values() for finding in findings]
        )
        ordered = [
            finding
            for summary in summaries
            for finding in findings_by_page[summary.page_no]
        ]
        artifact_findings = _artifact_findings(path.parent)
        try:
            write_atomic(
                _report_path(path.parent),
                REPORT.dump_json([*ordered, *artifact_findings], indent=2) + b"\n",
            )
        except OSError:
            for page in manifest.current_pages():
                if page.steps["qa"] == "done":
                    page.steps["qa"] = "failed"
            write_manifest(path, manifest)
            raise
        write_manifest(path, manifest)
    return QAResult(len(findings_by_page), summaries, failures, artifact_findings)
