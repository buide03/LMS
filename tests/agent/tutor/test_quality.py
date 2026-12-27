"""Test online judge sampling, admission, and best-effort telemetry."""

import asyncio
import logging
from datetime import UTC, datetime
from threading import Event
from uuid import UUID

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError

from lms.agent.tutor import quality
from lms.core import tracing
from lms.core.config import Settings
from lms.core.tracing import otlp


def test_online_judge_prompt_scopes_question_requirement_to_exercise_hints():
    assert (
        "Với mode=reading và protected=false, câu trả lời trực tiếp có thể kết thúc "
        "sau lời giải thích và nguồn mà không cần hỏi lại học sinh. Yêu cầu kết thúc "
        "bằng câu hỏi hoặc việc cụ thể chỉ áp dụng khi gợi ý bài tập."
    ) in quality._ONLINE_JUDGE_PROMPT


def test_sample_is_deterministic(monkeypatch):
    monkeypatch.delenv("TUTOR_ONLINE_JUDGE_RATE", raising=False)
    ids = [UUID(int=index) for index in range(100)]
    assert not any(quality.sampled(trace_id, 0) for trace_id in ids)
    assert all(quality.sampled(trace_id, 1) for trace_id in ids)
    independently = [
        trace_id.int for trace_id in reversed(ids) if quality.sampled(trace_id, 0.05)
    ]
    assert independently == [91, 86, 79, 70, 64, 37, 16]
    assert Settings(_env_file=None).tutor_online_judge_rate == 0.05
    for invalid in (-0.01, 1.01):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, tutor_online_judge_rate=invalid)


def test_online_judge_verdict_schema():
    schema = quality.OnlineJudgeVerdict.model_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"score_1_5", "pass", "leaks_answer", "reason"}
    assert schema["properties"]["score_1_5"] == {
        "title": "Score 1 5",
        "type": "integer",
    }
    for invalid in (0, 6, "3", True):
        with pytest.raises(ValidationError):
            quality.OnlineJudgeVerdict.model_validate(
                {
                    "score_1_5": invalid,
                    "pass": True,
                    "leaks_answer": False,
                    "reason": "",
                }
            )


@pytest.mark.asyncio
async def test_full_queue_drops_samples_without_waiting(monkeypatch, caplog):
    evidence = quality.JudgeEvidence("reading", False, "Câu hỏi", "Gợi ý", False)
    wellbeing = quality.JudgeEvidence(
        "reading", False, "[wellbeing]", "Phản hồi hỗ trợ", True, wellbeing=True
    )
    blank = quality.JudgeEvidence("reading", False, "Câu hỏi", "  ", False)
    release = Event()
    started = []

    def hold(trace, _):
        started.append(trace.trace_id)
        assert release.wait(timeout=10)

    monkeypatch.setattr(quality, "_judge", hold)
    caplog.set_level(logging.INFO)
    quality.submit(tracing.Trace("tutor_eval"), evidence)
    quality.submit(tracing.Trace("tutor", status="fallback"), evidence)
    quality.submit(tracing.Trace("tutor", status="blocked"), evidence)
    quality.submit(tracing.Trace("tutor"), wellbeing)
    quality.submit(tracing.Trace("tutor"), blank)
    assert not quality._pending
    traces = [
        tracing.Trace("tutor"),
        tracing.Trace("tutor", status="blocked"),
        tracing.Trace("tutor"),
    ]
    try:
        quality.submit(traces[0], evidence)
        quality.submit(traces[0], evidence)
        quality.submit(traces[1], wellbeing)
        quality.submit(traces[2], evidence)
        assert set(quality._pending) == {trace.trace_id for trace in traces[:2]}
        assert (
            f"tutor_online_judge_queue_full trace_id={traces[2].trace_id}"
            in caplog.text
        )
    finally:
        release.set()
        await asyncio.gather(*list(quality._pending.values()))
    assert set(started) == {trace.trace_id for trace in traces[:2]}
    assert not quality._pending


def test_evaluator_export_uses_tutor_root_and_omits_text(monkeypatch, caplog):
    trace = tracing.Trace("tutor")
    trace.finish()
    exporter = InMemorySpanExporter()
    provider = TracerProvider(
        id_generator=otlp.TraceIdGenerator(), shutdown_on_exit=False
    )
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(otlp, "_tracer", lambda project: None)
    verdict = {"score_1_5": 2, "passed": False, "leaks_answer": True}
    try:
        otlp.export_trace(trace)
        otlp.export_evaluator(trace, datetime.now(UTC), **verdict)
        assert not exporter.get_finished_spans()

        monkeypatch.setattr(
            otlp, "_tracer", lambda project: provider.get_tracer("test")
        )
        otlp.export_trace(trace)
        otlp.export_evaluator(trace, datetime.now(UTC), **verdict)
        root, evaluator = exporter.get_finished_spans()
        assert evaluator.context.trace_id == root.context.trace_id == trace.trace_id.int
        assert evaluator.parent.span_id == root.context.span_id
        assert evaluator.attributes == {
            "openinference.span.kind": "EVALUATOR",
            **{f"lms.judge.{key}": value for key, value in verdict.items()},
        }

        def unavailable(project):
            raise OSError("Synthetic outage")

        monkeypatch.setattr(otlp, "_tracer", unavailable)
        otlp.export_evaluator(trace, datetime.now(UTC), **verdict)
        assert "tutor_evaluator_otlp_queue_failed type=OSError" in caplog.text
    finally:
        provider.shutdown()
