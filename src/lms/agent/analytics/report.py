"""Build anonymized inputs and request a strict ClassReport."""

import json
from collections import defaultdict
from html import escape
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, FiniteFloat, StrictInt

from lms.agent.analytics.privacy import KC_CODE, safe_text
from lms.agent.analytics.rules import Severity
from lms.core import llm
from lms.core.llm.errors import LLMTruncated
from lms.core.llm.types import Message, TextPart


class ReportModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Evidence(ReportModel):
    metric_key: str
    value: FiniteFloat


class Highlight(ReportModel):
    text: str
    evidence: list[Evidence]


class StudentFinding(ReportModel):
    student_ref: str
    alert_keys: list[str]
    severity: Severity
    finding: str
    evidence: list[Evidence]
    suggested_action: str


class Misconception(ReportModel):
    kc_code: str
    description: str
    student_count: StrictInt


class ClassReport(ReportModel):
    class_summary: str
    highlights: list[Highlight]
    students_needing_attention: list[StudentFinding]
    common_misconceptions: list[Misconception]
    data_caveats: list[str]


type GroundingIssue = Literal[
    "students",
    "alerts",
    "evidence",
    "severity",
    "misconception",
    "text",
    "kc",
    "number",
]

_PROMPT = Path(__file__).with_name("report_prompt.md")


def report_input(
    metrics: dict, alerts: list[dict], refs: dict[str, str], names: list[str]
) -> dict:
    """Project only the documented measurements, with local aliases for people and alerts."""
    students = {}
    descriptions = defaultdict(set)
    affected = defaultdict(set)
    for userid, item in metrics["students"].items():
        ref = refs[userid]
        details = item["detail"]
        misconceptions = [
            {"kc_code": m["kc_code"], "description": m["description"]}
            for m in details["open_misconceptions"]
            if KC_CODE.fullmatch(m["kc_code"])
            and safe_text(m["kc_code"], names)
            and safe_text(m["description"], names)
        ]
        for item_ in misconceptions:
            descriptions[item_["kc_code"]].add(item_["description"])
            affected[item_["kc_code"]].add(ref)
        students[ref] = {
            "values": {k: v for k, v in item["values"].items() if v is not None},
            "tutor_top_kcs": details["tutor_top_kcs"],
            "tutor_not_yet_kcs": details["tutor_not_yet_kcs"],
            "tutor_needs_attention": details["tutor_needs_attention"],
            "open_misconceptions": misconceptions,
            "topics": [
                {
                    "kc_code": t["kc_code"],
                    "understanding": t["understanding"],
                    "asked_about": t["asked_about"]
                    if (
                        t["asked_about"]
                        and safe_text(t["asked_about"], names, limit=120)
                    )
                    else None,
                }
                for t in details["topics"]
            ],
        }
    return {
        "metrics": {
            "class": metrics["class"],
            "students": students,
            "common_misconceptions": [
                {
                    "kc_code": kc,
                    "description": description,
                    "student_count": len(affected[kc]),
                }
                for kc in sorted(affected)
                for description in sorted(descriptions[kc])
            ],
        },
        "alerts": [
            {
                "alert_key": f"A{index:03d}",
                "student_ref": refs[a["userid"]],
                "rule_id": a["rule_id"],
                "severity": a["severity"],
                "metrics_used": a["metrics_used"],
            }
            for index, a in enumerate(alerts, 1)
        ],
    }


def generate(
    source: dict, *, run_id: str, issues: list[GroundingIssue] | None = None
) -> ClassReport:
    data = "\n".join(
        f"<{key}>{escape(json.dumps(value, ensure_ascii=False, allow_nan=False), quote=False)}</{key}>"
        for key, value in source.items()
    )
    if issues:
        data += "\n<grounding_errors>" + ", ".join(issues) + "</grounding_errors>"
    request = {
        "system": [TextPart(text=_PROMPT.read_text(encoding="utf-8"), cache=True)],
        "messages": [Message(role="user", parts=[TextPart(text=data)])],
        "output_model": ClassReport,
        "ref": run_id,
    }
    try:
        return llm.parse("analytics_report", max_tokens=4096, **request)
    except LLMTruncated:
        return llm.parse("analytics_report", max_tokens=8192, **request)
