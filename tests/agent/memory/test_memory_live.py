"""Live evaluation of Tutor recall across five synthetic session pairs."""

from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from lms.agent.memory import profile, writer
from lms.agent.memory.models import TutorSession
from lms.agent.tutor.context_builder import _prompt
from lms.core import llm
from lms.core.config import get_settings
from lms.core.models import ChatMessage

pytestmark = pytest.mark.live


@pytest.mark.parametrize(
    ("first_question", "terms"),
    [
        (
            "Vì sao phải quy đồng mẫu số trước khi cộng hai phân số?",
            ("quy đồng", "mẫu số"),
        ),
        ("Vì sao 0,(3) là số thập phân tuần hoàn?", ("tuần hoàn", "chu kỳ", "chu kì")),
        (
            "Khi chuyển một số hạng sang vế kia thì tại sao phải đổi dấu?",
            ("đổi dấu", "chuyển vế"),
        ),
        (
            "Khi nào hai đại lượng tỉ lệ nghịch với nhau?",
            ("tỉ lệ nghịch", "tỷ lệ nghịch"),
        ),
        ("Làm sao phân biệt lũy thừa và phép nhân lặp lại?", ("lũy thừa", "luỹ thừa")),
    ],
)
def test_tutor_recalls_question_from_previous_session(
    first_question, terms, monkeypatch
):
    settings = get_settings()
    for task in ("memory_writer", "tutor_chat"):
        provider = settings.llm_provider_by_task.get(
            task, settings.llm_default_provider
        )
        key = getattr(settings, f"{provider}_api_key")
        if not key or key.get_secret_value().startswith("example-"):
            pytest.skip(
                f"Set {provider.upper()}_API_KEY for the live memory evaluation"
            )

    # Synthetic redacted chat from session A. Only the writer sees this question.
    db = MagicMock()
    db.scalars.return_value = [ChatMessage(role="user", content=first_question)]
    monkeypatch.setattr(writer, "indexed_course_codes", lambda *_: {"KC.SYNTHETIC"})
    monkeypatch.setattr(writer, "save_memory", Mock(return_value=(1, False)))
    summary = writer._interpret(
        db,
        "session-a",
        {
            "userid": 42,
            "courseid": 12,
            "lesson_ids": [],
            "trace_ids": [],
            "ended_at": None,
        },
        Path("."),
    )
    session = TutorSession(**summary)
    assert session.summary
    profile_text = profile.profile_xml([], [session], [], [])
    task_prompt = (
        _prompt().replace("{grade_level}", "7").replace("{course_name}", "Ôn tập Toán")
    )
    # Session B receives the profile and a fresh question, without A's conversation history.
    result = llm.create(
        "tutor_chat",
        system=task_prompt,
        messages=[
            llm.Message(
                "user",
                [
                    llm.TextPart(profile_text),
                    llm.TextPart(
                        "<student_message>Buổi trước em đã hỏi về điều gì? Nhắc lại giúp em nhé.</student_message>"
                    ),
                ],
            )
        ],
        effort="low",
        max_tokens=2048,
    )
    assert any(term in result.text.casefold() for term in terms), result.text
