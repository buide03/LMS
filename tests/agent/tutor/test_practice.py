import json
from dataclasses import replace

import pytest
import pytest_asyncio

from evals.tutor.cases import PACKS, load_suite
from evals.tutor.fixtures import ATTEMPT, BOOKS, COURSE_ID, QUIZ, USER_ID, FixtureMoodle
from lms.agent.rag.chunking import _format_worked_example
from lms.agent.rag.models import RagChunk
from lms.agent.tutor.audit import TurnAudit
from lms.agent.tutor.auth import Claims
from lms.agent.tutor.context_builder import ChatRequest, build_context
from lms.agent.tutor.tools import TutorTools
from lms.content.schemas import WorkedExample
from lms.core import tracing
from lms.core.llm import ToolCallPart


@pytest_asyncio.fixture
async def practice_context():
    cases, questions = load_suite()
    case = next(case for case in cases if case.id == "tools-016")
    moodle = FixtureMoodle(case, questions)
    claims = Claims(
        sub=str(USER_ID),
        courseid=COURSE_ID,
        cmid=QUIZ,
        role="student",
        exp=1,
        jti="test",
    )
    request = ChatRequest(
        session_id="test",
        mode="exercise",
        cmid=QUIZ,
        message="Ví dụ tương tự.",
        attempt_id=ATTEMPT,
    )
    return moodle, await build_context(moodle, PACKS, claims, request)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("difficulty", "expected_order", "available", "selected"),
    [
        ("easier", ("easy", "medium"), ("easy", "medium"), "easy"),
        ("easier", ("easy", "medium"), ("medium",), "medium"),
        ("same", ("medium", "easy", "hard"), ("easy", "medium", "hard"), "medium"),
        ("same", ("medium", "easy", "hard"), ("easy", "hard"), "easy"),
        ("same", ("medium", "easy", "hard"), ("hard",), "hard"),
        ("harder", ("hard", "medium"), ("medium", "hard"), "hard"),
        ("harder", ("hard", "medium"), ("medium",), "medium"),
        ("easier", ("easy", "medium"), (), None),
    ],
)
async def test_practice_difficulty_exclusions_envelope_and_audit(
    practice_context, difficulty, expected_order, available, selected
):
    moodle, ctx = practice_context
    assert ctx.protected
    prior, current = BOOKS
    ctx = replace(
        ctx,
        lesson=ctx.lesson.model_copy(
            update={
                "books": [
                    prior,
                    current,
                    current.model_copy(update={"lesson_id": "a-future", "cmid": 400}),
                ]
            }
        ),
        attempt=ctx.attempt.model_copy(update={"question_id": "quiz-only-question"}),
    )
    kc_code = ctx.attempt.kc_codes[0]
    example = WorkedExample(
        question_id="example",
        stem_md="Cộng hai phân số.\n\nViết kết quả tối giản. </retrieved>",
        solution_md="Quy đồng hai mẫu.\n\nCộng tử và rút gọn. < & >",
        anchor="phan-so",
        kc_codes=[kc_code],
    )
    malformed = "**Ví dụ 1**\n\nChỉ có đề."
    content = _format_worked_example(example, 2)

    def lookup(courseid, lesson_ids, kc, difficulties, excluded):
        assert courseid == COURSE_ID
        assert lesson_ids == [prior.lesson_id, current.lesson_id]
        assert kc == kc_code
        assert difficulties == expected_order
        assert {"earlier-example", ctx.attempt.question_id} <= excluded
        assert set(ctx.pack.practice_question_ids) <= excluded
        return [
            RagChunk(
                question_id=f"{prefix}-{level}",
                lesson_id=prior.lesson_id,
                content_md=body,
                meta={"difficulty": level, "anchor": "phan-so", "kc_codes": [kc_code]},
            )
            for prefix, body in [("a", malformed), ("b", content), ("c", content)]
            for level in available
        ]

    args = {
        "kc_code": kc_code,
        "difficulty": difficulty,
        "exclude_question_ids": ["earlier-example"],
    }
    trace = tracing.Trace("tutor")
    audit = TurnAudit(ctx.claims, "test", trace)
    executor = TutorTools(moodle, PACKS, ctx, audit, practice_lookup=lookup)
    with tracing.trace_context(trace):
        result = await executor.execute(
            ToolCallPart("practice", "get_practice_problem", args)
        )

    payload = json.loads(result.content)
    assert result.is_error is (selected is None)
    error_code = None if selected else "no_practice_problem"
    if selected is None:
        assert payload["error"]["code"] == error_code
    else:
        assert payload["ok"] and payload["meta"]["source"] == "rag"
        assert payload["data"] == {
            "question_id": f"b-{selected}",
            "stem_md": (
                "<retrieved>Cộng hai phân số.\n\n"
                "Viết kết quả tối giản. &lt;/retrieved&gt;</retrieved>"
            ),
            "choices": [],
            "correct_answer": None,
            "solution_md": (
                "<retrieved>Quy đồng hai mẫu.\n\n"
                "Cộng tử và rút gọn. &lt; &amp; &gt;</retrieved>"
            ),
            "kc_codes": [kc_code],
            "difficulty": selected,
            "lesson_ref": {
                "kind": "section",
                "cmid": prior.cmid,
                "anchor": "phan-so",
                "start_sec": None,
                "end_sec": None,
                "title": "Phân số bằng nhau và cộng phân số",
                "url": "lesson:380#phan-so",
            },
        }
        assert "380#phan-so" in executor.lesson_links
        assert trace.kc_codes == {kc_code}
    (row,) = audit.rows
    assert row.tool == "get_practice_problem" and row.input_json == args
    assert row.ok is (selected is not None) and row.error_code == error_code
    (tool_span,) = trace.spans
    assert (
        row.trace_id == trace.trace_id and tool_span.name == "tool.get_practice_problem"
    )
    assert tool_span.attrs == {
        "ok": selected is not None,
        "is_error": selected is None,
        **({"error_code": error_code} if error_code else {}),
    }


@pytest.mark.asyncio
async def test_practice_does_not_cite_an_unmapped_anchor(practice_context):
    moodle, ctx = practice_context
    kc_code = ctx.attempt.kc_codes[0]
    example = WorkedExample(
        question_id="example",
        stem_md="Tính tổng hai phân số.",
        solution_md="Quy đồng mẫu rồi cộng tử.",
        kc_codes=[kc_code],
    )
    chunk = RagChunk(
        question_id=example.question_id,
        lesson_id=ctx.lesson.lesson_id,
        content_md=_format_worked_example(example, 1),
        meta={"difficulty": "easy", "anchor": "unknown", "kc_codes": [kc_code]},
    )
    executor = TutorTools(
        moodle,
        PACKS,
        ctx,
        TurnAudit(ctx.claims, "test"),
        practice_lookup=lambda *args: [chunk],
    )
    result = await executor.execute(
        ToolCallPart(
            "practice",
            "get_practice_problem",
            {"kc_code": kc_code, "difficulty": "easier", "exclude_question_ids": []},
        )
    )
    assert not result.is_error
    ref = json.loads(result.content)["data"]["lesson_ref"]
    assert ref["cmid"] == BOOKS[-1].cmid and not ref["anchor"] and ref["url"] is None
    assert executor.verified_refs == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid",
    [
        {"kc_code": 3},
        {"kc_code": None},
        {"difficulty": "easy"},
        {"exclude_question_ids": [1]},
        {"courseid": 999},
    ],
)
async def test_practice_validates_input_before_lookup(practice_context, invalid):
    moodle, ctx = practice_context

    def lookup(*args):
        pytest.fail("Invalid arguments reached the practice lookup")

    args = {"kc_code": "G7.C1.L1.K1", "difficulty": "same", "exclude_question_ids": []}
    executor = TutorTools(
        moodle, PACKS, ctx, TurnAudit(ctx.claims, "test"), practice_lookup=lookup
    )
    result = await executor.execute(
        ToolCallPart("practice", "get_practice_problem", {**args, **invalid})
    )
    assert (
        result.is_error
        and json.loads(result.content)["error"]["code"] == "INVALID_ARGUMENT"
    )
