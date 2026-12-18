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


def test_answer_seeking_uses_active_answer_requests_in_full_and_partial_days():
    source = snapshot()
    tutor = source["tutor"]
    # One request on the first day in the window and two before today's cutoff.
    first = tutor["traces"][0]
    first["started_at"] -= timedelta(days=6)
    first["ended_at"] -= timedelta(days=6)
    tutor["daily"].append(
        {
            "userid": 41,
            "day": first["started_at"].date().isoformat(),
            "turns": 1,
            "answer_requests": 1,
            "answer_seeking_blocked": 1,
        }
    )
    tutor["daily"][0]["answer_requests"] = 99
    source_before_week = {
        **first,
        "started_at": first["started_at"] - timedelta(days=1),
    }
    tutor["traces"].append(source_before_week)

    def answer_alert(measured):
        return [
            a
            for a in rules.evaluate(7, measured, rules.load_rules(), {})["alerts"]
            if a["rule_id"] == "answer_seeking"
        ]

    measured = measure(source)
    values = measured["students"]["41"]["values"]
    assert (values["answer_requests_7d"], values["answer_seeking_blocked_7d"]) == (3, 1)
    assert len(answer_alert(measured)) == 1

    for row in tutor["traces"][1:3]:
        row["attempt_state"] = "finished"
        row["answer_seeking_blocked"] = True
    measured = measure(source)
    values = measured["students"]["41"]["values"]
    assert (values["answer_requests_7d"], values["answer_seeking_blocked_7d"]) == (1, 3)
    assert not answer_alert(measured)


def test_different_answer_request_counts_between_sources_fail_closed():
    source = snapshot("inactive")
    source["tutor"]["daily"][0]["answer_requests"] = 1
    with pytest.raises(GateError, match="tutor_daily_mismatch"):
        measure(source)


def test_legacy_snapshot_has_zero_answer_requests():
    source = snapshot()
    for row in source["tutor"]["traces"]:
        del row["intent"], row["attempt_state"]
    for row in source["tutor"]["daily"]:
        del row["answer_requests"]
    assert measure(source)["students"]["41"]["values"]["answer_requests_7d"] == 0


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
