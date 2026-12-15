"""Shared run types, time boundaries, and content-free gate errors."""

from datetime import datetime, time
from enum import StrEnum
from zoneinfo import ZoneInfo

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")


class RunType(StrEnum):
    DAILY = "daily_digest"
    WEEKLY = "weekly_report"
    STUDENT = "student_digest"


class Mode(StrEnum):
    SHADOW = "shadow"
    LIVE = "live"


class GateError(Exception):
    """The reason is a static code safe to put in status and admin email."""


class Deferred(Exception):
    """The outbox will be ready for another delivery pass later."""


STEPS = (
    "acquire_lock",
    "snapshot_data",
    "validate_data_quality",
    "compute_metrics",
    "apply_rules",
    "dedupe_with_memory",
    "resolve_recipients",
    "generate_report",
    "validate_grounding",
    "render",
    "approve",
    "enqueue_outbox",
    "deliver",
    "record",
)


def midnight(day):
    return datetime.combine(day, time.min, VIETNAM)
