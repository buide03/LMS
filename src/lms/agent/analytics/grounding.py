"""Verify report references, evidence, and free-text safety."""

import re
from collections import defaultdict
from math import isclose

from lms.agent.analytics.privacy import KC_CODE, STUDENT_REF, safe_text
from lms.agent.analytics.report import (
    ClassReport,
    Evidence,
    GroundingIssue,
    Misconception,
    StudentFinding,
)
from lms.agent.analytics.rules import RULE_LABELS, SEVERITY

_KC_REFERENCE = re.compile(
    r"(?<![\w.-])(?:[A-Za-z][\w-]*(?:\.[\w-]+)*\.K\d+|KC[-_]?\d+)(?![\w-])",
    re.ASCII | re.IGNORECASE,
)
_NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?%?")
_ALERT_REF = re.compile(r"\bA\d{3,}\b")


def _equal(key: str, value: float, actual: float) -> bool:
    percent = key.endswith(("_pct", "accuracy_trend_7d", "help_then_correct_rate"))
    return isclose(value, actual, rel_tol=0, abs_tol=1e-6) or (
        percent and isclose(value, round(actual, 1), rel_tol=0, abs_tol=1e-6)
    )


def _evidence(items: list[Evidence], metrics: dict) -> bool:
    return bool(items) and all(
        e.metric_key in metrics and _equal(e.metric_key, e.value, metrics[e.metric_key])
        for e in items
    )


def _codes(student: dict) -> set[str]:
    return {
        key.removeprefix("kc.").rsplit(".", 1)[0]
        for key in student["values"]
        if key.startswith("kc.")
    } | {
        item["kc_code"]
        for field in ("topics", "open_misconceptions")
        for item in student[field]
    }


def _prose_issues(
    text: str, *, names: list[str], refs: set[str], codes: set[str], evidence: dict
) -> set[GroundingIssue]:
    issues = set()
    if not safe_text(text, names, limit=1500) or "<" in text or ">" in text:
        issues.add("text")
    if {match.upper() for match in STUDENT_REF.findall(text)} - refs:
        issues.add("students")
    text = STUDENT_REF.sub("", text)
    if _ALERT_REF.search(text):
        issues.add("alerts")
    if set(_KC_REFERENCE.findall(text)) - codes:
        issues.add("kc")
    for code in sorted(codes, key=len, reverse=True):
        text = re.sub(rf"(?<![\w.-]){re.escape(code)}(?![\w-])", "", text)
    for token in _NUMBER.findall(text):
        value = float(token.rstrip("%").replace(",", "."))
        if not any(
            (
                not token.endswith("%")
                or key.endswith("_pct")
                or key == "help_then_correct_rate"
            )
            and _equal(key, value, actual)
            for key, actual in evidence.items()
        ):
            issues.add("number")
    return issues


def validate(
    report: ClassReport, source: dict, names: list[str]
) -> list[GroundingIssue]:
    issues = set()
    metrics = source["metrics"]
    students = metrics["students"]
    alerts = defaultdict(dict)
    for alert in source["alerts"]:
        alerts[alert["student_ref"]][alert["alert_key"]] = alert
    codes = set().union(*(_codes(student) for student in students.values()))
    refs = [item.student_ref for item in report.students_needing_attention]
    if len(refs) != len(set(refs)) or set(refs) != alerts.keys():
        issues.add("students")
    for item in report.students_needing_attention:
        allowed = alerts.get(item.student_ref)
        if not allowed:
            continue
        if (
            len(set(item.alert_keys)) != len(item.alert_keys)
            or set(item.alert_keys) != allowed.keys()
        ):
            issues.add("alerts")
        if item.severity != max(
            (a["severity"] for a in allowed.values()), key=SEVERITY.__getitem__
        ):
            issues.add("severity")
        student = students[item.student_ref]
        if not _evidence(item.evidence, student["values"]):
            issues.add("evidence")
        for statement in (item.finding, item.suggested_action):
            issues.update(
                _prose_issues(
                    statement,
                    names=names,
                    refs={item.student_ref},
                    codes=_codes(student),
                    evidence={
                        e.metric_key: student["values"][e.metric_key]
                        for e in item.evidence
                        if e.metric_key in student["values"]
                    },
                )
            )
    for statement in (report.class_summary, *report.data_caveats):
        issues.update(
            _prose_issues(
                statement,
                names=names,
                refs=set(),
                codes=codes,
                evidence=metrics["class"],
            )
        )
    for highlight in report.highlights:
        if not _evidence(highlight.evidence, metrics["class"]):
            issues.add("evidence")
        issues.update(
            _prose_issues(
                highlight.text,
                names=names,
                refs=set(),
                codes=codes,
                evidence={
                    e.metric_key: metrics["class"][e.metric_key]
                    for e in highlight.evidence
                    if e.metric_key in metrics["class"]
                },
            )
        )
    expected = {
        (item["kc_code"], item["description"], item["student_count"])
        for item in metrics["common_misconceptions"]
    }
    seen = set()
    for item in report.common_misconceptions:
        fact = (item.kc_code, item.description, item.student_count)
        if fact not in expected or fact in seen or not KC_CODE.fullmatch(item.kc_code):
            issues.add("misconception")
        seen.add(fact)
    return sorted(issues)


def fallback(source: dict, *, insufficient: bool) -> ClassReport:
    grouped = defaultdict(list)
    for alert in source["alerts"]:
        grouped[alert["student_ref"]].append(alert)
    return ClassReport(
        class_summary="Tổng hợp hoạt động học tập.",
        highlights=[],
        students_needing_attention=[
            StudentFinding(
                student_ref=ref,
                alert_keys=[a["alert_key"] for a in alerts],
                severity=max((a["severity"] for a in alerts), key=SEVERITY.__getitem__),
                finding=" · ".join(RULE_LABELS[a["rule_id"]] for a in alerts),
                evidence=[
                    Evidence(metric_key=key, value=value)
                    for key, value in {
                        k: v for a in alerts for k, v in a["metrics_used"].items()
                    }.items()
                ],
                suggested_action="Xem lại hoạt động liên quan trên Moodle và trao đổi với học sinh.",
            )
            for ref, alerts in grouped.items()
        ],
        common_misconceptions=[
            Misconception.model_validate(item)
            for item in source["metrics"]["common_misconceptions"]
        ],
        data_caveats=["Chưa đủ dữ liệu để đánh giá một số học sinh."]
        if insufficient
        else [],
    )
