"""Record pipeline step and batch counters without item-level telemetry."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from lms.core.config import Settings
from lms.core.tracing import Span, current_trace, span
from lms.core.tracing.persistence import traced_run


@contextmanager
def content_step(settings: Settings, step: str, book: str) -> Iterator[Span | None]:
    # Only catalog-shaped identifiers belong in technical metadata.
    fields = (
        {"book": book} if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}", book) else {}
    )
    with (
        traced_run(settings, "content", step=step, **fields),
        span(
            f"content.{step}",
            skipped_cached=0,
            batch_errors=0,
        ) as stage,
    ):
        yield stage


def _count_on_step(key: str, count: int) -> None:
    trace = current_trace()
    if trace and trace.agent == "content" and trace.spans:
        stage = trace.spans[0]
        stage.set(**{key: stage.attrs.get(key, 0) + count})


def cache_hit() -> None:
    _count_on_step("skipped_cached", 1)


def mark_step_failure(stage: Span | None, failed: int, error_type: str) -> None:
    if stage and failed:
        stage.status = stage.trace.status = "error"
        stage.error_type = stage.trace.error_type = error_type


@dataclass
class BatchMetrics:
    succeeded: int = 0
    errored: int = 0
    skipped_cached: int = 0

    def record(self, *, ok: bool) -> None:
        self.succeeded += int(ok)
        self.errored += int(not ok)


@contextmanager
def content_batch(
    requests: int, custom_id_count: int, *, skipped_cached: int = 0
) -> Iterator[BatchMetrics]:
    counts = BatchMetrics()
    with span(
        "content.batch", requests=requests, custom_id_count=custom_id_count
    ) as batch:
        try:
            yield counts
        finally:
            if counts.errored:
                # The step retains the total even if the trace reached MAX_SPANS.
                _count_on_step("batch_errors", counts.errored)
            if counts.skipped_cached:
                _count_on_step("skipped_cached", counts.skipped_cached)
            if batch:
                batch.set(
                    succeeded=counts.succeeded,
                    errored=counts.errored,
                    skipped_cached=skipped_cached + counts.skipped_cached,
                )
                if counts.errored:
                    batch.status = "error"
                    batch.error_type = "BatchItemError"
