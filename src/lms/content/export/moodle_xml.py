"""Build Moodle question bank XML from approved questions."""

import re
from base64 import b64encode
from collections.abc import Sequence
from html import escape
from urllib.parse import quote
from xml.etree import ElementTree as ET

from lms.content.export.assets import IMAGE, ExportError, LessonAssets
from lms.content.grading import list_style, short_answer_variants
from lms.content.qa import _math_spans
from lms.content.schemas import QuestionItem

QUESTION_TYPES = {
    "mcq": "multichoice",
    "numeric": "numerical",
    "short": "shortanswer",
    "essay": "essay",
}
MATHJAX = re.compile(r"\\\((.*?)\\\)|\\\[(.*?)\\\]", re.DOTALL)
DIFFICULTY_ORDER = {"easy": 0, "medium": 1, "hard": 2}


def to_mathjax(text: str) -> str:
    spans, _ = _math_spans(text)
    parts = []
    offset = 0
    for opening, closing in spans:
        left, right = (r"\[", r"\]") if opening.group() == "$$" else (r"\(", r"\)")
        parts.extend(
            (
                text[offset : opening.start()],
                left,
                text[opening.end() : closing.start()],
                right,
            )
        )
        offset = closing.end()
    parts.append(text[offset:])
    return "".join(parts)


def _escaped_html(text: str) -> str:
    """Preserve newlines inside MathJax spans while rendering prose line breaks."""
    parts = []
    offset = 0
    text = to_mathjax(text)
    for math in MATHJAX.finditer(text):
        parts.extend(
            (
                escape(text[offset : math.start()]).replace("\n", "<br />\n"),
                escape(math.group()),
            )
        )
        offset = math.end()
    parts.append(escape(text[offset:]).replace("\n", "<br />\n"))
    return "".join(parts)


def _text(parent: ET.Element, tag: str, value: str) -> ET.Element:
    field = ET.SubElement(parent, tag)
    field.text = value
    return field


def _image(name: str, alt: str) -> str:
    return f'<img src="@@PLUGINFILE@@/{quote(name)}" alt="{escape(alt)}" />'


def _rich_text(
    field: ET.Element,
    markdown: str,
    assets: LessonAssets,
    figures: Sequence[str] = (),
) -> None:
    field.set("format", "html")
    used: dict[str, None] = {}
    parts = []
    offset = 0
    for match in IMAGE.finditer(markdown):
        name = assets.add(match["path"])
        alt = re.sub(r"\\([\\\[\]])", r"\1", match["alt"])
        parts.extend(
            (_escaped_html(markdown[offset : match.start()]), _image(name, alt))
        )
        used[name] = None
        offset = match.end()
    parts.append(_escaped_html(markdown[offset:]))
    for reference in figures:
        name = assets.add(reference)
        if name not in used:
            parts.extend(("<br />\n", _image(name, "Hình minh họa")))
            used[name] = None
    _text(field, "text", "".join(parts))
    for name in used:
        file = ET.SubElement(field, "file", name=name, path="/", encoding="base64")
        file.text = b64encode(assets.files[name]).decode("ascii")


def _answers(node: ET.Element, question: QuestionItem, assets: LessonAssets) -> None:
    value = question.answer.value
    if question.type == "essay":
        _text(node, "responseformat", "editor")
        _text(node, "attachments", "1")
        _rich_text(
            ET.SubElement(node, "graderinfo"), question.solution_md or "", assets
        )
        return
    if value is None:
        raise ExportError(f"Câu {question.question_id} thiếu đáp án để xuất Moodle.")
    if question.type == "mcq":
        _text(node, "single", "true")
        _text(node, "shuffleanswers", "false")
        _text(node, "answernumbering", "ABCD")
        for choice in question.choices:
            answer = ET.SubElement(
                node, "answer", fraction="100" if choice.key == value else "0"
            )
            _rich_text(answer, choice.text_md, assets)
    elif question.type == "numeric":
        answer = ET.SubElement(
            node, "answer", fraction="100", format="moodle_auto_format"
        )
        _text(answer, "text", value.strip().replace(",", "."))
        _text(answer, "tolerance", str(question.answer.tolerance or 0))
    else:
        _text(node, "usecase", "0")
        for variant in short_answer_variants(question.stem_md, value):
            answer = ET.SubElement(node, "answer", fraction="100", format="plain_text")
            _text(answer, "text", variant)


def moodle_xml(
    book_id: str, lesson_id: str, questions: list[QuestionItem], assets: LessonAssets
) -> bytes:
    quiz = ET.Element("quiz")
    category = ET.SubElement(quiz, "question", type="category")
    _text(
        ET.SubElement(category, "category"), "text", f"$course$/{book_id}/{lesson_id}"
    )

    for question in sorted(
        questions, key=lambda item: DIFFICULTY_ORDER[item.difficulty]
    ):
        node = ET.SubElement(quiz, "question", type=QUESTION_TYPES[question.type])
        _text(ET.SubElement(node, "name"), "text", question.question_id)
        _rich_text(
            ET.SubElement(node, "questiontext"),
            question.stem_md + "\n\nNhập các phần tử theo thứ tự tăng dần."
            if question.type == "short" and list_style(question.stem_md) == "set"
            else question.stem_md,
            assets,
            question.figure_assets,
        )
        if question.type != "essay":
            _rich_text(
                ET.SubElement(node, "generalfeedback"),
                question.solution_md or "",
                assets,
            )
        _text(node, "idnumber", question.question_id)
        _answers(node, question, assets)
        tags = ET.SubElement(node, "tags")
        values = [
            *(f"kc:{code}" for code in question.kc_codes),
            f"lms_qid:{question.question_id}",
            f"lms_difficulty:{question.difficulty}",
        ]
        if (question.solution_md or "").strip():
            values.append("lms_solution_approved")
        if question.type == "short" and question.answer_source in {
            "ai_generated",
            "teacher_review",
        }:
            values.append("lms_leak_judge")
        for value in dict.fromkeys(values):
            _text(ET.SubElement(tags, "tag"), "text", value)

    ET.indent(quiz)
    xml = ET.tostring(quiz, encoding="utf-8", xml_declaration=True)
    try:
        ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ExportError(
            f"Nội dung bài {lesson_id} chứa ký tự XML không hợp lệ."
        ) from exc
    return xml + b"\n"
