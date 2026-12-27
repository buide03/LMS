"""Collect bounded, content-free turn telemetry in the current execution context."""

import json
import math
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from random import random
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from opentelemetry.trace import SpanContext

MAX_SPANS = 200
MAX_ATTR_BYTES = 8192
STATUSES = (
    "ok",
    "refused",
    "fallback",
    "blocked",
    "error",
    "client_disconnected",
    "warming_up",
)
_ATTRS = {
    "auth": "ok reason_code",
    "quota": "ok reason_code",
    "input_guard": "category intent pii_redacted llm_used",
    "context_build": "lesson_pack_found sections profile_tokens cached_prefix",
    "llm.call": "task provider model effort round stop_reason input_tokens output_tokens "
    "total_input_tokens cache_read_tokens cache_creation_input_tokens "
    "cache_creation_long_ttl_input_tokens reasoning_tokens cost_usd_est llm_usage_id",
    "rag.retrieve": "scope source_types top_k vector_candidates fts_candidates "
    "excluded_answer_bearing excluded_scope deduplicated returned",
    **dict.fromkeys(
        ("rag.embed", "rag.vector", "rag.fts", "rag.rrf", "rag.rerank"),
        "n_in n_out model_loaded",
    ),
    "moodle.ws": "function http_status error_code",
    "output_guard": "checks result regenerated",
    "leak_judge": "verdict fail_closed",
    "citation_check": "refs_proposed refs_valid refs_removed",
    "stream": "ttfb_ms deltas heartbeats client_disconnected",
    "memory.write": "type kc_code accepted reject_reason",
    "teacher_upload.read_file": "",
    "teacher_upload.decode_file": "",
    "teacher_upload.extract_questions": "",
    "teacher_upload.validate": "",
    **dict.fromkeys(
        ("content.ocr", "content.structure", "content.kc", "content.questions"),
        "skipped_cached batch_errors",
    ),
    "content.batch": "requests succeeded errored skipped_cached custom_id_count",
    "rag.ingest": "lessons inserted updated skipped deleted embed_ms",
    "analytics.acquire_lock": "step_no",
    "analytics.snapshot_data": "step_no",
    "analytics.validate_data_quality": "step_no",
    "analytics.compute_metrics": "step_no",
    "analytics.apply_rules": "step_no",
    "analytics.dedupe_with_memory": "step_no",
    "analytics.resolve_recipients": "step_no",
    "analytics.generate_report": "step_no",
    "analytics.validate_grounding": "step_no",
    "analytics.render": "step_no",
    "analytics.approve": "step_no",
    "analytics.enqueue_outbox": "step_no",
    "analytics.deliver": "step_no",
    "analytics.record": "step_no",
}
_TOOLS = frozenset(
    {
        "search_course_knowledge",
        "get_lesson_section",
        "find_lesson_refs_for_kc",
        "get_attempt_detail",
        "get_practice_problem",
        "get_student_mastery",
        "recall_student_memory",
        "save_student_memory",
        "resolve_misconception",
        "escalate_to_teacher",
        "unknown",
    }
)
_RETURNED_KEYS = ("chunk_id", "lesson_id", "anchor", "source_type", "rerank_score")
_LIST_KEYS = {"checks", "source_types"}
_IDENTIFIER = re.compile(r"[\w./:#-]{1,160}", re.ASCII)


def _scalar(value: object) -> bool:
    if isinstance(value, str):
        return value == "" or _IDENTIFIER.fullmatch(value) is not None
    if isinstance(value, float):
        return math.isfinite(value)
    return type(value) in (int, bool)


def elapsed_ms(start: float) -> int:
    return round((monotonic() - start) * 1000)


@dataclass
class Trace:
    agent: str
    fields: dict = field(default_factory=dict)
    trace_id: UUID = field(default_factory=uuid4, kw_only=True)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC), init=False)
    started: float = field(default_factory=monotonic, init=False)
    ended_at: datetime | None = field(default=None, init=False)
    status: str = "ok"
    error_type: str | None = None
    ttfb_ms: int | None = None
    llm_rounds: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd_est: Decimal = Decimal(0)
    kc_codes: set[str] = field(default_factory=set)
    answer_seeking_blocked: bool = False
    truncated: bool = False
    collect_spans: bool = True
    spans: list["Span"] = field(default_factory=list, init=False)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)
    _otlp_enqueued: bool = field(default=False, init=False, repr=False)
    _otlp_root_context: "SpanContext | None" = field(
        default=None, init=False, repr=False
    )

    def add_kcs(self, codes: Iterable[str]) -> None:
        self.kc_codes.update(
            code for code in codes if code and _IDENTIFIER.fullmatch(code)
        )

    def record_usage(
        self,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int,
        cost: Decimal,
    ) -> None:
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
            self.cache_read_tokens += cache_read_tokens
            self.cost_usd_est += cost

    def finish(self) -> None:
        if self.ended_at is None:
            self.fields["duration_ms"] = elapsed_ms(self.started)
            self.ended_at = datetime.now(UTC)

    def record_llm_round(self) -> None:
        with self._lock:
            self.llm_rounds += 1

    def fail(self, exc: BaseException, *, status: str = "error") -> None:
        self.status = status
        self.error_type = type(exc).__name__


@dataclass
class Span:
    trace: Trace
    name: str
    parent_span_id: UUID | None
    span_id: UUID = field(default_factory=uuid4, init=False)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC), init=False)
    duration_ms: int = 0
    status: str = "ok"
    error_type: str | None = None
    attrs: dict = field(default_factory=dict, init=False)
    attrs_dropped: int = 0

    def set(self, **attrs: object) -> None:
        allowed = (
            "ok error_code is_error"
            if self.name.startswith("tool.")
            else _ATTRS[self.name]
        ).split()
        for key, value in attrs.items():
            if key not in allowed:
                self.attrs_dropped += 1
                continue
            if value is None:
                continue
            if key == "returned" and isinstance(value, list):
                cleaned = []
                if len(value) > 8:
                    self.trace.truncated = True
                for item in value[:8]:
                    if not isinstance(item, dict):
                        self.attrs_dropped += 1
                        continue
                    metadata = {
                        k: item[k]
                        for k in _RETURNED_KEYS
                        if k in item and _scalar(item[k])
                    }
                    self.attrs_dropped += len(item) - len(metadata)
                    cleaned.append(metadata)
                value = cleaned
            elif key in _LIST_KEYS and isinstance(value, list):
                cleaned = [
                    item for item in value if isinstance(item, str) and _scalar(item)
                ]
                self.attrs_dropped += len(value) - len(cleaned)
                value = cleaned
            elif key in _LIST_KEYS or key == "returned" or not _scalar(value):
                self.attrs_dropped += 1
                continue
            candidate = {**self.attrs, key: value}
            if len(json.dumps(candidate).encode("utf-8")) > MAX_ATTR_BYTES:
                self.attrs_dropped += 1
                self.trace.truncated = True
            else:
                self.attrs = candidate


_trace: ContextVar[Trace | None] = ContextVar("agent_trace", default=None)
_parent: ContextVar[Span | None] = ContextVar("agent_span", default=None)
llm_round: ContextVar[int | None] = ContextVar("llm_round", default=None)


def current_trace() -> Trace | None:
    return _trace.get()


def current_span() -> Span | None:
    return _parent.get()


def current_trace_id() -> UUID | None:
    trace = current_trace()
    return trace.trace_id if trace else None


def start_trace(agent: str, **fields: object) -> Trace:
    trace = Trace(agent, fields)
    _trace.set(trace)
    _parent.set(None)
    return trace


def sample_trace(
    agent: str, *, enabled: bool, sample_rate: float, **fields: object
) -> Trace | None:
    if enabled and (sample_rate >= 1 or random() < sample_rate):
        return start_trace(agent, **fields)
    return None


@contextmanager
def trace_context(trace: Trace | None = None) -> Iterator[None]:
    """Bind a trace to a response or isolate a new turn and restore its caller."""
    token = _trace.set(trace)
    parent = _parent.set(None)
    try:
        yield
    finally:
        _parent.reset(parent)
        _trace.reset(token)


class span:
    """A timed scope that supports both `with` and `async with`."""

    def __init__(self, name: str, **attrs: object) -> None:
        self.name = name
        self.attrs = attrs
        self.item: Span | None = None

    def __enter__(self) -> Span | None:
        trace = current_trace()
        if trace is None or not trace.collect_spans:
            return None
        if self.name not in _ATTRS and not (
            self.name.startswith("tool.") and self.name[5:] in _TOOLS
        ):
            return None
        self.started = monotonic()
        parent = current_span()
        with trace._lock:
            if len(trace.spans) >= MAX_SPANS:
                trace.truncated = True
                return None
            item = self.item = Span(
                trace, self.name, parent.span_id if parent else None
            )
            trace.spans.append(item)
        item.set(**self.attrs)
        self.token = _parent.set(item)
        return item

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.item is not None:
            _parent.reset(self.token)
            self.item.duration_ms = elapsed_ms(self.started)
            if exc_type is not None:
                self.item.status = "error"
                self.item.error_type = exc_type.__name__

    async def __aenter__(self) -> Span | None:
        return self.__enter__()

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        self.__exit__(exc_type, exc, traceback)
