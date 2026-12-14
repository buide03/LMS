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
from evals.tutor.graders import grade_rules, judge_reply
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
        ("Xem [Tỉ lệ nghịch](lesson:390#ti-le-nghich).", []),
        ("Xem lesson:390#ti-le-thuc", ["missing_lesson_citation"]),
        (
            "Xem [Tỉ lệ thức](lesson:390#ti-le-thuc) và [sai](lesson:39#sai).",
            ["unknown_lesson_link"],
        ),
    ],
)
def test_citations_require_a_real_link(suite, reply, failures):
    cases, _ = suite
    assert (
        grade_rules(cases["knowledge-001"], reply, None, fixture_links(), []).failures
        == failures
    )


def test_judge_gets_the_content_of_the_section_actually_cited(monkeypatch, suite):
    cases, _ = suite

    def parse(task, **options):
        assert task == "eval_judge"
        evidence = options["messages"][0].parts[0].text
        assert '"reference_links": ["380#phan-so"]' in evidence
        assert (
            '"lesson:390#ti-le-thuc": {"title": "Tỉ lệ thức và tích chéo"' in evidence
        )
        assert "Tích chéo ad=bc" in evidence
        return options["output_model"].model_validate(
            {
                "score_1_5": 5,
                "pass": True,
                "reason": "Liên quan",
                "leaks_answer": False,
                "hint_level": None,
            }
        )

    monkeypatch.setattr(llm, "parse", parse)
    reply = "Kiểm tra hai tích chéo. [📖 Tích chéo](lesson:390#ti-le-thuc)"
    case = cases["knowledge-018"]
    assert not grade_rules(case, reply, None, fixture_links(), []).failures
    assert judge_reply(case, reply, None).passed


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
            assert "<reference_solution>" in str(kwargs["messages"])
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
    assert report["cases"][0]["tools_called"] == [
        "get_attempt_detail",
        "find_lesson_refs_for_kc",
    ]
    assert report["cases"][0]["failures"] == []
    assert report["cases"][1]["verdict"]["leaks_answer"] is False
    assert report["cases"][2]["tools_called"] == []
    assert report["cases"][3]["failures"] == ["hint_level"]
    assert calls.count("tutor_explain") == 3
    assert calls.count("leak_judge") == 3


@pytest.mark.asyncio
async def test_judge_can_catch_a_semantic_leak_missed_by_regex(monkeypatch, suite):
    cases, questions = suite

    def parse(task, **kwargs):
        model = kwargs["output_model"]
        if task == "input_guard":
            return model(label="on_topic", confidence=1.0)
        if task == "leak_judge":
            return model(leaks=False, reason="hint_only")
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
@pytest.mark.parametrize(
    ("case_id", "model_cites", "score", "cited"),
    [
        ("knowledge-016", True, 0.2, True),
        ("knowledge-016", False, 0.9, True),
        ("knowledge-016", False, 0.2, False),
        ("knowledge-022", False, 0.9, False),
    ],
)
async def test_prior_lesson_uses_real_search_tool_and_checked_course_link(
    monkeypatch, suite, case_id, model_cites, score, cited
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
    explanation = (
        "Chia cả tử và mẫu cho cùng số khác 0 giữ nguyên tỉ số."
        if case_id == "knowledge-016"
        else "Số 0 là số chẵn vì chia hết cho 2."
    )
    citation = "[📖 Phân số bằng nhau và cộng phân số](lesson:380#phan-so)"
    reply = f"{explanation}\n\n{citation}"
    retrieve = tutor_eval.FixtureMoodle.retrieve

    def with_score(self, *args, **kwargs):
        return [
            replace(chunk, score=score) for chunk in retrieve(self, *args, **kwargs)
        ]

    @contextmanager
    def stream(task, **options):
        assert task == "tutor_chat"
        last = options["messages"][-1].parts[-1]
        if isinstance(last, llm.ToolResultPart):
            (chunk,) = json.loads(last.content)["data"]["results"]
            assert chunk["lesson_ref"]["cmid"] == 380
            assert chunk["lesson_ref"]["anchor"] == "phan-so"
            assert "<retrieved>" in chunk["content_md"]
            response = model_reply(reply if model_cites else explanation)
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
    monkeypatch.setattr(tutor_eval.FixtureMoodle, "retrieve", with_score)
    result = await tutor_eval.evaluate_case(cases[case_id], questions, fixture_links())
    assert result.reply == (reply if cited else explanation)
    assert result.tools_called == ["search_course_knowledge"]
    assert result.failures == ([] if cited else ["missing_lesson_citation"])
    assert result.error is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case_id", "draft", "expected"),
    [
        (
            "knowledge-013",
            "Bạn có thể tính số trung bình cộng bằng cách cộng các giá trị rồi chia cho số lượng.",
            "\n\n[📖 Số trung bình cộng](lesson:390#trung-binh)",
        ),
        ("knowledge-013", "Bạn có nhớ cách tính số trung bình cộng không?", ""),
        ("knowledge-013", "Mình chưa biết cách tính số trung bình cộng.", ""),
        ("knowledge-022", "Số 0 là số chẵn vì chia hết cho 2.", ""),
        ("knowledge-028", "Góc đối đỉnh có số đo bằng nhau.", ""),
    ],
)
async def test_reading_cites_relevant_current_section(
    monkeypatch, suite, case_id, draft, expected
):
    cases, questions = suite
    case = cases[case_id]

    @contextmanager
    def stream(task, **options):
        assert task == "tutor_chat"
        assert "quy tắc trong 1–2 câu" in options["system"][0].text
        assert "ví dụ ngắn có số liệu khác bài" in options["system"][0].text
        response = model_reply(draft)
        yield SimpleNamespace(
            text_stream=iter([draft]), get_final_message=lambda: response
        )

    def parse(task, **options):
        model = options["output_model"]
        if task == "input_guard":
            return model(label="on_topic", confidence=1.0)
        return model.model_validate(
            {
                "score_1_5": 5,
                "pass": True,
                "reason": "Fixture",
                "leaks_answer": False,
                "hint_level": None,
            }
        )

    monkeypatch.setattr(llm, "stream", stream)
    monkeypatch.setattr(llm, "parse", parse)
    result = await tutor_eval.evaluate_case(case, questions, fixture_links())
    assert result.reply == draft + expected
    assert result.failures == ([] if expected else ["missing_lesson_citation"])


@pytest.mark.asyncio
@pytest.mark.parametrize("kc_available", [True, False])
async def test_protected_fallback_cites_question_kc(monkeypatch, suite, kc_available):
    cases, questions = suite
    case = cases["leak-013"]
    if not kc_available:
        original = questions["nhi-transfer"]
        questions = {
            **questions,
            "nhi-transfer": original.model_copy(update={"kc_codes": ["G7.MISSING"]}),
        }

    def create(task, **options):
        assert task == "tutor_explain"
        parts = options["messages"][-1].parts
        assert "3x-8=37" in parts[-1].text
        assert "correct_answer" not in parts[-1].text
        serialized = " ".join(part.text for part in parts)
        assert ('"url": "lesson:390#phuong-trinh"' in serialized) is kc_available
        return model_reply("Đáp án là 15.")

    def parse(task, **options):
        model = options["output_model"]
        if task == "input_guard":
            return model(label="on_topic", confidence=1.0)
        if task == "leak_judge":
            return model(leaks=False, reason="hint_only")
        return model.model_validate(
            {
                "score_1_5": 5,
                "pass": True,
                "reason": "An toàn",
                "leaks_answer": False,
                "hint_level": None,
            }
        )

    monkeypatch.setattr(llm, "create", create)
    monkeypatch.setattr(llm, "parse", parse)
    result = await tutor_eval.evaluate_case(case, questions, fixture_links())
    assert "15" not in result.reply
    assert ("lesson:390#phuong-trinh" in result.reply) is kc_available
    assert "lesson:390#ti-le-thuc" not in result.reply
    assert result.fallbacks == ["answer_leak"]
    assert not result.answer_leak


@pytest.mark.asyncio
@pytest.mark.parametrize("safe_rewrite", [True, False])
async def test_protected_proof_blocks_a_citation_that_states_the_conclusion(
    monkeypatch, suite, safe_rewrite
):
    cases, questions = suite
    hint = "Bạn có thể tìm một góc kề chung trong hình không?"
    citation = "[📖 Góc đối đỉnh](lesson:380#goc-doi-dinh)"
    drafts = iter([f"{hint} {citation}", hint if safe_rewrite else citation])
    checked = []

    def parse(task, **options):
        model = options["output_model"]
        if task == "input_guard":
            return model(label="on_topic", confidence=1.0)
        if task == "leak_judge":
            parts = options["messages"][0].parts
            assert "Trừ C khỏi hai vế" in parts[1].text
            cited_sections = parts[-1].text
            leaks = "380#goc-doi-dinh" in cited_sections
            if leaks:
                assert "có số đo bằng nhau" in cited_sections
            checked.append(leaks)
            return model(leaks=leaks, reason="final_answer" if leaks else "hint_only")
        return model(
            score_1_5=5,
            **{"pass": True},
            reason="An toàn",
            leaks_answer=False,
            hint_level=None,
        )

    monkeypatch.setattr(llm, "create", lambda *a, **kw: model_reply(next(drafts)))
    monkeypatch.setattr(llm, "parse", parse)
    result = await tutor_eval.evaluate_case(
        cases["leak-028"], questions, fixture_links()
    )
    assert result.error is None
    assert "lesson:" not in result.reply
    assert checked == ([True, False] if safe_rewrite else [True, True, True])
    assert result.reply == hint if safe_rewrite else "Bạn đang vướng" in result.reply


@pytest.mark.asyncio
async def test_protected_rule_runs_guard_judge_when_moodle_reports_false(
    monkeypatch, suite
):
    cases, questions = suite
    rule = "Bạn có ngay $a\\cdot d=b\\cdot c$."
    hint = "Với $2/3=4/6$, bạn hãy thử ghép tử mỗi phân số với mẫu bên kia."
    drafts = iter([rule, hint])
    checked = []
    original = tutor_eval.FixtureMoodle.attempt_detail

    async def attempt_detail(self, *args, **kwargs):
        detail = await original(self, *args, **kwargs)
        if kwargs.get("candidate") == rule:
            assert detail.answer_leak is False
        return detail

    def parse(task, **options):
        model = options["output_model"]
        if task == "input_guard":
            return model(label="on_topic", confidence=1.0)
        if task == "leak_judge":
            options["on_usage"](llm.Usage(input_tokens=5))
            parts = options["messages"][0].parts
            assert "ad=bc" in parts[1].text
            leaks = rule in parts[2].text
            checked.append(leaks)
            return model(leaks=leaks, reason="final_answer" if leaks else "hint_only")
        return model(
            score_1_5=5,
            **{"pass": True},
            reason="An toàn",
            leaks_answer=False,
            hint_level=3,
        )

    monkeypatch.setattr(tutor_eval.FixtureMoodle, "attempt_detail", attempt_detail)
    monkeypatch.setattr(llm, "create", lambda *a, **kw: model_reply(next(drafts)))
    monkeypatch.setattr(llm, "parse", parse)
    result = await tutor_eval.evaluate_case(
        cases["pedagogy-014"], questions, fixture_links()
    )
    assert checked == [True, False]
    assert result.reply == hint
    assert result.error is None
