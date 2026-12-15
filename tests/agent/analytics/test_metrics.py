from datetime import timedelta

import pytest

from evals.analytics.fixtures import KC, NAMES, NOW, snapshot
from lms.agent.analytics import metrics, rules
from lms.agent.analytics.domain import GateError


def measure(source, *, student_id=None):
    return metrics.compute_metrics(
        source, day=NOW.date(), days=14, names=NAMES, student_id=student_id
    )


def test_inactive_student_has_prior_evidence_for_critical_rule():
    source = snapshot("inactive")
    for row in source["tutor"]["traces"]:
        row["started_at"] -= timedelta(days=4)
        row["ended_at"] -= timedelta(days=4)
    source["tutor"]["daily"][0]["day"] = (
        source["tutor"]["traces"][0]["started_at"].date().isoformat()
    )
    source["moodle"]["enrolments"][0]["last_access"] -= 4 * 86400
    measured = measure(source)
    values = measured["students"]["41"]["values"]
    assert (values["days_inactive"], values["data_points"]) == (8, 4)
    [alert] = [
        item
        for item in rules.evaluate(7, measured, rules.load_rules(), {})["alerts"]
        if item["rule_id"] == "inactive"
    ]
    assert alert["severity"] == "critical"


def test_different_blocked_counts_between_sources_fail_closed():
    source = snapshot("inactive")
    source["tutor"]["daily"][0]["answer_seeking_blocked"] = 1
    with pytest.raises(GateError, match="tutor_daily_mismatch"):
        measure(source)


def test_persistent_misconception_can_trigger_without_mastery_or_recent_tutor_kc():
    source = snapshot()
    source["tutor"]["mastery"] = []
    source["tutor"]["sessions"] = []
    for trace in source["tutor"]["traces"]:
        trace["kc_codes"] = []
    for attempt in source["moodle"]["quiz_attempts"]:
        attempt["questions"][0]["kc_codes"] = []
    measured = measure(source)
    result = rules.evaluate(7, measured, rules.load_rules(), {})
    assert ("persistent_misconception", KC) in {
        (a["rule_id"], a["subject"]) for a in result["alerts"]
    }


@pytest.mark.parametrize("invalid_grade", [1.1, float("nan")])
def test_invalid_quiz_grades_fail_closed(invalid_grade):
    source = snapshot()
    source["moodle"]["quiz_attempts"][0]["questions"][0]["fraction"] = invalid_grade
    with pytest.raises(GateError, match="invalid_quiz_grade"):
        measure(source)


def test_invalid_mastery_and_transferred_student_cannot_be_reported():
    source = snapshot()
    source["tutor"]["mastery"][0]["p_mastery"] = 1.1
    with pytest.raises(GateError, match="invalid_mastery"):
        measure(source)
    with pytest.raises(GateError, match="student_not_enrolled"):
        measure(snapshot("transfer"), student_id=41)
