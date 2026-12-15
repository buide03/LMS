"""Select and bound the student history passed as untrusted Tutor context."""

import json
import re
from datetime import UTC, datetime
from xml.sax.saxutils import escape

from sqlalchemy import select

from lms.agent.memory.mastery import read_mastery
from lms.agent.memory.models import StudentMemory, TutorSession
from lms.agent.memory.validator import redact_memory_pii, unexpired
from lms.core.db import get_session

# A UTF-8 byte ceiling is a conservative bound for the configured subword tokenizers.
PROFILE_BUDGET = 800
_PREFERRED_ADDRESS = re.compile(
    r"""\b(?:xưng hô|gọi(?: học sinh| em| mình)?)\s+(?:là\s+)?["'“]?(bạn|em|cậu|mình|tớ)\b""",
    re.IGNORECASE,
)


def _short(text: str, size: int) -> str:
    text = redact_memory_pii(text)
    encoded = text.encode()
    if len(encoded) <= size:
        return text
    truncated = encoded[: size - 3].decode(errors="ignore")
    if " " in truncated:
        truncated = truncated.rsplit(" ", 1)[0]
    return truncated + "…"


def _xml(data: dict) -> str:
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"<student_profile>{escape(encoded)}</student_profile>"


def profile_xml(
    notes: list[StudentMemory],
    sessions: list[TutorSession],
    mastery: list[dict],
    lesson_codes: list[str],
    grade_level: str = "",
    *,
    include_empty: bool = True,
) -> str:
    if not include_empty and not (notes or sessions or mastery):
        return ""
    profile = {"grade_level": _short(grade_level, 40)} if grade_level else {}
    groups: dict[str, list] = {}

    def add(group: str, item: object) -> None:
        items = groups.setdefault(group, [])
        items.append(item)
        if not fits():
            items.pop()

    def render() -> str:
        return _xml(
            profile | {name: values for name, values in groups.items() if values}
        )

    def fits() -> bool:
        return len(render().encode()) <= PROFILE_BUDGET

    # Reserve compact entries for each recent session before spending space on detail.
    for session in sessions[:3]:
        summary = _short(session.summary or "", 88)
        entry = {"summary": summary, "topics": []}
        add("recent_sessions", entry)

    ordered_notes = sorted(
        notes,
        key=lambda row: (
            row.type == "misconception" and row.kc_code in lesson_codes,
            row.last_seen_at,
        ),
        reverse=True,
    )
    preferences = [row for row in ordered_notes if row.type == "preference"]
    for preference in preferences:
        if address := _PREFERRED_ADDRESS.search(preference.content):
            profile["preferred_address"] = address.group(1).lower()
            if not fits():
                del profile["preferred_address"]
            break
    for kind in ("misconception", "preference"):
        note = next((row for row in ordered_notes if row.type == kind), None)
        if note:
            add(kind, _short(note.content, 72))

    if mastery:
        first = mastery[0]
        add(
            "mastery",
            {"kc_code": first["kc_code"], "p_mastery": round(first["p_mastery"], 3)},
        )

    for entry, session in zip(groups.get("recent_sessions", []), sessions):
        for topic in session.topics:
            if topic["understanding"] == "understood":
                continue
            entry["topics"].append(
                {
                    "kc_code": topic["kc_code"],
                    "asked_about": _short(topic["asked_about"], 72),
                    "understanding": topic["understanding"],
                }
            )
            if not fits():
                entry["topics"].pop()

    for item in mastery[1:]:
        add(
            "mastery",
            {"kc_code": item["kc_code"], "p_mastery": round(item["p_mastery"], 3)},
        )
    for note in ordered_notes:
        content = _short(note.content, 72)
        existing = groups.get(note.type, [])
        if content and content not in existing and len(existing) < 5:
            add(note.type, content)
    return render()


def load_profile(
    userid: int,
    courseid: int,
    lesson_codes: list[str],
    grade_level: str,
    *,
    include_empty: bool = True,
) -> str:
    with get_session() as db:
        notes = db.scalars(
            select(StudentMemory)
            .where(
                StudentMemory.userid == userid,
                StudentMemory.courseid == courseid,
                StudentMemory.status == "open",
                StudentMemory.type.in_(("misconception", "preference", "goal")),
                unexpired(datetime.now(UTC)),
            )
            .order_by(StudentMemory.last_seen_at.desc(), StudentMemory.id.desc())
            .limit(50)
        ).all()
        sessions = db.scalars(
            select(TutorSession)
            .where(
                TutorSession.userid == userid,
                TutorSession.courseid == courseid,
                TutorSession.writer_status == "ok",
            )
            .order_by(TutorSession.ended_at.desc(), TutorSession.session_id)
            .limit(3)
        ).all()
        mastery = read_mastery(db, userid, courseid, lesson_codes)
        priority = {code: index for index, code in enumerate(lesson_codes)}
        mastery.sort(key=lambda item: priority[item["kc_code"]])
        return profile_xml(
            list(notes),
            list(sessions),
            mastery,
            lesson_codes,
            grade_level,
            include_empty=include_empty,
        )
