"""Evaluate numeric YAML rules and suppress repeated alerts during cooldown."""

import operator
from datetime import datetime, timedelta
from hashlib import sha1
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, NonNegativeInt

from lms.agent.analytics.models import AlertHistory

type Severity = Literal["info", "warning", "critical"]
SEVERITY = {"info": 0, "warning": 1, "critical": 2}
OPERATORS = {"ge": operator.ge, "gt": operator.gt, "le": operator.le, "lt": operator.lt}
RULES_PATH = Path(__file__).with_name("rules.yaml")

RULE_LABELS = {
    "inactive": "Chưa ghi nhận hoạt động gần đây",
    "low_mastery_after_practice": "Mức độ nắm vững còn thấp sau khi luyện tập",
    "skipped_reading_then_failed": "Ít đọc bài trước khi làm bài chưa đạt",
    "repeated_help_same_kc": "Hỏi nhiều lần về cùng một kiến thức",
    "tutor_escalation": "Trợ giảng AI đã chuyển trường hợp cần hỗ trợ",
    "declining_trend": "Độ chính xác có xu hướng giảm",
    "stuck_with_tutor": "Vẫn còn vướng sau khi trao đổi với Trợ giảng AI",
    "persistent_misconception": "Hiểu lầm vẫn lặp lại",
    "answer_seeking": "Nhiều lượt yêu cầu đáp án khi đang làm bài",
    "tutor_flagged_attention": "Trợ giảng AI ghi nhận trường hợp cần lưu ý",
}


class RuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Condition(RuleModel):
    metric: str
    op: Literal["ge", "gt", "le", "lt"]
    threshold: FiniteFloat


class Rule(RuleModel):
    id: str
    severity: Severity
    group_by: Literal["kc", "lesson"] | None = None
    when: list[Condition] = Field(min_length=1)
    escalate: Condition | None = None


class RuleSet(RuleModel):
    min_data_points: NonNegativeInt
    cooldown_days: NonNegativeInt
    rules: list[Rule]


def load_rules(path: Path = RULES_PATH) -> RuleSet:
    return RuleSet.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def _condition(c: Condition, prefix: str, values: dict, overrides: dict):
    key = prefix + c.metric
    value = values.get(key)
    if value is None:
        return key, False
    threshold = overrides.get(c.metric, c.threshold)
    return key, OPERATORS[c.op](value, threshold)


def evaluate(course: int, metrics: dict, config: RuleSet, overrides: dict) -> dict:
    alerts, insufficient = [], []
    for userid, student in metrics["students"].items():
        values = student["values"]
        if values["data_points"] < config.min_data_points:
            insufficient.append(userid)
            continue
        for rule in config.rules:
            if rule.group_by == "kc":
                subjects = student["kcs"]
            elif rule.group_by == "lesson":
                subjects = sorted(
                    {
                        key.removeprefix("lesson.").removesuffix(".read_pct")
                        for key in values
                        if key.startswith("lesson.") and key.endswith(".read_pct")
                    }
                )
            else:
                subjects = [""]
            for subject in subjects:
                prefix = f"{rule.group_by}.{subject}." if subject else ""
                thresholds = overrides.get(rule.id, {})
                matches = [_condition(c, prefix, values, thresholds) for c in rule.when]
                if not all(match for _, match in matches):
                    continue
                keys = [key for key, _ in matches]
                severity = rule.severity
                conditions = list(rule.when)
                if rule.escalate:
                    key, escalated = _condition(rule.escalate, prefix, values, {})
                    if escalated:
                        severity = "critical"
                        if key not in keys:
                            keys.append(key)
                            conditions.append(rule.escalate)
                raw_key = f"{course}|{userid}|{rule.id}|{subject}".encode()
                alerts.append(
                    {
                        "alert_key": sha1(raw_key, usedforsecurity=False).hexdigest(),
                        "userid": userid,
                        "rule_id": rule.id,
                        "subject": subject,
                        "severity": severity,
                        "metrics_used": {key: values[key] for key in keys},
                        "directions": {
                            key: 1 if c.op in ("ge", "gt") else -1
                            for key, c in zip(keys, conditions, strict=True)
                        },
                    }
                )
    return {
        "alerts": alerts,
        "insufficient": insufficient,
        "cooldown_days": config.cooldown_days,
    }


def should_notify(
    alert: dict, history: AlertHistory | None, now: datetime, cooldown_days: int
) -> bool:
    if history is None or history.status in ("resolved", "dismissed"):
        return True
    return (
        now - history.last_notified >= timedelta(days=cooldown_days)
        or SEVERITY[alert["severity"]] > SEVERITY[history.severity]
        or any(
            alert["directions"][key] * (value - history.metrics_used[key]) > 1e-6
            for key, value in alert["metrics_used"].items()
            if key in history.metrics_used
        )
    )
