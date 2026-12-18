"""Synthetic Moodle and Tutor snapshots shared by evals and regression tests."""

from datetime import datetime, timedelta

from lms.agent.analytics.domain import VIETNAM

KC = "G7.C2.L5.K1"
OTHER_KC = "G7.C2.L5.K2"
LESSON = "G7.C2.L5"
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=VIETNAM)
NAMES = ["Nguyễn An Bình", "Trần Thu Hà"]


def snapshot(case: str = "needs_help", *, end: datetime = NOW) -> dict:
    def before(**parts) -> datetime:
        return end - timedelta(**parts)

    def at(**parts) -> int:
        return int(before(**parts).timestamp())

    quiet = case == "inactive"
    progress = case == "progress"
    offset = 4 if quiet else 0
    traces = [
        {
            "userid": 41,
            "session_id": f"session-{index // 2}",
            "started_at": before(days=offset, hours=3, minutes=index),
            "ended_at": before(days=offset, hours=3, minutes=index, seconds=-15),
            "cmid": 10,
            "kc_codes": [KC],
            "hint_level": index + 1,
            "intent": "answer_request" if case == "needs_help" else "hint_request",
            "attempt_state": "inprogress",
            "answer_seeking_blocked": case == "needs_help" and index == 0,
            "escalated": case == "escalation" and index == 0,
            "status": "ok",
        }
        for index in range(3)
    ]
    attempts = (
        [
            {
                "id": 100 + index,
                "userid": 41,
                "cmid": 11,
                "finished": True,
                "at": at(hours=2, minutes=index),
                "questions": [
                    {"questionid": 99, "fraction": float(progress), "kc_codes": [KC]}
                ],
            }
            for index in range(3)
        ]
        if not quiet
        else []
    )
    attempts.append(
        {
            "id": 900,
            "userid": 41,
            "cmid": 11,
            "finished": True,
            "at": at(days=8),
            "questions": [{"questionid": 99, "fraction": 1.0, "kc_codes": [KC]}],
        }
    )
    students = [
        {
            "userid": 41,
            "fullname": NAMES[0],
            "last_access": at(days=offset, hours=1),
            "enrolled_at": at(days=30),
        },
        {
            "userid": 42,
            "fullname": NAMES[1],
            "last_access": 0,
            "enrolled_at": at(days=1),
        },
    ]
    daily = [
        {
            "userid": 41,
            "day": traces[0]["started_at"].astimezone(VIETNAM).date().isoformat(),
            "turns": len(traces),
            "answer_seeking_blocked": sum(
                row["answer_seeking_blocked"] for row in traces
            ),
            "answer_requests": len(traces) if case == "needs_help" else 0,
        }
    ]
    tutor = {
        "daily": daily,
        "traces": traces,
        "sessions": [
            {
                "userid": 41,
                "session_id": "session-0",
                "ended_at": before(days=offset, hours=2, minutes=30),
                "topics": [
                    {
                        "kc_code": KC,
                        "understanding": "not_yet",
                        "asked_about": "Cách chuyển vế",
                    }
                ],
                "needs_teacher_attention": {
                    "flag": case == "needs_help",
                    "reason_code": "persistent_struggle",
                },
            },
            {
                "userid": 41,
                "session_id": "session-1",
                "ended_at": before(days=offset, hours=2, minutes=15),
                "topics": [
                    {
                        "kc_code": KC,
                        "understanding": "understood" if progress else "not_yet",
                        "asked_about": "Cách chuyển vế",
                    },
                    {
                        "kc_code": OTHER_KC,
                        "understanding": "partial",
                        "asked_about": "Nguyễn An Bình learner@example.invalid",
                    },
                ],
                "needs_teacher_attention": {"flag": False, "reason_code": "none"},
            },
        ],
        "misconceptions": [
            {
                "userid": 41,
                "kc_code": KC,
                "content": "Nhầm dấu khi chuyển vế",
                "created_at": before(days=8),
                "last_seen_at": before(hours=4),
            },
            {
                "userid": 41,
                "kc_code": KC,
                "content": "Nguyễn An Bình learner@example.invalid",
                "created_at": before(days=8),
                "last_seen_at": before(hours=4),
            },
        ]
        if case == "needs_help"
        else [],
        "mastery": [
            {"userid": 41, "kc_code": KC, "p_mastery": 0.8 if progress else 0.4}
        ],
    }
    if case == "transfer":
        students.pop(0)
        attempts = []
    return {
        "end": end,
        "checked_at": end,
        "moodle": {
            "courseid": 7,
            "since": at(days=14),
            "observed_at": at(),
            "latest_log_at": at(minutes=10),
            "enrolled_count": len(students),
            "enrolments": students,
            "modules": [
                {
                    "cmid": 10,
                    "kind": "book",
                    "lesson_id": LESSON,
                    "chapter_ids": [1001, 1002, 1003, 1004],
                    "completion_enabled": True,
                },
                {
                    "cmid": 11,
                    "kind": "quiz",
                    "lesson_id": LESSON,
                    "chapter_ids": [],
                    "completion_enabled": True,
                },
            ],
            "quiz_attempts": attempts,
            "book_views": [
                {"userid": 41, "cmid": 10, "at": at(hours=4), "chapter_id": 1001}
            ]
            if progress
            else [],
            "completions": [{"userid": 41, "cmid": 11, "at": at(hours=1), "state": 1}]
            if progress
            else [],
        },
        "tutor": tutor,
    }
