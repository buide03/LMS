"""Render the grounded report and its measured values in Vietnamese."""

from html import escape
from urllib.parse import urlencode, urlsplit

from lms.agent.analytics.domain import GateError, Mode, RunType
from lms.agent.analytics.privacy import STUDENT_REF
from lms.agent.analytics.report import ClassReport

_METRICS = {
    "student_count": "Số học sinh",
    "students_with_insufficient_data": "Số học sinh chưa đủ dữ liệu",
    "practice_attempts": "Lượt luyện tập đã nộp",
    "read_pct": "Tỷ lệ đọc",
    "completion_pct": "Tỷ lệ hoàn thành",
    "quiz_accuracy_pct": "Độ chính xác khi luyện tập",
    "accuracy_pct": "Độ chính xác",
    "accuracy_trend_7d": "Thay đổi độ chính xác so với tuần trước (điểm phần trăm)",
    "days_inactive": "Số ngày chưa có hoạt động",
    "escalations_24h": "Lượt chuyển cần hỗ trợ trong 24 giờ",
    "tutor_sessions_7d": "Phiên Trợ giảng AI trong 7 ngày",
    "tutor_turns_7d": "Lượt trao đổi trong 7 ngày",
    "tutor_active_days_7d": "Số ngày dùng Trợ giảng AI trong 7 ngày",
    "tutor_help_count_7d": "Lượt hỏi Trợ giảng AI trong 7 ngày",
    "answer_seeking_7d": "Lượt yêu cầu đáp án bị chặn trong 7 ngày",
    "answer_seeking_blocked_7d": "Lượt yêu cầu đáp án bị chặn trong 7 ngày",
    "answer_requests_7d": "Lượt yêu cầu đáp án khi đang làm bài trong 7 ngày",
    "max_hint_level_7d": "Bậc gợi ý cao nhất trong 7 ngày",
    "help_then_correct_rate": "Tỷ lệ làm đúng sau khi được gợi ý",
    "tutor_top_kcs": "Số kiến thức được hỏi nhiều",
    "tutor_not_yet_kcs": "Số kiến thức vẫn còn vướng",
    "open_misconceptions": "Số hiểu lầm đang mở",
    "tutor_needs_attention": "Phiên Trợ giảng AI đề nghị theo dõi",
    "tutor_non_wellbeing_flags": "Phiên cần lưu ý về học tập hoặc nội dung",
    "data_points": "Số điểm dữ liệu",
    "attempts": "Câu luyện tập đã chấm",
    "p_mastery": "Mức độ nắm vững",
    "not_yet": "Còn vướng theo tóm tắt phiên",
    "misconception_repeat_days": "Số ngày hiểu lầm lặp lại đã được ghi nhận",
}
_TITLES = {
    RunType.DAILY: "Tổng hợp học tập hằng ngày",
    RunType.WEEKLY: "Báo cáo học tập hằng tuần",
    RunType.STUDENT: "Tổng hợp học tập cá nhân",
}
_LEVELS = {
    "understood": "đã hiểu",
    "partial": "hiểu một phần",
    "not_yet": "còn vướng",
    "unknown": "chưa rõ",
}
_ATTENTION = {
    "persistent_struggle": "Vướng mắc kéo dài",
    "wellbeing": "Cần quan tâm đến sức khỏe tinh thần",
    "content_error": "Nội dung cần kiểm tra",
    "disengaged": "Giảm mức độ tham gia",
}
_SEVERITY = {"info": "Thông tin", "warning": "Cần lưu ý", "critical": "Cần hỗ trợ sớm"}


def _metric(key: str, value: float) -> str:
    prefix = ""
    if key.startswith(("kc.", "lesson.")):
        subject, key = key.rsplit(".", 1)
        _, code = subject.split(".", 1)
        prefix = f"{code} · "
    suffix = (
        "%"
        if key.endswith("_pct") or key in ("p_mastery", "help_then_correct_rate")
        else ""
    )
    if key == "p_mastery":
        value *= 100
    formatted = f"{value:.1f}".removesuffix(".0").replace(".", ",")
    return f"{prefix}{_METRICS.get(key, key)} – {formatted}{suffix}"


def render_email(
    report: ClassReport,
    source: dict,
    *,
    run_type: RunType,
    mode: Mode,
    date: str,
    course: int,
    student_id: int | None,
    names: dict[str, str],
    moodle_url: str,
) -> dict:
    url = urlsplit(moodle_url)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username
        or url.query
        or url.fragment
    ):
        raise GateError("invalid_moodle_url")
    path = "/course/view.php?" + urlencode({"id": course})
    if student_id is not None and mode == Mode.LIVE:
        path = "/user/view.php?" + urlencode({"id": student_id, "course": course})
    link = moodle_url.rstrip("/") + path
    title = _TITLES[run_type]
    if mode == Mode.SHADOW:
        title = "[Chạy thử] " + title
    subject = f"{title} · {date}"
    sections = [("Tóm tắt", [report.class_summary])]
    metrics = source["metrics"]
    if run_type == RunType.STUDENT:
        ref, student = next(iter(metrics["students"].items()))
        values = student["values"]
        sections.append(
            (
                names.get(ref, ref),
                [
                    _metric(key, values[key])
                    for key in (
                        "read_pct",
                        "completion_pct",
                        "practice_attempts",
                        "quiz_accuracy_pct",
                        "accuracy_trend_7d",
                        "tutor_sessions_7d",
                        "tutor_turns_7d",
                        "tutor_active_days_7d",
                        "max_hint_level_7d",
                        "answer_requests_7d",
                        "answer_seeking_blocked_7d",
                        "help_then_correct_rate",
                    )
                    if key in values
                ],
            )
        )
        sections.append(
            (
                "Kiến thức đã trao đổi với Trợ giảng AI",
                [
                    f"{t['kc_code']} – {_LEVELS[t['understanding']]}"
                    + (f" · {t['asked_about']}" if t["asked_about"] else "")
                    for t in student["topics"]
                ]
                or ["Chưa có chủ đề đã tổng hợp."],
            )
        )
        if student["tutor_needs_attention"]:
            sections.append(
                (
                    "Lưu ý từ Trợ giảng AI",
                    [
                        _ATTENTION[r]
                        for r in sorted(set(student["tutor_needs_attention"]))
                    ],
                )
            )
        sections.append(
            (
                "Mức độ nắm vững",
                [
                    _metric(key, value)
                    for key, value in values.items()
                    if key.endswith(".p_mastery")
                ]
                or ["Chưa đủ dữ liệu."],
            )
        )
        if not report.students_needing_attention:
            sections.append(
                (
                    "Gợi ý hỗ trợ",
                    [
                        "Cùng học sinh xem lại các kiến thức còn vướng và chọn bài luyện tập phù hợp trên Moodle."
                    ],
                )
            )
        misconceptions = [
            f"{item['kc_code']} – {item['description']}"
            for item in student["open_misconceptions"]
        ]
    else:
        sections.append(
            ("Chỉ số của lớp", [_metric(k, v) for k, v in metrics["class"].items()])
        )
        misconceptions = [
            f"{m.kc_code} – {m.description} ({m.student_count} học sinh)"
            for m in report.common_misconceptions
        ]
    for highlight in report.highlights:
        sections.append(
            (
                "Điểm đáng chú ý",
                [
                    highlight.text,
                    *(_metric(e.metric_key, e.value) for e in highlight.evidence),
                ],
            )
        )
    for item in report.students_needing_attention:

        def restore_refs(value: str) -> str:
            return STUDENT_REF.sub(
                lambda m: names.get(m[0].upper(), m[0].upper()), value
            )

        sections.append(
            (
                names.get(item.student_ref, item.student_ref),
                [
                    _SEVERITY[item.severity],
                    restore_refs(item.finding),
                    *(_metric(e.metric_key, e.value) for e in item.evidence),
                    "Gợi ý hỗ trợ – " + restore_refs(item.suggested_action),
                ],
            )
        )
    if misconceptions:
        sections.append(("Hiểu lầm đang mở", misconceptions))
    if report.data_caveats:
        sections.append(("Lưu ý về dữ liệu", report.data_caveats))
    text = (
        subject
        + "\n\n"
        + "\n\n".join("\n".join([heading, *lines]) for heading, lines in sections)
        + f"\n\nXem trên Moodle\n{link}\n"
    )
    html = (
        f'<html lang="vi"><body><h1>{escape(subject)}</h1>'
        + "".join(
            f"<h2>{escape(heading)}</h2><ul>"
            + "".join(f"<li>{escape(line)}</li>" for line in lines)
            + "</ul>"
            for heading, lines in sections
        )
        + f'<p><a href="{escape(link)}">Xem trên Moodle</a></p></body></html>'
    )
    if max(len(text), len(html)) > 300_000:
        raise GateError("email_too_long")
    return {"subject": subject, "text": text, "html": html}
