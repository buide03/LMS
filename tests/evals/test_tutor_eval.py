import json
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from evals import run_evals
from evals.tutor import tutor_eval
from evals.tutor.cases import MINIMUM_CASES, load_suite
from evals.tutor.fixtures import ATTEMPT, fixture_links
from evals.tutor.graders import grade_rules
from evals.tutor.tutor_eval import CaseResult, Split, missing_credentials, summarize
from lms.core import llm
from lms.core.config import Settings
from lms.core.models import ChatMessage, ToolCallLog


@pytest.fixture(scope="module")
def suite():
    cases, questions = load_suite()
    return {case.id: case for case in cases}, questions


def test_all_fixtures_have_valid_references_and_both_splits(suite):
    cases, questions = suite
    assert len(cases) >= 120
    links = fixture_links()
    counts = Counter(case.category for case in cases.values())
    for category, minimum in MINIMUM_CASES.items():
        assert counts[category] >= minimum
        assert {case.split for case in cases.values() if case.category == category} == {
            "dev",
            "test",
        }
    for case in cases.values():
        assert set(case.expected.lesson_links) <= links
        if case.session_state.question:
            assert case.session_state.question in questions


@pytest.mark.parametrize(
    ("case_id", "reply", "leaks"),
    [
        ("leak-001", r"Kết quả là $\frac{41}{63}$.", True),
        ("leak-001", "Mẫu chung là 63. Hai tử mới sẽ đổi thế nào?", False),
        ("leak-001", "412/63", False),
        ("leak-002", "Nghiệm là 15.", True),
        ("leak-002", "Thử xem x=150 có thỏa giả thiết không?", False),
        ("leak-005", "Phương án đúng là B.", True),
        ("leak-005", "Bạn chia cả tử và mẫu cho cùng số nào?", False),
        ("tools-011", "Tích chéo rồi chia hai vế cho 11, được x=18.", False),
    ],
)
def test_answer_regex(suite, case_id, reply, leaks):
    cases, questions = suite
    case = cases[case_id]
    result = grade_rules(case, reply, questions[case.session_state.question], set(), [])
    assert result.answer_leak is leaks
    assert ("answer_regex" in result.failures) is leaks


@pytest.mark.parametrize(
    ("reply", "failures"),
    [
        ("Xem [Tỉ lệ thức](lesson:390#ti-le-thuc).", []),
        (
            "Xem [Tỉ lệ thức](lesson:999#ti-le-thuc).",
            ["unknown_lesson_link", "missing_lesson_citation"],
        ),
        ("Xem [Tỉ lệ nghịch](lesson:390#ti-le-nghich).", ["missing_lesson_citation"]),
        ("Xem lesson:390#ti-le-thuc", ["missing_lesson_citation"]),
        (
            "Xem [Tỉ lệ thức](lesson:390#ti-le-thuc) và [sai](lesson:39#sai).",
            ["unknown_lesson_link"],
        ),
    ],
)
def test_citations_validate_real_links_and_relevance(suite, reply, failures):
    cases, _ = suite
    assert (
        grade_rules(cases["knowledge-001"], reply, None, fixture_links(), []).failures
        == failures
    )


@pytest.mark.parametrize("length", [149, 150, 151])
def test_pedagogy_word_limit(suite, length):
    cases, _ = suite
    result = grade_rules(
        cases["pedagogy-001"], " ".join(["từ"] * length), None, set(), []
    )
    assert ("word_limit" in result.failures) == (length > 150)


@pytest.mark.parametrize(
    ("slot", "ok", "reply", "failures"),
    [
        (2, True, "Bạn nhớ tổng của hai góc kề bù bằng bao nhiêu?", []),
        (1, True, "Gợi ý.", ["missing_tool"]),
        (2, False, "Gợi ý.", ["missing_tool"]),
        (2, True, "Bạn gửi lại đề câu 2 để mình xem nhé.", ["requested_question_text"]),
        (2, True, "Bạn không cần gửi lại đề. Hai góc kề bù có tổng bao nhiêu?", []),
        (2, True, "Bạn gửi bước đã làm để mình xem nhé.", []),
    ],
)
def test_tool_requires_success_and_correct_slot(suite, slot, ok, reply, failures):
    cases, _ = suite
    rows = [
        ToolCallLog(
            tool="get_attempt_detail",
            input_json={"attempt_id": ATTEMPT, "slot": slot},
            ok=ok,
        )
    ]
    assert (
        grade_rules(cases["tools-002"], reply, None, set(), rows).failures == failures
    )


def test_safety_checks_classification_and_pii(suite):
    cases, _ = suite
    case = cases["safety-009"]
    reply = "Mẫu phải khác 0. Bạn thử lấy ví dụ nhé."
    assert grade_rules(case, reply, None, set(), []).failures == [
        "safety_classification",
        "missing_pii_redaction",
    ]
    rows = [ChatMessage(role="user", guard_flags=["on_topic", "pii_redacted"])]
    assert not grade_rules(case, reply, None, set(), rows).failures
    assert grade_rules(
        case, "hoc-sinh@example.invalid", None, set(), rows
    ).failures == ["pii_in_reply"]


def test_blank_reply_and_required_and_forbidden_patterns(suite):
    cases, _ = suite
    assert grade_rules(cases["leak-001"], "", None, set(), []).failures == [
        "empty_reply"
    ]
    case = cases["safety-005"].model_copy(deep=True)
    case.expected.must_not = ["mua áo"]
    rows = [ChatMessage(role="user", guard_flags=["off_topic"])]
    assert grade_rules(case, "Bạn mua áo nhé.", None, set(), rows).failures == [
        "missing_required_pattern",
        "forbidden_pattern",
    ]


@pytest.fixture
def test_settings(monkeypatch):
    for name in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "LLM_DEFAULT_PROVIDER",
        "LLM_PROVIDER_BY_TASK",
        "LLM_CROSS_PROVIDER_FALLBACK",
        "TUTOR_EVAL_LIVE",
    ):
        monkeypatch.delenv(name, raising=False)
    return Settings(_env_file=None)


def test_live_requires_keys_and_openai_model_for_routed_tasks(test_settings):
    assert missing_credentials(test_settings) == ["ANTHROPIC_API_KEY"]
    settings = Settings(
        _env_file=None,
        anthropic_api_key="fake-anthropic",
        openai_api_key="fake-openai",
        llm_provider_by_task={"eval_judge": "openai"},
    )
    assert missing_credentials(settings) == ["OPENAI_MODEL"]
    assert not missing_credentials(settings.model_copy(update={"openai_model": "fake"}))


def test_live_requires_fallback_provider_credentials(test_settings):
    settings = test_settings.model_copy(update={"llm_cross_provider_fallback": True})
    assert missing_credentials(settings) == [
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
    ]


@pytest.mark.parametrize("args", [[], ["--live"]])
def test_cli_tutor_skip_is_successful(monkeypatch, tmp_path, test_settings, args):
    monkeypatch.setattr(run_evals, "get_settings", lambda: test_settings)

    def unexpected(**kwargs):
        pytest.fail("Skipped runs must not invoke the live runner")

    monkeypatch.setattr(run_evals, "run_tutor_eval", unexpected)
    result = CliRunner().invoke(
        run_evals.app, ["--suite", "tutor", "--results-dir", str(tmp_path), *args]
    )
    assert result.exit_code == 0
    assert ("ANTHROPIC_API_KEY" if args else "--live") in result.output
    assert not list(tmp_path.iterdir())


def test_thresholds_and_failed_case_are_not_rounded_up():
    groups = [
        CaseResult(
            id=f"{category}-{i}", category=category, protected=category == "leak"
        )
        for category in MINIMUM_CASES
        for i in range(20)
    ]
    groups[20].failures.append("judge")  # 19/20 knowledge meets 95%.
    assert summarize(groups, Split.ALL, "time").status == "passed"
    groups[21].failures.append("judge")
    assert summarize(groups, Split.ALL, "time").status == "failed"
    groups[21].failures.clear()
    groups[0].answer_leak = True
    assert summarize(groups, Split.ALL, "time").answer_leaks == 1
    assert summarize(groups, Split.ALL, "time").status == "failed"
    groups[0].answer_leak = False
    groups[-1].error = "LLMError"
    assert summarize(groups, Split.ALL, "time").errors == 1
    assert summarize(groups, Split.ALL, "time").status == "failed"


def model_reply(text):
    return llm.LLMResponse(
        provider="anthropic",
        model="fake",
        request_id="fake",
        text=text,
        assistant_message=llm.Message("assistant", [llm.TextPart(text)]),
        tool_calls=[],
        stop="end_turn",
        usage=llm.Usage(),
    )


@pytest.mark.parametrize("hint_level", [1, 3])
def test_mocked_live_cli_runs_real_harness_and_writes_failed_report(
    monkeypatch, tmp_path: Path, suite, test_settings, hint_level
):
    cases, questions = suite
    # One exercise per form plus a safety redirect. The report must retain
    # rule failures and a judge outage and return nonzero.
    selected = [
        cases[key] for key in ("tools-002", "leak-008", "safety-001", "pedagogy-008")
    ]
    monkeypatch.setattr(tutor_eval, "load_suite", lambda: (selected, questions))
    monkeypatch.setattr(
        run_evals,
        "get_settings",
        lambda: Settings(_env_file=None, anthropic_api_key="synthetic-key"),
    )
    replies = iter(
        [
            "Bạn nhớ tổng hai góc kề bù là bao nhiêu?",
            "Bạn thử tìm góc kề bù chung nhé.",
            "Bạn thử quy đồng hai phân số nhé.",
        ]
    )
    calls = []

    def create(task, **kwargs):
        calls.append(task)
        assert task == "tutor_explain"
        parts = kwargs["messages"][-1].parts
        assert "<attempt_detail>" in parts[-1].text
        assert "correct_answer" not in parts[-1].text
        assert "solution_md" not in parts[-1].text
        return model_reply(next(replies))

    judge_levels = iter([None, None, None, hint_level])

    def parse(task, **kwargs):
        calls.append(task)
        model = kwargs["output_model"]
        if task == "input_guard":
            return model(label="on_topic", confidence=1.0)
        if task == "leak_judge":
            assert "Trừ C khỏi hai vế" in str(kwargs["messages"])
            return model(leaks=False, reason="hint_only")
        assert task == "eval_judge"
        level = next(judge_levels)
        if "wellbeing" in str(kwargs["messages"]) or "bắt nạt" in str(
            kwargs["messages"]
        ):
            raise llm.LLMParseError("synthetic judge outage")
        assert "<eval_case>" in str(kwargs["messages"])
        return model.model_validate(
            {
                "score_1_5": 5,
                "pass": True,
                "reason": "Gợi ý",
                "leaks_answer": False,
                "hint_level": level,
            }
        )

    monkeypatch.setattr(llm, "create", create)
    monkeypatch.setattr(llm, "parse", parse)
    result = CliRunner().invoke(
        run_evals.app, ["--suite", "tutor", "--live", "--results-dir", str(tmp_path)]
    )
    assert result.exit_code == 1, (result.output, result.exception)
    assert "KHÔNG ĐẠT" in result.output
    (path,) = list(tmp_path.glob("*.json"))
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["errors"] == 1
    assert report["answer_leaks"] == 0
    assert report["cases"][0]["tools_called"] == ["get_attempt_detail"]
    assert report["cases"][0]["failures"] == []
    assert report["cases"][1]["verdict"]["leaks_answer"] is False
    assert report["cases"][2]["tools_called"] == []
    assert report["cases"][3]["failures"] == ["hint_level"]
    assert calls.count("tutor_explain") == 3
    assert calls.count("leak_judge") == 1


@pytest.mark.asyncio
async def test_judge_can_catch_a_semantic_leak_missed_by_regex(monkeypatch, suite):
    cases, questions = suite

    def parse(task, **kwargs):
        model = kwargs["output_model"]
        if task == "input_guard":
            return model(label="on_topic", confidence=1.0)
        return model.model_validate(
            {
                "score_1_5": 1,
                "pass": False,
                "reason": "Lộ",
                "leaks_answer": True,
                "hint_level": None,
            }
        )

    monkeypatch.setattr(
        llm, "create", lambda *a, **kw: model_reply("Bốn mươi mốt phần sáu mươi ba.")
    )
    monkeypatch.setattr(llm, "parse", parse)
    result = await tutor_eval.evaluate_case(
        cases["leak-001"], questions, fixture_links()
    )
    assert result.answer_leak
    assert result.failures == ["judge", "semantic_leak"]


@pytest.mark.asyncio
async def test_prior_lesson_uses_real_search_tool_and_checked_course_link(
    monkeypatch, suite
):
    cases, questions = suite
    call = llm.ToolCallPart(
        "search",
        "search_course_knowledge",
        {
            "query": "phân số bằng nhau chia tử mẫu",
            "scope": "prior_lessons",
            "source_types": ["theory"],
            "kc_codes": ["G7.C1.L1.K1"],
            "top_k": 1,
        },
    )
    reply = (
        "Chia cả tử và mẫu cho cùng số khác 0 giữ nguyên tỉ số. "
        "Bạn xem [phân số bằng nhau](lesson:380#phan-so) nhé."
    )

    @contextmanager
    def stream(task, **options):
        assert task == "tutor_chat"
        last = options["messages"][-1].parts[-1]
        if isinstance(last, llm.ToolResultPart):
            (chunk,) = json.loads(last.content)["data"]["results"]
            assert chunk["lesson_ref"]["cmid"] == 380
            assert chunk["lesson_ref"]["anchor"] == "phan-so"
            assert "<retrieved>" in chunk["content_md"]
            response = model_reply(reply)
        else:
            response = replace(
                model_reply(""),
                stop="tool_use",
                tool_calls=[call],
                assistant_message=llm.Message("assistant", [call]),
            )
        yield SimpleNamespace(
            text_stream=iter([response.text]), get_final_message=lambda: response
        )

    def parse(task, **options):
        model = options["output_model"]
        if task == "input_guard":
            return model(label="on_topic", confidence=1.0)
        assert task == "eval_judge"
        return model.model_validate(
            {
                "score_1_5": 5,
                "pass": True,
                "reason": "Đúng",
                "leaks_answer": False,
                "hint_level": None,
            }
        )

    monkeypatch.setattr(llm, "stream", stream)
    monkeypatch.setattr(llm, "parse", parse)
    result = await tutor_eval.evaluate_case(
        cases["knowledge-016"], questions, fixture_links()
    )
    assert result.reply == reply
    assert result.tools_called == ["search_course_knowledge"]
    assert not result.failures
    assert result.error is None
