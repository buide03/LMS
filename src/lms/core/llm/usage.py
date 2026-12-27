"""Persist normalized usage and durable batch routing metadata."""

import logging
from decimal import Decimal
from typing import cast
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from lms.core import tracing
from lms.core.config import ProviderName, get_settings
from lms.core.db import get_session
from lms.core.llm.errors import FailureUsage, LLMBatchError
from lms.core.llm.types import LLMResponse
from lms.core.models import LLMBatch, LLMUsage

logger = logging.getLogger(__name__)
_unpriced_providers: set[ProviderName] = set()

type UsageRow = dict[str, str | int | Decimal | UUID | None]


def usage_values(
    task: str,
    outcome: LLMResponse | FailureUsage,
    ref: str | None,
    batch_id: str | None = None,
) -> UsageRow:
    usage = outcome.usage
    prices = get_settings().llm_pricing
    if outcome.provider == "anthropic":
        pricing = prices.anthropic
        short_rate = pricing.cache_creation_5m_per_mtok
        long_rate = pricing.cache_creation_1h_per_mtok
    else:
        pricing = prices.openai
        short_rate = (
            pricing.cache_creation_30m_per_mtok
            if pricing.cache_creation_30m_per_mtok is not None
            else pricing.input_per_mtok
        )
        long_rate = (
            pricing.cache_creation_12h_per_mtok
            if pricing.cache_creation_12h_per_mtok is not None
            else pricing.input_per_mtok
        )
    if outcome.provider not in _unpriced_providers and not any(
        (
            pricing.input_per_mtok,
            pricing.output_per_mtok,
            pricing.cache_read_per_mtok,
            short_rate,
            long_rate,
        )
    ):
        _unpriced_providers.add(outcome.provider)
        logger.warning(
            "LLM_PRICING is not configured for provider=%s; cost_usd_est=0",
            outcome.provider,
        )
    cache_creation_long = usage.cache_creation_long_ttl_input_tokens
    cost = (
        usage.input_tokens * pricing.input_per_mtok
        + usage.output_tokens * pricing.output_per_mtok
        + (usage.cache_creation_input_tokens - cache_creation_long) * short_rate
        + cache_creation_long * long_rate
        + usage.cache_read_input_tokens * pricing.cache_read_per_mtok
    ) / 1_000_000
    if batch_id is not None:
        cost *= pricing.batch_multiplier
    return {
        "task": task,
        "ref": ref,
        "provider": outcome.provider,
        "model": outcome.model,
        "request_id": outcome.request_id,
        "batch_id": batch_id,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_creation_input_tokens": usage.cache_creation_input_tokens,
        "cache_read_input_tokens": usage.cache_read_input_tokens,
        "reasoning_tokens": usage.reasoning_tokens,
        "stop_reason": (
            outcome.stop if isinstance(outcome, LLMResponse) else outcome.stop_reason
        ),
        "cost_usd_est": cost,
    }


def record_usage(
    task: str, outcome: LLMResponse | FailureUsage, ref: str | None
) -> None:
    values = usage_values(task, outcome, ref)
    trace = tracing.current_trace()
    step = tracing.current_span()
    if trace is not None:
        tokens = outcome.usage
        cost = cast(Decimal, values["cost_usd_est"])
        values["trace_id"] = trace.trace_id
        trace.record_usage(
            tokens.input_tokens,
            tokens.output_tokens,
            tokens.cache_read_input_tokens,
            cost,
        )
        if step and step.name == "llm.call":
            step.set(
                stop_reason=values["stop_reason"],
                input_tokens=tokens.input_tokens,
                total_input_tokens=tokens.total_input_tokens,
                output_tokens=tokens.output_tokens,
                cache_read_tokens=tokens.cache_read_input_tokens,
                cache_creation_input_tokens=tokens.cache_creation_input_tokens,
                cache_creation_long_ttl_input_tokens=tokens.cache_creation_long_ttl_input_tokens,
                reasoning_tokens=tokens.reasoning_tokens,
                cost_usd_est=format(cost, "f"),
            )
    row = LLMUsage(**values)
    usage_id = None
    try:
        with get_session() as session, session.begin():
            session.add(row)
            if step and step.name == "llm.call":
                session.flush()
                usage_id = row.id
    except (SQLAlchemyError, OSError, ValueError) as exc:
        logger.error(
            "Failed to record LLM usage task=%s ref=%s provider=%s request_id=%s "
            "trace_id=%s input_tokens=%s output_tokens=%s cache_creation_input_tokens=%s "
            "cache_read_input_tokens=%s reasoning_tokens=%s error_type=%s",
            task,
            ref,
            outcome.provider,
            outcome.request_id,
            tracing.current_trace_id(),
            values["input_tokens"],
            values["output_tokens"],
            values["cache_creation_input_tokens"],
            values["cache_read_input_tokens"],
            values["reasoning_tokens"],
            type(exc).__name__,
        )
    else:
        if usage_id is not None:
            step.set(llm_usage_id=usage_id)


def store_batch(
    batch_id: str, provider: ProviderName, task: str, refs: dict[str, str | None]
) -> None:
    try:
        with get_session() as session, session.begin():
            session.add(LLMBatch(id=batch_id, provider=provider, task=task, refs=refs))
    except SQLAlchemyError:
        raise LLMBatchError(
            f"{provider} accepted batch {batch_id}, but saving its metadata failed"
        ) from None


def load_batch(batch_id: str) -> tuple[ProviderName, str, dict[str, str | None]]:
    with get_session() as session:
        batch = session.get(LLMBatch, batch_id)
        if batch is None:
            raise LLMBatchError(f"No local metadata for LLM batch {batch_id}")
        return cast(ProviderName, batch.provider), batch.task, batch.refs


def record_batch_usage(rows: list[UsageRow]) -> None:
    if rows:
        statement = (
            insert(LLMUsage)
            .on_conflict_do_nothing(
                index_elements=[LLMUsage.batch_id, LLMUsage.request_id]
            )
            .returning(
                LLMUsage.input_tokens,
                LLMUsage.output_tokens,
                LLMUsage.cache_read_input_tokens,
                LLMUsage.cost_usd_est,
            )
        )
        try:
            with get_session() as session, session.begin():
                inserted = session.execute(statement, rows).all()
        except (SQLAlchemyError, OSError, ValueError) as exc:
            logger.warning("llm_batch_usage_write_failed type=%s", type(exc).__name__)
            return
        if trace := tracing.current_trace():
            for row in inserted:
                trace.record_llm_round()
                trace.record_usage(*row)
