"""Streamlit screens for local teacher review."""

import sqlite3
from collections import Counter
from collections.abc import Callable
from functools import partial
from typing import cast, get_args

import streamlit as st
from pydantic import ValidationError

from lms.content.ocr import OCRArtifact
from lms.content.qa import QAError
from lms.content.review.editing import (
    SectionEdit,
    edit_kcs,
    edit_page,
    edit_question,
    edit_structure,
)
from lms.content.review.loader import (
    ItemType,
    Payload,
    ReviewInputError,
    ReviewSources,
    book_ids,
    filter_questions,
    page_id,
)
from lms.content.review.readiness import Decisions, effective_tree, evaluate_readiness
from lms.content.review.store import DecisionStatus, ReviewError, ReviewStore
from lms.content.schemas import (
    AnswerSource,
    BlockKind,
    BookTree,
    Difficulty,
    Grading,
    Kc,
    KcProposal,
    Lesson,
    QuestionItem,
    QuestionType,
)
from lms.core.config import get_settings

STATUSES = {"draft": "Bản nháp", "approved": "Đã duyệt", "rejected": "Đã từ chối"}
ANSWER_SOURCES = {
    "book_solution": "Lời giải trong sách",
    "book_answer_key": "Đáp số trong sách",
    "ai_generated": "Do AI tạo",
    "teacher_review": "Giáo viên bổ sung",
    "none": "Chưa có đáp án",
}
DIFFICULTIES = {"easy": "Dễ", "medium": "Vừa", "hard": "Khó"}
GRADING_LABELS = {"auto": "Tự động", "manual": "Chấm tay"}
QUESTION_LABELS: dict[QuestionType, str] = {
    "mcq": "Tự động · Trắc nghiệm",
    "numeric": "Tự động · Số",
    "short": "Tự động · Trả lời ngắn",
    "essay": "Chấm tay · Tự luận",
}
BLOCK_KINDS = {
    "heading": "Tiêu đề",
    "paragraph": "Đoạn văn",
    "formula": "Công thức",
    "figure": "Hình",
    "table": "Bảng",
    "definition_box": "Khung định nghĩa",
    "lesson_goals": "Mục tiêu",
    "activity": "Hoạt động",
    "example": "Ví dụ",
    "practice": "Luyện tập",
    "application": "Vận dụng",
    "question": "Câu hỏi",
    "exercise": "Bài tập",
    "note": "Chú ý",
    "fun_fact": "Em có biết?",
    "glossary": "Tra cứu",
    "answer_key": "Đáp số",
}


def _form_key(store: ReviewStore, kind: ItemType, ref: str, suffix: str = "") -> str:
    item = store.get(kind, ref)
    timestamp = item.updated_at if item else ""
    return f"{kind}:{ref}:{store.source_hash(kind, ref)}:{timestamp}:{suffix}"


def _decision(
    store: ReviewStore, kind: ItemType, ref: str
) -> tuple[DecisionStatus | None, str]:
    item = store.get(kind, ref)
    if item and item.status == "stale":
        st.warning("Nội dung nguồn đã thay đổi – cần duyệt lại")
    elif item:
        st.caption(
            f"{STATUSES[item.status]} · {item.reviewer or 'Chưa có tên người duyệt'}"
        )
        if item.answer_checked:
            st.caption("Đã kiểm đáp án")
    note = st.text_input(
        "Ghi chú", value=item.note if item and item.status != "stale" else ""
    )
    save, approve, reject = st.columns(3)
    if save.form_submit_button("Lưu nháp"):
        return "draft", note
    if approve.form_submit_button("Duyệt", type="primary"):
        return "approved", note
    if reject.form_submit_button("Từ chối"):
        return "rejected", note
    return None, note


def _save(
    store: ReviewStore,
    kind: ItemType,
    ref: str,
    decision: tuple[DecisionStatus | None, str],
    candidate: Callable[[], Payload | None],
    *,
    checked: bool = False,
) -> None:
    status, note = decision
    if status is None:
        return
    try:
        store.save(
            kind,
            ref,
            status,
            reviewer=st.session_state.reviewer,
            note=note,
            payload=candidate(),
            answer_checked=checked,
        )
    except ReviewError as exc:
        st.error(str(exc))
        return
    except (ValidationError, ValueError):
        st.error("Nội dung sửa chưa hợp lệ. Hãy kiểm tra lại các trường đã nhập.")
        return
    st.session_state.saved_message = f"Đã lưu · {STATUSES[status]}"
    st.rerun()


def _overview(
    sources: ReviewSources, decisions: Decisions, tree: BookTree | None
) -> None:
    st.header("Tổng quan")
    if tree is None:
        st.info("Chưa có cấu trúc bài. Hãy chạy bước tạo cấu trúc sách.")
        return
    readiness = evaluate_readiness(sources, decisions)
    for chapter in tree.chapters:
        ready = sum(readiness[lesson.lesson_id].ready for lesson in chapter.lessons)
        total = len(chapter.lessons)
        st.subheader(chapter.title)
        st.progress(
            ready / total if total else 0, text=f"{ready}/{total} bài sẵn sàng export"
        )
        for lesson in chapter.lessons:
            result = readiness[lesson.lesson_id]
            status = "Sẵn sàng export" if result.ready else "Chưa sẵn sàng"
            with st.expander(f"{lesson.title} · {status}"):
                st.caption(
                    f"Trang đã duyệt {result.approved_pages}/{result.total_pages} · "
                    f"Câu hỏi đã duyệt {result.approved_questions}/{result.total_questions}"
                )
                if result.reasons:
                    st.markdown("\n".join(f"- {reason}" for reason in result.reasons))


def _pages(store: ReviewStore) -> None:
    st.header("Trang")
    sources = store.sources
    numbers = sources.ordered_pages()
    if not numbers:
        st.info("Chưa có trang OCR để duyệt.")
        return
    number = st.selectbox(
        "Trang PDF",
        numbers,
        format_func=lambda page: (
            f"Trang {page} · Ưu tiên QA {sources.qa_scores.get(page, 0)}"
        ),
        key=f"page-select:{sources.book_id}",
    )
    ref = page_id(sources.book_id, number)
    page = cast(OCRArtifact, store.effective("page", ref))
    original, ocr = st.columns(2)
    with original:
        st.subheader("Ảnh gốc")
        image = sources.page_image(number)
        if image.is_file():
            st.image(str(image), caption=f"Trang PDF {number}", width="stretch")
        else:
            st.warning("Chưa có ảnh gốc của trang này.")
    with ocr:
        st.subheader("Bản OCR")
        for finding in sources.findings.get(number, []):
            message = f"{finding.block_id or f'Trang {number}'} · {finding.message}"
            {"error": st.error, "warn": st.warning, "info": st.info}[finding.severity](
                message
            )
        with st.form(_form_key(store, "page", ref)):
            edits = []
            for block in page.blocks:
                st.caption(f"{block.id} · {BLOCK_KINDS[block.kind]}")
                st.markdown(block.text_md or block.alt_text or "")
                with st.expander(f"Sửa khối {block.id}"):
                    edits.append(
                        (
                            st.text_area(
                                "Nội dung Markdown và LaTeX",
                                block.text_md,
                                key=f"{ref}:{block.id}:text",
                            ),
                            st.selectbox(
                                "Loại khối",
                                get_args(BlockKind),
                                index=get_args(BlockKind).index(block.kind),
                                format_func=BLOCK_KINDS.__getitem__,
                                key=f"{ref}:{block.id}:kind",
                            ),
                        )
                    )
            decision = _decision(store, "page", ref)
        _save(store, "page", ref, decision, lambda: edit_page(page, edits))


def _select_lesson(tree: BookTree | None, screen: str) -> Lesson | None:
    if tree is None or not any(chapter.lessons for chapter in tree.chapters):
        st.info("Chưa có bài để duyệt.")
        return None
    options = {
        lesson.lesson_id: (chapter.title, lesson)
        for chapter in tree.chapters
        for lesson in chapter.lessons
    }
    ref = st.selectbox(
        "Bài học",
        list(options),
        format_func=lambda ref: f"{options[ref][0]} / {options[ref][1].title}",
        key=f"lesson:{screen}:{tree.book_id}",
    )
    return options[ref][1]


def _structure(store: ReviewStore, tree: BookTree | None) -> None:
    st.header("Cấu trúc")
    lesson = _select_lesson(tree, "structure")
    if lesson is None:
        return
    ref = lesson.lesson_id
    sections = lesson.sections
    actions = ["Sửa tiêu đề và ranh giới"]
    if len(sections) >= 2:
        actions.append("Gộp hai mục liền nhau")
    if any(len(section.block_ids) > 1 for section in sections):
        actions.append("Tách một mục")
    action = st.selectbox(
        "Thao tác", actions, key=_form_key(store, "lesson_tree", ref, "action")
    )
    target = None
    if action == "Gộp hai mục liền nhau":
        target = st.selectbox(
            "Mục cần gộp với mục kế tiếp",
            range(len(sections) - 1),
            format_func=lambda index: sections[index].title,
            key=f"merge:{ref}",
        )
    elif action == "Tách một mục":
        target = st.selectbox(
            "Mục cần tách",
            [
                index
                for index, section in enumerate(sections)
                if len(section.block_ids) > 1
            ],
            format_func=lambda index: sections[index].title,
            key=f"split:{ref}",
        )

    with st.form(_form_key(store, "lesson_tree", ref, f"{action}:{target}")):
        title = st.text_input("Tiêu đề bài", lesson.title)
        left, right = st.columns(2)
        start = left.number_input(
            "Trang đầu (PDF)", min_value=1, max_value=9999, value=lesson.page_start
        )
        end = right.number_input(
            "Trang cuối (PDF)", min_value=1, max_value=9999, value=lesson.page_end
        )
        labels = [
            st.text_input(
                f"Tiêu đề mục {index}", section.title, key=f"{ref}:{section.anchor}"
            )
            for index, section in enumerate(sections, 1)
        ]
        change = None
        if action == "Gộp hai mục liền nhau":
            change = SectionEdit("merge", target)
        elif action == "Tách một mục":
            split_before = st.selectbox(
                "Tách trước khối", sections[target].block_ids[1:]
            )
            change = SectionEdit(
                "split", target, split_before, st.text_input("Tiêu đề mục mới")
            )
        decision = _decision(store, "lesson_tree", ref)
    _save(
        store,
        "lesson_tree",
        ref,
        decision,
        lambda: edit_structure(
            store.sources,
            tree,
            lesson,
            title=title,
            section_titles=labels,
            page_start=start,
            page_end=end,
            section_edit=change,
        ),
    )


def _list_input(label: str, values: list[str]) -> list[str]:
    raw = st.text_area(label, "\n".join(values), help="Nhập mỗi mục trên một dòng.")
    return [line.strip() for line in raw.splitlines() if line.strip()]


def _kc(store: ReviewStore, tree: BookTree | None) -> None:
    st.header("Thành phần kiến thức (KC)")
    lesson = _select_lesson(tree, "kc")
    if lesson is None:
        return
    if lesson.lesson_type in {"practice", "chapter_review"}:
        st.info("Bài này dùng KC của các bài khác trong chương.")
        return
    ref = lesson.lesson_id
    saved = cast(KcProposal | None, store.effective("kc_set", ref))
    proposal = saved or KcProposal(lesson_id=ref, kcs=[], goal_coverage=[])
    items = {item.code: item for item in proposal.kcs}
    if items:
        st.dataframe(
            [
                {"Mã KC": kc.code, "Tên": kc.name, "Mục": ", ".join(kc.section_anchors)}
                for kc in items.values()
            ],
            hide_index=True,
        )
    selected = st.selectbox(
        "Nội dung cần sửa",
        [None, "", *items],
        format_func=lambda code: (
            "Duyệt cả bộ KC" if code is None else (code or "Thêm KC")
        ),
        key=f"kc-select:{ref}",
    )
    with st.form(_form_key(store, "kc_set", ref, str(selected))):
        if selected is not None:
            item = items.get(selected)
            code = selected or st.text_input("Mã KC mới").strip()
            name = st.text_input("Tên", item.name if item else "")
            description = st.text_area("Mô tả", item.description if item else "")
            anchors = item.section_anchors if item else []
            anchor_labels = {
                section.anchor: section.title for section in lesson.sections
            }
            selected_anchors = st.multiselect(
                "Mục liên quan",
                list(dict.fromkeys([*anchor_labels, *anchors])),
                default=anchors,
                format_func=lambda anchor: anchor_labels.get(anchor, anchor),
            )
            prerequisites = _list_input(
                "Mã KC tiên quyết", item.prerequisites if item else []
            )
            mistakes = _list_input(
                "Lỗi thường gặp", item.common_mistakes if item else []
            )
            remove = selected != "" and st.checkbox("Xoá KC này")
        decision = _decision(store, "kc_set", ref)

    def candidate() -> KcProposal | None:
        if selected is None:
            return saved
        if remove:
            return edit_kcs(proposal, selected, None)
        return edit_kcs(
            proposal,
            selected or None,
            Kc(
                code=code,
                name=name,
                description=description,
                section_anchors=selected_anchors,
                prerequisites=prerequisites,
                common_mistakes=mistakes,
                example_block_ids=item.example_block_ids if item else [],
            ),
        )

    _save(store, "kc_set", ref, decision, candidate)


def _questions(store: ReviewStore, decisions: Decisions, tree: BookTree | None) -> None:
    st.header("Câu hỏi")
    lesson = _select_lesson(tree, "questions")
    if lesson is None:
        return
    lesson_id = lesson.lesson_id
    original = {item.question_id: item for item in store.sources.questions[lesson_id]}
    effective = {
        item.question_id: cast(
            QuestionItem,
            store.effective("question", item.question_id, snapshot=decisions),
        )
        for items in store.sources.questions.values()
        for item in items
    }
    counts = Counter(item.grading for item in effective.values())
    st.caption(f"Toàn sách · Tự động {counts['auto']} · Chấm tay {counts['manual']}")
    left, right, grading_column, checks_column = st.columns(4)
    verification = left.selectbox(
        "Yêu cầu kiểm tra",
        [None, True, False],
        format_func={
            None: "Tất cả",
            True: "Cần kiểm đáp án",
            False: "Không yêu cầu",
        }.get,
    )
    source = right.selectbox(
        "Nguồn đáp án",
        [None, *get_args(AnswerSource)],
        format_func=lambda value: ANSWER_SOURCES.get(value, "Tất cả"),
    )
    grading = grading_column.selectbox(
        "Cách chấm",
        [None, *get_args(Grading)],
        format_func=lambda value: GRADING_LABELS.get(value, "Tất cả"),
    )
    checks = store.sources.question_checks
    disagreements = checks_column.checkbox("Chỉ hiện đáp án không khớp")
    questions = filter_questions(
        (effective[ref] for ref in original),
        source,
        verification,
        grading=grading,
        checks=checks,
        disagreements_only=disagreements,
    )
    if not questions:
        st.info("Không có câu hỏi phù hợp.")
        return
    st.dataframe(
        [
            {
                "Câu hỏi": ref,
                "Cách chấm": GRADING_LABELS[questions[ref].grading],
                "Kiểm chéo": {True: "Khớp", False: "Không khớp", None: "Chưa kết luận"}[
                    checks[ref].agree
                ]
                if ref in checks
                else "Chưa chạy",
            }
            for ref in questions
        ],
        hide_index=True,
    )
    ref = st.selectbox("Câu hỏi", list(questions), key=f"question-select:{lesson_id}")
    item = questions[ref]
    st.caption(ANSWER_SOURCES[item.answer_source])
    if (check := checks.get(ref)) is not None and check.second_answer is not None:
        st.text(f"Đáp án lần hai · {check.second_answer}")
    st.markdown(item.stem_md)
    for choice in item.choices:
        st.markdown(f"**{choice.key}.** {choice.text_md}")
    key = _form_key(store, "question", ref)
    question_type = st.selectbox(
        "Cách chấm và loại câu",
        list(QUESTION_LABELS),
        index=list(QUESTION_LABELS).index(item.type),
        format_func=QUESTION_LABELS.__getitem__,
        key=f"{key}:type",
    )
    with st.form(key):
        stem = st.text_area("Đề bài", item.stem_md)
        choices_text = None
        value = item.answer.value or ""
        if question_type == "mcq" and item.choices:
            options = [choice.key for choice in item.choices]
            selected = options.index(value) if value in options else None
            answer = st.selectbox("Đáp án", options, index=selected)
        else:
            if question_type == "mcq":
                choices_text = st.text_area(
                    "Lựa chọn, mỗi dòng một mục theo thứ tự A, B, C…"
                )
            answer = st.text_input(
                "Mã đáp án" if question_type == "mcq" else "Đáp án", value
            )
        tolerance = None
        if question_type == "numeric":
            tolerance = st.number_input(
                "Sai số cho phép",
                min_value=0.0,
                value=item.answer.tolerance,
                format="%.8g",
            )
        solution = st.text_area("Lời giải", item.solution_md or "")
        codes = _list_input("Mã KC", item.kc_codes)
        difficulty = st.selectbox(
            "Độ khó",
            get_args(Difficulty),
            index=get_args(Difficulty).index(item.difficulty),
            format_func=DIFFICULTIES.__getitem__,
        )
        checked = st.checkbox("Đã kiểm đáp án")
        confirm_solution = item.answer_source == "ai_generated" and st.checkbox(
            "Giáo viên xác nhận lời giải có thể công bố"
        )
        decision = _decision(store, "question", ref)
    _save(
        store,
        "question",
        ref,
        decision,
        lambda: edit_question(
            item,
            stem=stem,
            value=answer,
            tolerance=tolerance,
            solution=solution,
            codes=codes,
            difficulty=difficulty,
            question_type=question_type,
            choices_text=choices_text,
            confirm_solution=confirm_solution,
        ),
        checked=checked,
    )


def main() -> None:
    st.set_page_config(page_title="Duyệt nội dung LMS", layout="wide")
    data_dir = get_settings().lms_data_dir
    st.sidebar.title("Duyệt nội dung LMS")
    st.sidebar.text_input("Tên người duyệt", key="reviewer")
    books = book_ids(data_dir)
    if not books:
        st.info("Chưa thấy sách có dữ liệu OCR hoặc cấu trúc để duyệt.")
        return
    book = st.sidebar.selectbox("Sách", books)
    try:
        sources = ReviewSources(data_dir / "work" / book)
        store = ReviewStore(data_dir / "review" / "review.sqlite", sources)
        decisions = store.items()
        tree = effective_tree(sources.tree, decisions) if sources.tree else None
        screen = st.navigation(
            [
                st.Page(
                    partial(_overview, sources, decisions, tree),
                    title="Tổng quan",
                    default=True,
                ),
                st.Page(partial(_pages, store), title="Trang", url_path="trang"),
                st.Page(
                    partial(_structure, store, tree),
                    title="Cấu trúc",
                    url_path="cau-truc",
                ),
                st.Page(partial(_kc, store, tree), title="KC", url_path="kc"),
                st.Page(
                    partial(_questions, store, decisions, tree),
                    title="Câu hỏi",
                    url_path="cau-hoi",
                ),
            ]
        )
        if message := st.session_state.pop("saved_message", None):
            st.success(message)
        screen.run()
    except (ReviewInputError, QAError) as exc:
        st.error(str(exc))
    except (OSError, sqlite3.Error, ValidationError):
        st.error("Không thể đọc hoặc lưu dữ liệu duyệt. Hãy kiểm tra thư mục dữ liệu.")


if __name__ == "__main__":
    main()
