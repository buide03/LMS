import hmac
import json
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from lms.agent.tutor.audit import TurnAudit
from lms.core.config import Settings
from lms.core.tracing import otlp, span, start_trace, trace_context


@pytest.fixture
def collector(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider(
        id_generator=otlp.TraceIdGenerator(), shutdown_on_exit=False
    )
    provider.add_span_processor(BatchSpanProcessor(exporter))
    monkeypatch.setattr(otlp, "_tracer", lambda project: provider.get_tracer(__name__))
    monkeypatch.setattr(
        otlp,
        "get_settings",
        lambda: Settings(_env_file=None, aitutor_jwt_secret="test-secret"),
    )

    def spans():
        assert provider.force_flush()
        finished = exporter.get_finished_spans()
        by_name = {item.name: item for item in finished}
        assert len(by_name) == len(finished)
        return by_name

    try:
        yield spans
    finally:
        provider.shutdown()


def export_turn(*, capture=True, protected=False, large_answer=False):
    private = "student&#64;example.invalid"
    with trace_context():
        trace = start_trace("tutor")
        audit = TurnAudit(None, "", trace, capture_content=capture)
        trace.fields.update(userid=42, session_id="8" * 64)
        audit.protect_content = protected
        audit.chat("user", f"Question {private}", [])
        with span("auth") as auth:
            auth.status = "skipped"
        audit.payload("prompt", {"round": 1, "messages": [{"text": [private]}]})
        audit.payload("reasoning", {"round": 1, "text": f"Summary {private}"})
        with (
            span("input_guard"),
            span(
                "llm.call",
                task="tutor_chat",
                round=1,
                provider="anthropic",
                model="demo-model",
                input_tokens=7,
                total_input_tokens=10,
                output_tokens=3,
                cache_read_tokens=3,
                cache_creation_input_tokens=2,
                reasoning_tokens=1,
                cost_usd_est="0.00012",
            ),
        ):
            pass
        with span("tool.search_course_knowledge") as tool:
            with (
                span("rag.retrieve", returned=[{"chunk_id": 81}, {"chunk_id": 82}]),
                span("rag.rerank"),
            ):
                pass
            audit.payload(
                "retrieval",
                {"chunk_id": 81, "score": 0.8, "anchor": "unit-1", "excerpt": private},
            )
            audit.payload("retrieval", {"chunk_id": 82})
            audit.payload(
                "tool_io", {"input": {"query": private}, "output": {"text": private}}
            )
            tool.status = "error"
        with span("output_guard"):
            with span("citation_check"):
                pass
            with span("leak_judge"):
                pass
        answer = f"Reply {private}"
        if large_answer:
            # Separate the padding from the email so redaction preserves it.
            answer += " " + "é" * 40_000 + " end of answer"
        audit.chat("assistant", answer, [])
        trace.finish()
        audit.export_trace()
        audit.export_trace()
    return trace


def test_openinference_attributes_and_trace_tree(collector):
    trace = export_turn()
    spans = collector()
    assert {
        name: item.attributes["openinference.span.kind"] for name, item in spans.items()
    } == {
        "tutor": "AGENT",
        "auth": "CHAIN",
        "llm.call": "LLM",
        "tool.search_course_knowledge": "TOOL",
        "rag.retrieve": "RETRIEVER",
        "rag.rerank": "RERANKER",
        "input_guard": "GUARDRAIL",
        "output_guard": "GUARDRAIL",
        "citation_check": "GUARDRAIL",
        "leak_judge": "GUARDRAIL",
    }
    root = spans["tutor"]
    llm = spans["llm.call"]
    tool = spans["tool.search_course_knowledge"]
    retrieval = spans["rag.retrieve"]
    assert root.parent is None
    assert root.context.trace_id == trace.trace_id.int
    assert tool.parent == root.context
    assert retrieval.parent == tool.context
    assert spans["rag.rerank"].parent == retrieval.context
    assert llm.parent == spans["input_guard"].context
    assert all(
        root.start_time <= item.start_time <= item.end_time for item in spans.values()
    )
    assert tool.status.status_code == StatusCode.ERROR
    assert spans["auth"].status.status_code == StatusCode.UNSET
    assert tool.attributes["tool.name"] == "search_course_knowledge"
    assert root.attributes["session.id"] == "8" * 64
    assert root.attributes["output.value"] == "Reply [đã ẩn email]"
    assert root.attributes["output.mime_type"] == "text/plain"
    assert (
        root.attributes["user.id"]
        == hmac.digest(b"test-secret", b"lms-otlp-user:42", "sha256").hex()
    )
    assert "userid" not in root.attributes
    assert llm.attributes["llm.provider"] == "anthropic"
    assert llm.attributes["llm.model_name"] == "demo-model"
    assert llm.attributes["llm.token_count.prompt"] == 10
    assert llm.attributes["llm.token_count.completion"] == 3
    assert llm.attributes["llm.token_count.total"] == 13
    assert llm.attributes["llm.token_count.prompt_details.cache_read"] == 3
    assert llm.attributes["llm.token_count.prompt_details.cache_write"] == 2
    assert llm.attributes["llm.token_count.completion_details.reasoning"] == 1
    assert llm.attributes["llm.cost.total"] == 0.00012
    assert retrieval.attributes["retrieval.documents.0.document.id"] == "81"
    assert retrieval.attributes["retrieval.documents.0.document.score"] == 0.8
    assert json.loads(
        retrieval.attributes["retrieval.documents.0.document.metadata"]
    ) == {"anchor": "unit-1"}
    assert retrieval.attributes["retrieval.documents.1.document.id"] == "82"
    assert {
        key for key in retrieval.attributes if key.startswith("retrieval.documents.1.")
    } == {"retrieval.documents.1.document.id"}


def test_captured_content_is_redacted_and_bounded(collector):
    trace = export_turn(large_answer=True)
    spans = collector()
    assert spans["tutor"].attributes["input.value"].startswith("Question ")
    assert trace.truncated is True
    answer = spans["tutor"].attributes["output.value"]
    assert spans["tutor"].attributes["output.mime_type"] == "text/plain"
    assert answer.startswith('{"text": "Reply [đã ẩn email] é')
    assert len(answer.encode()) < 32 * 1024
    assert "end of answer" not in answer
    llm = spans["llm.call"].attributes
    assert llm[
        "llm.output_messages.0.message.contents.0.message_content.text"
    ].startswith("Summary ")
    assert llm["input.mime_type"] == "application/json"
    assert (
        spans["tool.search_course_knowledge"].attributes["output.mime_type"]
        == "application/json"
    )
    attrs = str([dict(item.attributes) for item in spans.values()])
    assert "example.invalid" not in attrs
    assert "&#64;" not in attrs


def test_student_feedback_uses_exported_parent_and_only_rating_metadata(collector):
    trace = export_turn()
    otlp.export_student_feedback(trace.trace_id, "down", datetime.now(UTC))
    spans = collector()
    root = spans["tutor"]
    feedback = spans["student_feedback"]
    assert feedback.context.trace_id == root.context.trace_id == trace.trace_id.int
    assert feedback.parent.span_id == root.context.span_id
    assert feedback.attributes == {
        "openinference.span.kind": "EVALUATOR",
        "lms.feedback.label": "down",
    }


@pytest.mark.parametrize(("capture", "protected"), [(False, False), (True, True)])
def test_capture_disabled_or_protected_omits_all_content(collector, capture, protected):
    export_turn(capture=capture, protected=protected)
    spans = collector()
    for item in spans.values():
        assert not any(
            key.startswith(
                ("input.", "output.", "llm.output_messages", "retrieval.documents")
            )
            for key in item.attributes
        )
    assert spans["llm.call"].attributes["llm.token_count.total"] == 13


def test_exporter_is_disabled_without_endpoint(monkeypatch):
    exporter = Mock()
    monkeypatch.setattr(otlp, "OTLPSpanExporter", exporter)
    monkeypatch.setattr(
        otlp,
        "get_settings",
        lambda: Settings(_env_file=None, otel_exporter_otlp_traces_endpoint=""),
    )
    otlp._tracer.cache_clear()
    otlp._processor.cache_clear()
    try:
        trace = export_turn()
        assert not trace._otlp_enqueued
        exporter.assert_not_called()
    finally:
        otlp._tracer.cache_clear()
        otlp._processor.cache_clear()


def test_exporter_receives_phoenix_credentials_and_short_timeout(monkeypatch):
    settings = Settings(
        _env_file=None,
        otel_exporter_otlp_traces_endpoint="http://phoenix:6006/v1/traces",
        phoenix_api_key="synthetic",
    )
    exporter = Mock()
    batch = Mock()
    provider = Mock()
    monkeypatch.setattr(otlp, "get_settings", lambda: settings)
    monkeypatch.setattr(otlp, "OTLPSpanExporter", exporter)
    monkeypatch.setattr(otlp, "BatchSpanProcessor", batch)
    monkeypatch.setattr(otlp, "TracerProvider", provider)
    monkeypatch.setattr(otlp, "register", Mock())
    otlp._tracer.cache_clear()
    otlp._processor.cache_clear()
    try:
        assert (
            otlp._tracer("lms-tutor") is provider.return_value.get_tracer.return_value
        )
        exporter.assert_called_once_with(
            endpoint=settings.otel_exporter_otlp_traces_endpoint,
            headers={"authorization": "Bearer synthetic"},
            timeout=1,
        )
        provider.return_value.add_span_processor.assert_called_once_with(
            batch.return_value
        )
    finally:
        otlp._tracer.cache_clear()
        otlp._processor.cache_clear()


def test_phoenix_projects_share_one_exporter(monkeypatch):
    exporter = InMemorySpanExporter()
    processor = BatchSpanProcessor(exporter, schedule_delay_millis=500)
    make_exporter = Mock(return_value=exporter)
    make_processor = Mock(return_value=processor)
    monkeypatch.setattr(otlp, "OTLPSpanExporter", make_exporter)
    monkeypatch.setattr(otlp, "BatchSpanProcessor", make_processor)
    monkeypatch.setattr(otlp, "register", Mock())
    monkeypatch.setattr(
        otlp,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            otel_exporter_otlp_traces_endpoint="http://phoenix:6006/v1/traces",
        ),
    )
    expected = {
        "tutor": "lms-tutor",
        "tutor_eval": "lms-tutor",
        "online_judge": "lms-tutor",
        "analytics": "lms-analytics",
        "memory_writer": "lms-memory",
        "content": "lms-content",
        "rag_ingest": "lms-content",
        "teacher_upload": "lms-teacher-upload",
    }
    otlp._tracer.cache_clear()
    otlp._processor.cache_clear()
    try:
        for agent in expected:
            with trace_context():
                trace = start_trace(agent)
                trace.finish()
                otlp.export_trace(trace)
        assert processor.force_flush()
        assert {
            item.name: item.resource.attributes["openinference.project.name"]
            for item in exporter.get_finished_spans()
        } == expected
        make_exporter.assert_called_once()
        make_processor.assert_called_once()
        assert otlp._tracer.cache_info().currsize == 5
    finally:
        processor.shutdown()
        otlp._tracer.cache_clear()
        otlp._processor.cache_clear()
