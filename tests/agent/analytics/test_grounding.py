import pytest

from evals.analytics.fixtures import KC, NAMES, NOW, snapshot
from lms.agent.analytics import grounding, metrics, report, rules
from lms.core import llm
from lms.core.llm import LLMTruncated


@pytest.fixture
def input_and_report():
    measured = metrics.compute_metrics(
        snapshot(), day=NOW.date(), days=1, names=NAMES, student_id=None
    )
    alerts = rules.evaluate(7, measured, rules.load_rules(), {})["alerts"]
    source = report.report_input(measured, alerts, {"41": "S001", "42": "S002"}, NAMES)
    return source, grounding.fallback(source, insufficient=True)


@pytest.mark.parametrize(
    "statement,issue",
    [
        ("Có 9999 học sinh.", "number"),
        ("Cần xem kết quả của S999.", "students"),
        ("Xem lại G7.C8.L9.K123.", "kc"),
        ("Chuyển cảnh báo A999.", "alerts"),
        ("Nguyễn An Bình cần hỗ trợ.", "text"),
        ("Học sinh lười tham gia.", "text"),
        ("Gửi thư tới student@example.invalid.", "text"),
    ],
)
def test_grounding_rejects_unsupported_prose(input_and_report, statement, issue):
    source, valid = input_and_report
    invalid = valid.model_copy(update={"class_summary": statement})
    assert issue in grounding.validate(invalid, source, NAMES)


@pytest.mark.parametrize(
    "update,issue",
    [
        ({"student_ref": "S002"}, "students"),
        ({"alert_keys": ["A999"]}, "alerts"),
        ({"severity": "critical"}, "severity"),
        ({"evidence": [report.Evidence(metric_key="invented", value=4)]}, "evidence"),
    ],
)
def test_grounding_checks_student_evidence(input_and_report, update, issue):
    source, valid = input_and_report
    [finding] = valid.students_needing_attention
    invalid = valid.model_copy(
        update={"students_needing_attention": [finding.model_copy(update=update)]}
    )
    assert issue in grounding.validate(invalid, source, NAMES)


def test_grounding_requires_reported_misconception_and_count(input_and_report):
    source, valid = input_and_report
    [item] = valid.common_misconceptions
    for wrong in (
        item.model_copy(update={"kc_code": "G7.C8.L9.K1"}),
        item.model_copy(
            update={"description": "Tự cho rằng mọi phân số đều bằng nhau"}
        ),
        item.model_copy(update={"student_count": 2}),
    ):
        invalid = valid.model_copy(update={"common_misconceptions": [wrong]})
        assert grounding.validate(invalid, source, NAMES) == ["misconception"]
    assert item.kc_code == KC
    assert grounding.validate(valid, source, NAMES) == []


def test_grounding_allows_percentage_rounding_but_checks_evidence(input_and_report):
    source, valid = input_and_report
    source["metrics"]["class"]["quiz_accuracy_pct"] = 33.33333
    evidence = report.Evidence(metric_key="quiz_accuracy_pct", value=33.3)
    highlight = report.Highlight(text="Lớp đạt 33,3%.", evidence=[evidence])
    result = valid.model_copy(update={"highlights": [highlight]})
    assert grounding.validate(result, source, NAMES) == []
    assert "evidence" in grounding.validate(
        valid.model_copy(
            update={"highlights": [highlight.model_copy(update={"evidence": []})]}
        ),
        source,
        NAMES,
    )


def test_report_retries_truncation_with_larger_budget(monkeypatch, input_and_report):
    source, valid = input_and_report
    budgets = []

    def parse(task, *, max_tokens, output_model, **kwargs):
        assert task == "analytics_report" and output_model is report.ClassReport
        budgets.append(max_tokens)
        if len(budgets) == 1:
            raise LLMTruncated("truncated")
        return valid

    monkeypatch.setattr(llm, "parse", parse)
    assert report.generate(source, run_id="run-id") == valid
    assert budgets == [4096, 8192]
