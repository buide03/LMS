"""Parse teacher-uploaded PDF/DOCX/text worksheets and extract quiz drafts via LLM."""

import io
import json
import math
import re
import zipfile
from base64 import b64encode
from collections.abc import Callable
from functools import cache
from html import escape
from importlib.resources import files
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

import pymupdf
from pydantic import BaseModel, ConfigDict

from lms.content.latex import repair_latex_escapes
from lms.core import llm
from lms.core.llm.errors import LLMTruncated
from lms.core.llm.types import ImagePart, Message, TextPart
from lms.core.tracing import span

TASK = "question_extract"
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_DOCX_ENTRIES = 500
MAX_DOCX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_DOCX_IMAGES = 6
MAX_PDF_PAGES = 20
MAX_PDF_IMAGE_PAGES = 8
MAX_TEXT_CHARS = 60_000
MAX_QUESTIONS = 100

_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MATH_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_CHOICE_PREFIX = re.compile(r"^\s*(?:[A-Da-d])\s*[.):\-]\s*")
_DTD_DECL = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


class TeacherUploadError(Exception):
    """Raised when an uploaded worksheet cannot be decoded or yields no valid questions."""


class CourseKcOption(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    code: str
    name: str


class DraftChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: Literal["A", "B", "C", "D"]
    text_md: str


class DraftQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: Literal["mcq", "numeric", "short", "essay"]
    stem_md: str
    choices: list[DraftChoice]
    answer: str | None
    tolerance: float | None
    solution_md: str
    kc_code: str | None
    difficulty: Literal["easy", "medium", "hard"]


class ExtractedQuizPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    suggested_title: str
    questions: list[DraftQuestion]


class ExtractedDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str
    images: list[tuple[str, str]]
    page_count: int


@cache
def _system_prompt() -> str:
    return (
        files("lms.content.prompts")
        .joinpath("teacher_quiz_extract_vi.md")
        .read_text(encoding="utf-8")
    )


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _omml_to_latex(node: ET.Element) -> str:
    """Convert common Word Equation Editor (OMML) nodes into readable LaTeX."""
    name = _local_tag(node.tag)
    if name == "t":
        return node.text or ""
    if name == "f":
        num = node.find(f"{_MATH_NS}num")
        den = node.find(f"{_MATH_NS}den")
        num_tex = _omml_children(num) if num is not None else ""
        den_tex = _omml_children(den) if den is not None else ""
        return rf"\frac{{{num_tex}}}{{{den_tex}}}"
    if name == "sSup":
        base = node.find(f"{_MATH_NS}e")
        sup = node.find(f"{_MATH_NS}sup")
        b_tex = _omml_children(base) if base is not None else ""
        s_tex = _omml_children(sup) if sup is not None else ""
        return f"{b_tex}^{{{s_tex}}}"
    if name == "sSub":
        base = node.find(f"{_MATH_NS}e")
        sub = node.find(f"{_MATH_NS}sub")
        b_tex = _omml_children(base) if base is not None else ""
        s_tex = _omml_children(sub) if sub is not None else ""
        return f"{b_tex}_{{{s_tex}}}"
    if name == "sSubSup":
        base = node.find(f"{_MATH_NS}e")
        sub = node.find(f"{_MATH_NS}sub")
        sup = node.find(f"{_MATH_NS}sup")
        b_tex = _omml_children(base) if base is not None else ""
        sub_tex = _omml_children(sub) if sub is not None else ""
        sup_tex = _omml_children(sup) if sup is not None else ""
        return f"{b_tex}_{{{sub_tex}}}^{{{sup_tex}}}"
    if name == "rad":
        deg = node.find(f"{_MATH_NS}deg")
        base = node.find(f"{_MATH_NS}e")
        deg_tex = (_omml_children(deg) if deg is not None else "").strip()
        base_tex = _omml_children(base) if base is not None else ""
        if deg_tex:
            return rf"\sqrt[{deg_tex}]{{{base_tex}}}"
        return rf"\sqrt{{{base_tex}}}"
    if name == "d":
        dpr = node.find(f"{_MATH_NS}dPr")
        beg = "("
        end = ")"
        if dpr is not None:
            b_el = dpr.find(f"{_MATH_NS}begChr")
            e_el = dpr.find(f"{_MATH_NS}endChr")
            if b_el is not None:
                beg = b_el.attrib.get(f"{_MATH_NS}val", beg)
            if e_el is not None:
                end = e_el.attrib.get(f"{_MATH_NS}val", end)
        elems = [_omml_children(e) for e in node.findall(f"{_MATH_NS}e")]
        return f"{beg}{', '.join(elems)}{end}"
    if name == "eqArr":
        rows = [_omml_children(e) for e in node.findall(f"{_MATH_NS}e")]
        return r"\begin{cases} " + r" \\ ".join(rows) + r" \end{cases}"
    if name in {
        "rPr",
        "ctrlPr",
        "fPr",
        "dPr",
        "radPr",
        "sSupPr",
        "sSubPr",
        "sSubSupPr",
    }:
        return ""
    return _omml_children(node)


def _omml_children(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return "".join(_omml_to_latex(child) for child in node)


def _paragraph_text(paragraph: ET.Element) -> str:
    chunks: list[str] = []
    for child in paragraph:
        tag = child.tag
        if tag == f"{_WORD_NS}r":
            for item in child:
                if item.tag == f"{_WORD_NS}t" and item.text:
                    chunks.append(item.text)
                elif item.tag in {f"{_WORD_NS}br", f"{_WORD_NS}cr"}:
                    chunks.append("\n")
                elif item.tag == f"{_WORD_NS}tab":
                    chunks.append("\t")
        elif tag == f"{_WORD_NS}hyperlink":
            chunks.append(_paragraph_text(child))
        elif tag in {f"{_MATH_NS}oMath", f"{_MATH_NS}oMathPara"}:
            tex = _omml_to_latex(child).strip()
            if tex:
                chunks.append(f" ${tex}$ ")
    return "".join(chunks).strip()


def _parse_docx(data: bytes) -> ExtractedDocument:
    if not data:
        raise TeacherUploadError("Tệp Word (.docx) trống.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise TeacherUploadError(
            "Tệp .docx không đúng định dạng Word 2007+ (hãy lưu dưới dạng .docx hoặc .pdf)."
        ) from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_DOCX_ENTRIES:
            raise TeacherUploadError("Tệp .docx chứa quá nhiều thành phần nén.")
        total_uncompressed = sum(max(0, info.file_size) for info in infos)
        if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
            raise TeacherUploadError(
                "Dung lượng giải nén của tệp .docx vượt quá giới hạn an toàn (25 MB)."
            )
        names = {info.filename for info in infos}
        if "word/document.xml" not in names:
            raise TeacherUploadError(
                "Tệp .docx thiếu nội dung văn bản word/document.xml."
            )

        xml_bytes = archive.read("word/document.xml")
        if _DTD_DECL.search(xml_bytes):
            raise TeacherUploadError(
                "Tệp .docx chứa khai báo thực thể XML không an toàn."
            )
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError as exc:
            raise TeacherUploadError(
                "Không đọc được cấu trúc XML của tệp .docx."
            ) from exc

        body = root.find(f"{_WORD_NS}body")
        lines: list[str] = []
        if body is not None:
            for block in body:
                if block.tag == f"{_WORD_NS}p":
                    text = _paragraph_text(block)
                    if text:
                        lines.append(text)
                elif block.tag == f"{_WORD_NS}tbl":
                    for row in block.findall(f"{_WORD_NS}tr"):
                        cells = []
                        for cell in row.findall(f"{_WORD_NS}tc"):
                            cell_lines = [
                                _paragraph_text(p)
                                for p in cell.findall(f".//{_WORD_NS}p")
                            ]
                            cleaned = " ".join(x for x in cell_lines if x)
                            if cleaned:
                                cells.append(cleaned)
                        if cells:
                            lines.append(" | ".join(cells))

        images: list[tuple[str, str]] = []
        media_EXT = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
        }
        for info in infos:
            if len(images) >= MAX_DOCX_IMAGES:
                break
            if not info.filename.startswith("word/media/") or info.file_size <= 0:
                continue
            ext = Path(info.filename).suffix.lower()
            mime = media_EXT.get(ext)
            if mime and info.file_size <= 4 * 1024 * 1024:
                raw_img = archive.read(info.filename)
                images.append((mime, b64encode(raw_img).decode("ascii")))

    joined = "\n".join(lines).strip()
    if not joined and not images:
        raise TeacherUploadError(
            "Không tìm thấy văn bản hay hình ảnh câu hỏi nào trong tệp .docx."
        )
    return ExtractedDocument(
        text=joined[:MAX_TEXT_CHARS],
        images=images,
        page_count=1,
    )


def _parse_pdf(data: bytes) -> ExtractedDocument:
    if not data:
        raise TeacherUploadError("Tệp PDF trống.")
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise TeacherUploadError(
            "Không đọc được tệp PDF. Vui lòng kiểm tra tệp không bị hỏng."
        ) from exc

    with doc:
        if doc.needs_pass:
            raise TeacherUploadError(
                "Tệp PDF đang đặt mật khẩu bảo vệ. Hãy mở khoá trước khi tải lên."
            )
        page_count = doc.page_count
        if page_count < 1:
            raise TeacherUploadError("Tệp PDF không có trang nào.")
        if page_count > MAX_PDF_PAGES:
            raise TeacherUploadError(
                f"Tệp PDF có {page_count} trang (tối đa {MAX_PDF_PAGES} trang cho một đề kiểm tra/bài tập)."
            )

        page_texts: list[str] = []
        images: list[tuple[str, str]] = []
        matrix = pymupdf.Matrix(1.5, 1.5)
        for idx in range(page_count):
            page = doc.load_page(idx)
            txt = page.get_text("text").strip()
            if txt:
                page_texts.append(f"--- Trang {idx + 1} ---\n{txt}")
            if idx < MAX_PDF_IMAGE_PAGES:
                pix = page.get_pixmap(matrix=matrix, alpha=False)
                png_bytes = pix.tobytes("png")
                images.append(("image/png", b64encode(png_bytes).decode("ascii")))

    joined = "\n\n".join(page_texts).strip()
    if not joined and not images:
        raise TeacherUploadError("Tệp PDF không có nội dung để trích xuất.")
    return ExtractedDocument(
        text=joined[:MAX_TEXT_CHARS],
        images=images,
        page_count=page_count,
    )


def _parse_plain_text(data: bytes) -> ExtractedDocument:
    for enc in ("utf-8-sig", "utf-8", "utf-16"):
        try:
            decoded = data.decode(enc).strip()
            break
        except UnicodeDecodeError:
            continue
    else:
        raise TeacherUploadError("Tệp văn bản phải được mã hoá UTF-8.")
    if not decoded:
        raise TeacherUploadError("Nội dung tệp văn bản đang trống.")
    return ExtractedDocument(
        text=decoded[:MAX_TEXT_CHARS],
        images=[],
        page_count=1,
    )


def parse_uploaded_document(
    *,
    filename: str | None,
    file_bytes: bytes | None,
    pasted_text: str | None = None,
) -> ExtractedDocument:
    """Decode an uploaded .pdf, .docx, .txt/.md file and/or pasted worksheet text."""
    extra_text = (pasted_text or "").strip()
    if file_bytes is not None and len(file_bytes) > 0:
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            raise TeacherUploadError("Dung lượng tệp vượt quá giới hạn 15 MB.")
        ext = Path(filename or "").suffix.lower()
        if ext == ".pdf" or file_bytes.startswith(b"%PDF-"):
            doc = _parse_pdf(file_bytes)
        elif ext == ".docx":
            doc = _parse_docx(file_bytes)
        elif ext == ".doc":
            raise TeacherUploadError(
                "Định dạng Word cũ (.doc) không được hỗ trợ trực tiếp. Hãy lưu lại thành .docx hoặc .pdf rồi tải lên."
            )
        elif ext in {".txt", ".md"}:
            doc = _parse_plain_text(file_bytes)
        else:
            raise TeacherUploadError("Chỉ hỗ trợ tệp .pdf, .docx, .txt hoặc .md.")
        if extra_text:
            combined = (doc.text + "\n\n" + extra_text).strip()[:MAX_TEXT_CHARS]
            return ExtractedDocument(
                text=combined,
                images=doc.images,
                page_count=doc.page_count,
            )
        return doc

    if extra_text:
        return ExtractedDocument(
            text=extra_text[:MAX_TEXT_CHARS],
            images=[],
            page_count=1,
        )
    raise TeacherUploadError(
        "Vui lòng chọn tệp đề bài (.pdf, .docx, .txt, .md) hoặc dán nội dung câu hỏi."
    )


def _clean_tex(text: str) -> str:
    return repair_latex_escapes(text).strip()


def normalize_draft(
    raw: ExtractedQuizPayload,
    *,
    valid_kc_codes: set[str],
    fallback_title: str,
) -> ExtractedQuizPayload:
    """Clean and validate LLM-extracted draft questions before returning them to Moodle."""
    normalized: list[DraftQuestion] = []
    for item in raw.questions[:MAX_QUESTIONS]:
        stem = _clean_tex(item.stem_md)
        if not stem:
            continue
        qtype = item.type
        solution = _clean_tex(item.solution_md)
        kc = item.kc_code.strip() if item.kc_code else None
        if kc not in valid_kc_codes:
            kc = None

        choices: list[DraftChoice] = []
        answer = item.answer.strip() if item.answer else None
        tolerance: float | None = None

        if qtype == "mcq":
            by_key: dict[str, str] = {}
            for ch in item.choices:
                cleaned_choice = _CHOICE_PREFIX.sub("", _clean_tex(ch.text_md)).strip()
                if cleaned_choice and ch.key not in by_key:
                    by_key[ch.key] = cleaned_choice
            ordered_keys: list[Literal["A", "B", "C", "D"]] = ["A", "B", "C", "D"]
            choices = [
                DraftChoice(key=k, text_md=by_key[k])
                for k in ordered_keys
                if k in by_key
            ]
            if len(choices) < 2:
                qtype = "short" if answer else "essay"
                choices = []
            else:
                upper_ans = (answer or "").upper().strip(" .)")
                valid_choice_keys = {c.key for c in choices}
                answer = upper_ans if upper_ans in valid_choice_keys else choices[0].key

        if qtype == "numeric":
            num_text = (answer or "").replace(",", ".").strip()
            try:
                float(num_text)
            except ValueError:
                qtype = "short" if num_text else "essay"
                answer = num_text or None
            else:
                answer = num_text
                if (
                    item.tolerance is not None
                    and math.isfinite(item.tolerance)
                    and item.tolerance >= 0
                ):
                    tolerance = round(float(item.tolerance), 6)
                else:
                    tolerance = 0.0

        if qtype == "short" and not answer:
            qtype = "essay"
            answer = None

        if qtype == "essay":
            choices = []
            answer = None
            tolerance = None

        normalized.append(
            DraftQuestion(
                type=qtype,
                stem_md=stem,
                choices=choices,
                answer=answer,
                tolerance=tolerance,
                solution_md=solution,
                kc_code=kc,
                difficulty=item.difficulty,
            )
        )

    if not normalized:
        raise TeacherUploadError(
            "AI không tìm thấy câu hỏi hợp lệ nào trong tài liệu đã tải lên. Hãy kiểm tra lại tệp đề bài."
        )

    title = raw.suggested_title.strip() or fallback_title
    return ExtractedQuizPayload(suggested_title=title[:200], questions=normalized)


def extract_quiz_draft(
    *,
    filename: str | None,
    file_bytes: bytes | None,
    pasted_text: str | None = None,
    teacher_note: str | None = None,
    course_kcs: list[CourseKcOption] | None = None,
    ref: str | None = None,
    capture_text: Callable[[str], None] | None = None,
) -> ExtractedQuizPayload:
    """Parse an uploaded teacher worksheet/exam and invoke the configured LLM to extract questions."""
    with span("teacher_upload.read_file"):
        doc = parse_uploaded_document(
            filename=filename,
            file_bytes=file_bytes,
            pasted_text=pasted_text,
        )
        if capture_text and doc.text:
            capture_text(doc.text)
    kc_list = course_kcs or []
    valid_kcs = {item.code for item in kc_list if item.code}
    kc_payload = [{"code": item.code, "name": item.name} for item in kc_list[:250]]

    xml_sections = [
        "<course_kcs>"
        + escape(json.dumps(kc_payload, ensure_ascii=False), quote=False)
        + "</course_kcs>",
    ]
    if filename:
        xml_sections.append(
            f"<source_filename>{escape(Path(filename).name, quote=False)}</source_filename>"
        )
    if teacher_note and teacher_note.strip():
        xml_sections.append(
            f"<teacher_note>{escape(teacher_note.strip()[:1000], quote=False)}</teacher_note>"
        )
    xml_sections.append(
        "<document_text>\n"
        + escape(
            doc.text
            or "(Tài liệu dạng hình ảnh scan — hãy đọc các ảnh trang đính kèm.)",
            quote=False,
        )
        + "\n</document_text>"
    )

    user_parts: list[TextPart | ImagePart] = [TextPart(text="\n".join(xml_sections))]
    for media_type, data_b64 in doc.images:
        user_parts.append(ImagePart(media_type=media_type, data_b64=data_b64))

    system = [TextPart(text=_system_prompt(), cache=True)]
    messages = [Message(role="user", parts=user_parts)]

    with span("teacher_upload.extract_questions"):
        try:
            parsed = llm.parse(
                TASK,
                system=system,
                messages=messages,
                output_model=ExtractedQuizPayload,
                max_tokens=8192,
                ref=ref,
            )
        except LLMTruncated:
            parsed = llm.parse(
                TASK,
                system=system,
                messages=messages,
                output_model=ExtractedQuizPayload,
                max_tokens=16384,
                ref=ref,
            )

    fallback_title = (
        Path(filename).stem.replace("_", " ").strip() if filename else "Đề kiểm tra mới"
    )
    with span("teacher_upload.validate"):
        return normalize_draft(
            parsed,
            valid_kc_codes=valid_kcs,
            fallback_title=fallback_title or "Đề kiểm tra mới",
        )
