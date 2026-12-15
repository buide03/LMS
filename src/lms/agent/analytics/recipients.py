"""Resolve course teachers and validate their preferences."""

from datetime import time
from math import isfinite

from lms.agent.analytics.domain import GateError
from lms.agent.analytics.models import TeacherPreferences
from lms.agent.analytics.snapshot import Teacher
from lms.agent.notify.email import valid_address
from lms.agent.notify.outbox import DeliveryPolicy


def eligible_teachers(
    teachers: list[Teacher], preferences: dict[int, TeacherPreferences]
) -> dict[int, Teacher]:
    return {
        t.userid: t
        for t in teachers
        if {"editingteacher", "teacher"}.intersection(t.roles)
        and valid_address(t.email)
        and (t.userid not in preferences or "email" in preferences[t.userid].channels)
    }


def delivery_policy(preference: TeacherPreferences | None) -> DeliveryPolicy:
    if preference is None:
        return DeliveryPolicy()
    quiet = preference.quiet_hours
    if quiet is None:
        return DeliveryPolicy(preference.max_per_day)
    try:
        start, end = map(time.fromisoformat, quiet)
        if start.tzinfo or end.tzinfo:
            raise ValueError
        return DeliveryPolicy(preference.max_per_day, (start, end))
    except (TypeError, ValueError):
        raise GateError("quiet_hours_preference") from None


def agreed_overrides(
    teacher_ids: list[int], preferences: dict[int, TeacherPreferences]
) -> dict[str, dict[str, float]]:
    """Apply thresholds backed by explicit agreement from every eligible teacher."""
    votes = []
    for teacher in teacher_ids:
        row = preferences.get(teacher)
        if not row or row.rule_overrides.get("approved") is not True:
            return {}
        override = row.rule_overrides.get("thresholds", {})
        if not isinstance(override, dict) or any(
            not isinstance(tests, dict)
            or any(
                type(value) not in (int, float) or not isfinite(value)
                for value in tests.values()
            )
            for tests in override.values()
        ):
            raise GateError("rule_preference")
        votes.append(override)
    return votes[0] if votes and all(vote == votes[0] for vote in votes) else {}
