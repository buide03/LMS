"""Mirror completed agent traces to a bounded, best-effort OTLP queue."""

import hmac
import json
import logging
from atexit import register
from collections import defaultdict
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import lru_cache
from secrets import token_bytes
from threading import Lock
from uuid import UUID

from openinference.semconv.trace import (
    DocumentAttributes as Doc,
)
from openinference.semconv.trace import (
    MessageAttributes,
    MessageContentAttributes,
    OpenInferenceSpanKindValues,
)
from openinference.semconv.trace import (
    SpanAttributes as Attr,
)
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import (
    NonRecordingSpan,
    SpanContext,
    StatusCode,
    TraceFlags,
    Tracer,
    set_span_in_context,
)

from lms.core.config import get_settings
from lms.core.tracing import Span, Trace

logger = logging.getLogger(__name__)
_TUTOR_PROJECT = "lms-tutor"
_PROJECTS = {
    "tutor": _TUTOR_PROJECT,
    "tutor_eval": _TUTOR_PROJECT,
    "online_judge": _TUTOR_PROJECT,
    "analytics": "lms-analytics",
    "memory_writer": "lms-memory",
    "content": "lms-content",
    "rag_ingest": "lms-content",
    "teacher_upload": "lms-teacher-upload",
}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_LOCAL_HASH_KEY = token_bytes(32)
_TRACER_LOCK = Lock()
_TRACE_ID: ContextVar[int | None] = ContextVar("otlp_trace_id", default=None)
_ROOT_SPAN_ID: ContextVar[int | None] = ContextVar("otlp_root_span_id", default=None)
_KINDS = OpenInferenceSpanKindValues
_SPAN_KINDS = {
    "llm.call": _KINDS.LLM,
    "rag.retrieve": _KINDS.RETRIEVER,
    "rag.rerank": _KINDS.RERANKER,
    "rag.embed": _KINDS.EMBEDDING,
    **dict.fromkeys(
        ("input_guard", "output_guard", "citation_check", "leak_judge"),
        _KINDS.GUARDRAIL,
    ),
}
_LLM_FIELDS = {
    "model": Attr.LLM_MODEL_NAME,
    "provider": Attr.LLM_PROVIDER,
    "output_tokens": Attr.LLM_TOKEN_COUNT_COMPLETION,
    "cache_read_tokens": Attr.LLM_TOKEN_COUNT_PROMPT_DETAILS_CACHE_READ,
    "cache_creation_input_tokens": Attr.LLM_TOKEN_COUNT_PROMPT_DETAILS_CACHE_WRITE,
    "reasoning_tokens": Attr.LLM_TOKEN_COUNT_COMPLETION_DETAILS_REASONING,
}

type ExportPayload = tuple[str, UUID | None, dict]


class TraceIdGenerator(RandomIdGenerator):
    """Reuse the Postgres trace ID so operators can cross-reference the turn."""

    def generate_trace_id(self) -> int:
        return _TRACE_ID.get() or super().generate_trace_id()

    def generate_span_id(self) -> int:
        return _ROOT_SPAN_ID.get() or super().generate_span_id()


def _tutor_root_span_id(trace_id: UUID) -> int:
    # A later feedback request can recover the parent ID in any agent worker.
    return trace_id.int >> 64


@lru_cache(maxsize=1)
def _processor() -> BatchSpanProcessor | None:
    settings = get_settings()
    endpoint = settings.otel_exporter_otlp_traces_endpoint.strip()
    if not endpoint:
        return None
    headers = (
        {"authorization": f"Bearer {settings.phoenix_api_key.get_secret_value()}"}
        if settings.phoenix_api_key
        else None
    )
    exporter = OTLPSpanExporter(endpoint=endpoint, headers=headers, timeout=1)
    processor = BatchSpanProcessor(
        exporter,
        max_queue_size=1024,
        max_export_batch_size=128,
        schedule_delay_millis=500,
    )
    register(processor.shutdown)
    return processor


@lru_cache(maxsize=len(set(_PROJECTS.values())))
def _tracer(project: str) -> Tracer | None:
    processor = _processor()
    if processor is None:
        return None
    resource = Resource(
        {"service.name": "lms-agent", "openinference.project.name": project}
    )
    provider = TracerProvider(
        resource=resource, id_generator=TraceIdGenerator(), shutdown_on_exit=False
    )
    provider.add_span_processor(processor)
    return provider.get_tracer(__name__)


def _timestamp(value: datetime) -> int:
    delta = value - _EPOCH
    return (
        (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    ) * 1000


def _status(value: str) -> StatusCode:
    if value == "ok":
        return StatusCode.OK
    if value in ("error", "client_disconnected"):
        return StatusCode.ERROR
    return StatusCode.UNSET


def _content_value(attrs: dict, key: str, mime_key: str, value: object) -> None:
    if value is None:
        return
    attrs[key] = (
        value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    )
    attrs[mime_key] = "text/plain" if isinstance(value, str) else "application/json"


def _llm_attrs(step: Span, rounds: dict) -> dict:
    source = step.attrs
    attrs = {dest: source[key] for key, dest in _LLM_FIELDS.items() if key in source}
    prompt_tokens = source.get("total_input_tokens", source.get("input_tokens"))
    if prompt_tokens is not None:
        attrs[Attr.LLM_TOKEN_COUNT_PROMPT] = prompt_tokens
        if "output_tokens" in source:
            attrs[Attr.LLM_TOKEN_COUNT_TOTAL] = prompt_tokens + source["output_tokens"]
    if "cost_usd_est" in source:
        attrs[Attr.LLM_COST_TOTAL] = float(source["cost_usd_est"])
    if source.get("task") in ("tutor_chat", "tutor_explain"):
        payloads = rounds.get(source.get("round"), {})
        _content_value(
            attrs, Attr.INPUT_VALUE, Attr.INPUT_MIME_TYPE, payloads.get("prompt")
        )
        if step.status == "ok" and (reasoning := payloads.get("reasoning")):
            prefix = (
                f"{Attr.LLM_OUTPUT_MESSAGES}.0.{MessageAttributes.MESSAGE_CONTENTS}.0"
            )
            attrs[f"{Attr.LLM_OUTPUT_MESSAGES}.0.{MessageAttributes.MESSAGE_ROLE}"] = (
                "assistant"
            )
            attrs[f"{prefix}.{MessageContentAttributes.MESSAGE_CONTENT_TYPE}"] = (
                "reasoning"
            )
            attrs[f"{prefix}.{MessageContentAttributes.MESSAGE_CONTENT_TEXT}"] = (
                reasoning
            )
    return attrs


def _document_attrs(step: Span, payloads: list[dict]) -> dict:
    approved = {item.get("chunk_id"): item for item in payloads}
    attrs = {}
    for index, returned in enumerate(step.attrs.get("returned", ())):
        chunk_id = returned.get("chunk_id")
        if chunk_id is None or chunk_id not in approved:
            continue
        doc = approved[chunk_id]
        prefix = f"{Attr.RETRIEVAL_DOCUMENTS}.{index}"
        attrs[f"{prefix}.{Doc.DOCUMENT_ID}"] = str(doc["chunk_id"])
        if "score" in doc:
            attrs[f"{prefix}.{Doc.DOCUMENT_SCORE}"] = doc["score"]
        if doc.get("anchor"):
            attrs[f"{prefix}.{Doc.DOCUMENT_METADATA}"] = json.dumps(
                {"anchor": doc["anchor"]}, ensure_ascii=False
            )
        if "excerpt" in doc:
            attrs[f"{prefix}.{Doc.DOCUMENT_CONTENT}"] = doc["excerpt"]
    return attrs


def _emit(tracer: Tracer, trace: Trace, payloads: Iterable[ExportPayload]) -> None:
    root_attrs = {
        Attr.OPENINFERENCE_SPAN_KIND: _KINDS.AGENT.value,
        "lms.status": trace.status,
    }
    if session_id := trace.fields.get("session_id"):
        root_attrs[Attr.SESSION_ID] = session_id
    if (userid := trace.fields.get("userid")) is not None:
        secret = get_settings().aitutor_jwt_secret
        key = secret.get_secret_value().encode() if secret else _LOCAL_HASH_KEY
        root_attrs[Attr.USER_ID] = hmac.digest(
            key, f"lms-otlp-user:{userid}".encode(), "sha256"
        ).hex()

    rounds: dict[int, dict] = defaultdict(dict)
    tool_io = {}
    documents: dict[UUID | None, list[dict]] = defaultdict(list)
    for kind, span_id, payload in payloads:
        if payload.get("withheld"):
            continue
        if kind == "input":
            _content_value(
                root_attrs,
                Attr.INPUT_VALUE,
                Attr.INPUT_MIME_TYPE,
                payload.get("text", payload.get("preview")),
            )
        elif kind == "answer":
            _content_value(
                root_attrs,
                Attr.OUTPUT_VALUE,
                Attr.OUTPUT_MIME_TYPE,
                payload.get("text", payload.get("preview")),
            )
        elif kind == "tool_io" and span_id is not None:
            tool_io[span_id] = payload
        elif kind == "retrieval":
            documents[span_id].append(payload)
        elif kind in ("prompt", "reasoning") and "round" in payload:
            rounds[payload["round"]][kind] = (
                payload if kind == "prompt" else payload.get("text")
            )

    token = _TRACE_ID.set(trace.trace_id.int)
    root_token = _ROOT_SPAN_ID.set(
        _tutor_root_span_id(trace.trace_id) if trace.agent == "tutor" else None
    )
    try:
        root = tracer.start_span(
            trace.agent,
            context=Context(),
            attributes=root_attrs,
            start_time=_timestamp(trace.started_at),
        )
    finally:
        _ROOT_SPAN_ID.reset(root_token)
        _TRACE_ID.reset(token)
    root.set_status(_status(trace.status))
    assert trace.ended_at is not None
    root.end(end_time=_timestamp(trace.ended_at))
    trace._otlp_root_context = root.get_span_context()
    parents = {None: set_span_in_context(root, Context())}
    for step in trace.spans:
        attrs = {"lms.status": step.status}
        kind = _SPAN_KINDS.get(step.name, _KINDS.CHAIN)
        if step.name.startswith("tool."):
            kind = _KINDS.TOOL
            attrs[Attr.TOOL_NAME] = step.name.removeprefix("tool.")
            payload = tool_io.get(step.span_id, {})
            _content_value(
                attrs, Attr.INPUT_VALUE, Attr.INPUT_MIME_TYPE, payload.get("input")
            )
            _content_value(
                attrs, Attr.OUTPUT_VALUE, Attr.OUTPUT_MIME_TYPE, payload.get("output")
            )
        elif kind == _KINDS.LLM:
            attrs.update(_llm_attrs(step, rounds))
        elif kind == _KINDS.RETRIEVER:
            attrs.update(_document_attrs(step, documents.get(step.parent_span_id, [])))
        if step.name.startswith("content.") or step.name == "rag.ingest":
            attrs.update(
                (f"lms.{key}", value)
                for key, value in step.attrs.items()
                if type(value) is int
            )
        attrs[Attr.OPENINFERENCE_SPAN_KIND] = kind.value
        start = _timestamp(step.started_at)
        child = tracer.start_span(
            step.name,
            context=parents[step.parent_span_id],
            attributes=attrs,
            start_time=start,
        )
        parents[step.span_id] = set_span_in_context(child, Context())
        child.set_status(_status(step.status))
        child.end(end_time=start + step.duration_ms * 1_000_000)


def export_trace(
    trace: Trace, content: Callable[[], Iterable[ExportPayload]] | None = None
) -> None:
    """Queue public span metadata and optional, already sanitized Phase A content."""
    if not trace.collect_spans or trace.ended_at is None:
        return
    try:
        with _TRACER_LOCK:
            tracer = _tracer(_PROJECTS.get(trace.agent, _TUTOR_PROJECT))
        if tracer is None:
            return
        with trace._lock:
            if trace._otlp_enqueued:
                return
            trace._otlp_enqueued = True
        _emit(tracer, trace, content() if content else ())
    except Exception as exc:  # noqa: BLE001 - OTLP is best effort, including SDK setup.
        logger.warning("trace_otlp_queue_failed type=%s", type(exc).__name__)


def export_evaluator(
    trace: Trace,
    started_at: datetime,
    *,
    score_1_5: int,
    passed: bool,
    leaks_answer: bool,
) -> None:
    """Queue the verdict metadata as a child of the already exported Tutor root."""
    parent = trace._otlp_root_context
    if parent is not None:
        _export_evaluator(
            parent,
            started_at,
            "tutor.online_judge",
            {
                "lms.judge.score_1_5": score_1_5,
                "lms.judge.passed": passed,
                "lms.judge.leaks_answer": leaks_answer,
            },
        )


def export_student_feedback(trace_id: UUID, rating: str, started_at: datetime) -> None:
    """Queue the rating as a child of the Tutor root, without student content."""
    parent = SpanContext(
        trace_id=trace_id.int,
        span_id=_tutor_root_span_id(trace_id),
        is_remote=True,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )
    _export_evaluator(
        parent, started_at, "student_feedback", {"lms.feedback.label": rating}
    )


def _export_evaluator(
    parent: SpanContext, started_at: datetime, name: str, attributes: dict
) -> None:
    try:
        with _TRACER_LOCK:
            tracer = _tracer(_TUTOR_PROJECT)
        if tracer is None:
            return
        evaluator = tracer.start_span(
            name,
            context=set_span_in_context(NonRecordingSpan(parent), Context()),
            attributes={
                Attr.OPENINFERENCE_SPAN_KIND: _KINDS.EVALUATOR.value,
                **attributes,
            },
            start_time=_timestamp(started_at),
        )
        evaluator.set_status(StatusCode.OK)
        evaluator.end()
    except Exception as exc:  # noqa: BLE001 - The database write is already committed.
        logger.warning("tutor_evaluator_otlp_queue_failed type=%s", type(exc).__name__)
