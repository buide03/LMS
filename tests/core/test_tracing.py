import json
from decimal import Decimal

import pytest
from starlette.concurrency import run_in_threadpool

from lms.core import tracing


@pytest.mark.asyncio
async def test_context_crosses_threadpool_and_restores_parent():
    with tracing.span("auth", ok=True) as unused:
        assert unused is None
    with tracing.trace_context():
        trace = tracing.start_trace("tutor")
        async with tracing.span("input_guard", pii_redacted=True) as guard:

            def classify():
                with tracing.span("llm.call", task="input_guard") as step:
                    assert tracing.current_trace_id() == trace.trace_id
                    return step.parent_span_id

            assert await run_in_threadpool(classify) == guard.span_id
            assert tracing.current_span() is guard
            with tracing.trace_context():
                assert tracing.current_trace() is None
            assert tracing.current_trace() is trace
        assert tracing.current_span() is None
    assert tracing.current_trace_id() is None


def test_allowlist_limit_and_error_class():
    content = "Dữ liệu học sinh em@example.invalid"
    with tracing.trace_context():
        trace = tracing.start_trace("tutor")
        with tracing.span(
            "rag.retrieve",
            query=content,
            scope="prior_lessons",
            returned=[{"chunk_id": 1, "anchor": "one", "content_md": content}, None]
            + [{"chunk_id": 2}] * 8,
            source_types=["theory", content],
        ) as step:
            step.set(top_k=8, returned="invalid", excluded_scope=object())
        assert len(step.attrs["returned"]) == 7
        assert step.attrs["source_types"] == ["theory"]
        assert content not in json.dumps(step.attrs, ensure_ascii=False)
        assert step.attrs_dropped == 6
        assert trace.truncated
        trace.truncated = False
        with (
            pytest.raises(ValueError, match=content),
            tracing.span("output_guard", checks=["x" * 160] * 100) as output,
        ):
            raise ValueError(content)
        assert output.status == "error"
        assert output.error_type == "ValueError"
        assert output.attrs == {}
        assert output.attrs_dropped == 1
        assert trace.truncated
        with tracing.span("tool.private_user_input") as unknown:
            assert unknown is None
        while len(trace.spans) < tracing.MAX_SPANS:
            with tracing.span("quota", ok=True) as quota:
                assert quota is not None
        trace.truncated = False
        with tracing.span("stream") as dropped:
            assert dropped is None
        assert trace.truncated and len(trace.spans) == tracing.MAX_SPANS


def test_sample_rate_and_turn_totals(monkeypatch):
    monkeypatch.setattr(tracing, "random", lambda: 0.25)
    with tracing.trace_context():
        assert tracing.sample_trace("tutor", enabled=False, sample_rate=1) is None
        assert tracing.sample_trace("tutor", enabled=True, sample_rate=0) is None
        trace = tracing.sample_trace("tutor", enabled=True, sample_rate=0.5)
        trace.add_kcs(["G7.C1.K1", "", "student text", "G7.C1.K1"])
        trace.record_usage(2, 3, 4, Decimal("0.01"))
        trace.record_usage(1, 2, 3, Decimal("0.02"))
        trace.fail(RuntimeError("private"))
        trace.finish()
        ended_at = trace.ended_at
        trace.finish()
        assert trace.ended_at == ended_at
        assert trace.fields["duration_ms"] >= 0
        assert trace.error_type == "RuntimeError"
        assert trace.kc_codes == {"G7.C1.K1"}
        assert (trace.input_tokens, trace.output_tokens, trace.cache_read_tokens) == (
            3,
            5,
            7,
        )
        assert trace.cost_usd_est == Decimal("0.03")
