"""Deterministic course, lesson, and Tutor measurements."""

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from math import isfinite
from statistics import mean

from lms.agent.analytics.domain import VIETNAM, GateError, midnight
from lms.agent.analytics.privacy import KC_CODE, safe_text

ATTENTION_REASONS = {
    "persistent_struggle",
    "wellbeing",
    "content_error",
    "disengaged",
    "none",
}
UNDERSTANDING = {"understood", "partial", "not_yet", "unknown"}


def stamp(value: str | datetime) -> float:
    return (
        datetime.fromisoformat(value) if isinstance(value, str) else value
    ).timestamp()


def index_students(rows: list[dict]) -> dict[int, list[dict]]:
    groups = defaultdict(list)
    for row in rows:
        groups[row["userid"]].append(row)
    return groups


def percent(numerator: float, denominator: int) -> float | None:
    return 100 * numerator / denominator if denominator else None


def accuracy(scores: list[float]) -> float | None:
    return percent(sum(scores), len(scores))


def _grades(attempts):
    for attempt in sorted(attempts, key=lambda row: (row["at"], row["id"])):
        if attempt["finished"]:
            for slot, question in enumerate(attempt["questions"]):
                raw = question["fraction"]
                if not isfinite(raw) or raw > 1 or raw < -1:
                    raise GateError("invalid_quiz_grade")
                yield attempt, slot, question, max(0.0, raw)


def _help_then_correct(traces: list[dict], attempts: list[dict]) -> float | None:
    # Moodle does not carry a Tutor turn ID. Match the first graded question on the
    # same KC after a delivered hint, counting that question once across hints.
    grades = defaultdict(list)
    for attempt, slot, question, score in _grades(attempts):
        for kc in set(question["kc_codes"]):
            grades[kc].append((attempt["at"], attempt["id"], slot, score))
    times = {kc: [grade[0] for grade in values] for kc, values in grades.items()}
    matched = {}
    for trace in traces:
        if trace["status"] != "ok" or not (trace["hint_level"] or 0):
            continue
        for kc in set(trace["kc_codes"]) & grades.keys():
            index = bisect_right(times[kc], stamp(trace["ended_at"]))
            if index < len(grades[kc]):
                _, attempt_id, slot, score = grades[kc][index]
                matched[attempt_id, slot] = float(score == 1)
    return accuracy(list(matched.values()))


def _tutor(
    rows: dict, *, names: list[str], end: float, week: float, period: float
) -> tuple[dict, dict]:
    def known(code):
        return (
            isinstance(code, str) and KC_CODE.fullmatch(code) and safe_text(code, names)
        )

    traces = [r for r in rows["traces"] if stamp(r["started_at"]) >= week]
    kcs = Counter(kc for row in traces for kc in set(row["kc_codes"]) if known(kc))
    trace_days, blocked_days, answer_request_days = Counter(), Counter(), Counter()
    for row in traces:
        day = (
            datetime.fromtimestamp(stamp(row["started_at"]), VIETNAM).date().isoformat()
        )
        trace_days[day] += 1
        blocked_days[day] += row["answer_seeking_blocked"]
        answer_request_days[day] += (
            row.get("intent") == "answer_request"
            and row.get("attempt_state") == "inprogress"
        )
    last_day = datetime.fromtimestamp(end, VIETNAM).date().isoformat()
    first_day = datetime.fromtimestamp(week, VIETNAM).date().isoformat()
    full_days = [r for r in rows["daily"] if first_day <= r["day"] < last_day]
    # Date buckets for the final partial day may have grown since the run cutoff.
    if {row["day"]: row["turns"] for row in full_days} != {
        day: turns for day, turns in trace_days.items() if day < last_day
    } or any(
        row["answer_seeking_blocked"] != blocked_days[row["day"]]
        or row.get("answer_requests", 0) != answer_request_days[row["day"]]
        for row in full_days
    ):
        raise GateError("tutor_daily_mismatch")
    turn_total = sum(row["turns"] for row in full_days) + trace_days[last_day]
    blocked = (
        sum(row["answer_seeking_blocked"] for row in full_days) + blocked_days[last_day]
    )
    answer_requests = (
        sum(row.get("answer_requests", 0) for row in full_days)
        + answer_request_days[last_day]
    )

    kcs_sessions = defaultdict(set)
    for row in traces:
        if row["session_id"]:
            for kc in set(row["kc_codes"]) & kcs.keys():
                kcs_sessions[kc].add(row["session_id"])
    not_yet = set()
    topics = {}
    flags = []
    for row in sorted(
        rows["sessions"], key=lambda r: (stamp(r["ended_at"]), r["session_id"])
    ):
        ended = stamp(row["ended_at"])
        for topic in row["topics"]:
            kc, level = topic.get("kc_code"), topic.get("understanding")
            if not known(kc) or level not in UNDERSTANDING:
                continue
            if ended >= period:
                asked = topic.get("asked_about")
                topics[kc] = {
                    "kc_code": kc,
                    "understanding": level,
                    "asked_about": asked
                    if isinstance(asked, str) and safe_text(asked, names, limit=120)
                    else None,
                }
            if ended >= week:
                match level:
                    case "not_yet":
                        not_yet.add(kc)
                    case "understood":
                        not_yet.discard(kc)
                kcs_sessions[kc].add(row["session_id"])
        attention = row["needs_teacher_attention"] or {}
        reason = attention.get("reason_code")
        if (
            ended >= week
            and attention.get("flag") is True
            and reason in ATTENTION_REASONS - {"none"}
        ):
            flags.append(reason)
    misconceptions = []
    for row in rows["misconceptions"]:
        kc, description = row["kc_code"], row["content"]
        if known(kc) and safe_text(description, names):
            created, seen = stamp(row["created_at"]), stamp(row["last_seen_at"])
            misconceptions.append(
                {
                    "kc_code": kc,
                    "description": description,
                    "open_days": int((end - created) // 86400),
                    "seen_again": created < seen < end,
                }
            )

    return (
        {
            "tutor_sessions_7d": len(
                {r["session_id"] for r in traces if r["session_id"]}
            ),
            "tutor_turns_7d": turn_total,
            "tutor_active_days_7d": sum(turns > 0 for turns in trace_days.values()),
            "answer_seeking_blocked_7d": blocked,
            "answer_requests_7d": answer_requests,
            "max_hint_level_7d": max((r["hint_level"] or 0 for r in traces), default=0),
            "help_then_correct_rate": _help_then_correct(
                traces, [a for a in rows["quiz_attempts"] if a["at"] >= week]
            ),
            "escalations_24h": sum(
                r["escalated"] for r in traces if stamp(r["started_at"]) >= end - 86400
            ),
        },
        {
            "tutor_top_kcs": sorted(kcs, key=lambda kc: (-kcs[kc], kc))[:3],
            "tutor_not_yet_kcs": sorted(not_yet),
            "open_misconceptions": misconceptions,
            "tutor_needs_attention": flags,
            "topics": list(topics.values()),
            "kc_help": dict(kcs),
            "kc_sessions": {kc: len(sessions) for kc, sessions in kcs_sessions.items()},
        },
    )


def _book_counts(books: dict, views: list[dict], cutoff: float) -> tuple[int, int]:
    by_book = defaultdict(set)
    for row in views:
        if row["at"] <= cutoff and row["cmid"] in books:
            by_book[row["cmid"]].add(row["chapter_id"])
    seen = 0
    total = 0
    for cmid, book in books.items():
        chapters = set(book["chapter_ids"])
        seen += max(len(chapters & by_book[cmid]), bool(by_book[cmid]))
        total += max(1, len(chapters))
    return seen, total


def _student(rows, modules, enrol, *, day, end, week, previous, period, names) -> dict:
    values, detail = _tutor(rows, names=names, end=end, week=week, period=period)
    grades = list(_grades(rows["quiz_attempts"]))
    scores = [score for attempt, _, _, score in grades if attempt["at"] >= period]
    recent = [score for attempt, _, _, score in grades if attempt["at"] >= week]
    prior = [
        score for attempt, _, _, score in grades if previous <= attempt["at"] < week
    ]
    kc_scores = defaultdict(list)
    lesson_scores = defaultdict(list)
    for attempt, _, question, score in grades:
        if attempt["at"] >= week:
            for kc in set(question["kc_codes"]):
                if KC_CODE.fullmatch(kc) and safe_text(kc, names):
                    kc_scores[kc].append(score)
        lesson = modules[attempt["cmid"]]["lesson_id"]
        if lesson and attempt["at"] >= period:
            lesson_scores[lesson].append((attempt["at"], score))
    books = {cmid: m for cmid, m in modules.items() if m["kind"] == "book"}
    reads = [event for event in rows["book_views"] if event["at"] >= period]
    completed = {e["cmid"] for e in rows["completions"] if e["state"] in (1, 2, 3)}
    tracked = {id_ for id_, module in modules.items() if module["completion_enabled"]}
    last_access = enrol["last_access"] if enrol["last_access"] < end else 0
    activity = [last_access, enrol["enrolled_at"] or previous]
    activity.extend(stamp(row["started_at"]) for row in rows["traces"])
    for source in ("quiz_attempts", "book_views", "completions"):
        activity.extend(row["at"] for row in rows[source])
    last_day = datetime.fromtimestamp(max(activity), VIETNAM).date()
    values.update(
        {
            "read_pct": percent(*_book_counts(books, reads, end)),
            "completion_pct": percent(len(tracked & completed), len(tracked)),
            "practice_attempts": sum(
                a["finished"] and a["at"] >= period for a in rows["quiz_attempts"]
            ),
            "quiz_accuracy_pct": accuracy(scores),
            "days_inactive": max(0, (day - last_day).days),
            "accuracy_trend_7d": 100 * (mean(recent) - mean(prior))
            if recent and prior
            else None,
            # Keep a two-week evidence window so seven inactive days can still
            # produce an alert when the student previously had enough activity.
            "data_points": sum(
                stamp(row["started_at"]) >= previous for row in rows["traces"]
            )
            + sum(a["finished"] and a["at"] >= previous for a in rows["quiz_attempts"])
            + len(
                {
                    (v["cmid"], v["chapter_id"])
                    for v in rows["book_views"]
                    if v["at"] >= previous
                }
            )
            + sum(e["at"] >= previous for e in rows["completions"]),
        }
    )
    for field in (
        "tutor_top_kcs",
        "tutor_not_yet_kcs",
        "open_misconceptions",
        "tutor_needs_attention",
    ):
        values[field] = len(detail[field])
    values["tutor_non_wellbeing_flags"] = sum(
        reason != "wellbeing" for reason in detail["tutor_needs_attention"]
    )
    mastery = {
        r["kc_code"]: r["p_mastery"]
        for r in rows["mastery"]
        if KC_CODE.fullmatch(r["kc_code"]) and safe_text(r["kc_code"], names)
    }
    for item in detail["open_misconceptions"]:
        prefix = f"kc.{item['kc_code']}.misconception"
        if item["seen_again"]:
            values[f"{prefix}_repeat_days"] = max(
                values.get(f"{prefix}_repeat_days", 0), item["open_days"]
            )
    codes = (
        set(kc_scores)
        | set(mastery)
        | set(detail["kc_help"])
        | set(detail["kc_sessions"])
        | {item["kc_code"] for item in detail["open_misconceptions"]}
    )
    for kc in sorted(codes):
        rates = kc_scores[kc]
        probability = mastery.get(kc)
        if probability is not None and not 0 <= probability <= 1:
            raise GateError("invalid_mastery")
        values.update(
            {
                f"kc.{kc}.p_mastery": probability,
                f"kc.{kc}.attempts": len(rates),
                f"kc.{kc}.accuracy_pct": accuracy(rates),
                f"kc.{kc}.tutor_help_count_7d": detail["kc_help"].get(kc, 0),
                f"kc.{kc}.tutor_sessions_7d": detail["kc_sessions"].get(kc, 0),
                f"kc.{kc}.not_yet": int(kc in detail["tutor_not_yet_kcs"]),
            }
        )
    lessons = {}
    for lesson, attempts in lesson_scores.items():
        lesson_books = {
            id_: book for id_, book in books.items() if book["lesson_id"] == lesson
        }
        latest = max(at for at, _ in attempts)
        lessons[lesson] = {
            "read_pct": percent(*_book_counts(lesson_books, reads, latest)),
            "quiz_accuracy_pct": accuracy(
                [score for at, score in attempts if at == latest]
            ),
        }
        if KC_CODE.fullmatch(lesson) and safe_text(lesson, names):
            values.update(
                {
                    f"lesson.{lesson}.{key}": value
                    for key, value in lessons[lesson].items()
                }
            )
    if any(
        not isfinite(value)
        or (
            (key.endswith("_pct") or key == "help_then_correct_rate")
            and not 0 <= value <= 100
        )
        for key, value in values.items()
        if value is not None
    ):
        raise GateError("invalid_metric")
    return {"values": values, "detail": detail, "kcs": sorted(codes)}


def compute_metrics(
    snap: dict, *, day, days: int, names: list[str], student_id: int | None
) -> dict:
    """Return reproducible values and separately typed qualitative evidence."""
    end = stamp(snap["end"])
    week = midnight(day - timedelta(days=6)).timestamp()
    previous = midnight(day - timedelta(days=13)).timestamp()
    period = midnight(day - timedelta(days=days - 1)).timestamp()
    moodle = snap["moodle"]
    modules = {row["cmid"]: row for row in moodle["modules"]}
    sources = {key: index_students(rows) for key, rows in snap["tutor"].items()}
    sources.update(
        {
            key: index_students([row for row in moodle[key] if row["at"] < end])
            for key in ("quiz_attempts", "book_views", "completions")
        }
    )
    students = {
        str(enrol["userid"]): _student(
            {key: group.get(enrol["userid"], []) for key, group in sources.items()},
            modules,
            enrol,
            day=day,
            end=end,
            week=week,
            previous=previous,
            period=period,
            names=names,
        )
        for enrol in moodle["enrolments"]
        if (student_id is None or student_id == enrol["userid"])
        and enrol["enrolled_at"] < end
    }
    if student_id is not None and str(student_id) not in students:
        raise GateError("student_not_enrolled")
    totals = {
        key: sum(student["values"][key] for student in students.values())
        for key in ("practice_attempts", "tutor_turns_7d", "escalations_24h")
    }
    totals["student_count"] = len(students)
    return {"students": students, "class": totals}
