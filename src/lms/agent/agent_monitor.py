"""Summarize persisted runs and LLM usage by Vietnam calendar day."""

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Date, case, cast, func, or_, select
from sqlalchemy.orm import Session

from lms.agent.analytics.domain import VIETNAM, midnight
from lms.core.models import AgentTrace, LLMUsage

_AGENT_ENVIRONMENTS = {
    "tutor": "production",
    "tutor_eval": "eval",
    "online_judge": "production",
    "analytics": "production",
    "memory_writer": "production",
    "teacher_upload": "production",
    "content": "production",
    "rag_ingest": "production",
}
_PRODUCTION_AGENTS = tuple(
    agent
    for agent, environment in _AGENT_ENVIRONMENTS.items()
    if environment == "production"
)


@dataclass(frozen=True)
class AgentDay:
    day: date
    agent: str
    task: str | None
    runs: int
    errors: int
    p50_ms: float | None
    p95_ms: float | None
    llm_rounds: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    refusals: int
    truncations: int
    blocked: int
    fallbacks: int

    @property
    def error_rate(self) -> float | None:
        return self.errors / self.runs if self.runs else None

    @property
    def is_eval(self) -> bool:
        return _AGENT_ENVIRONMENTS.get(self.agent) == "eval"

    def to_json(self) -> dict:
        """Serialize the daily row for both the CLI and the admin monitor."""
        return dict(
            asdict(self),
            day=self.day.isoformat(),
            cost_usd=format(self.cost_usd, "f"),
            error_rate=self.error_rate,
            is_eval=self.is_eval,
        )


# Tutor rejects requests with HTTP 503 while warming up.
_IS_ERROR = AgentTrace.status.in_(("error", "warming_up"))
_REFUSAL = LLMUsage.stop_reason == "refusal"
_TRUNCATION = LLMUsage.stop_reason == "max_tokens"
_TOTAL_INPUT = (
    LLMUsage.input_tokens
    + LLMUsage.cache_creation_input_tokens
    + LLMUsage.cache_read_input_tokens
)


def agent_failure_counts(db: Session, start: datetime, now: datetime):
    """Count runs and system failures for production agents."""
    return db.execute(
        select(AgentTrace.agent, func.count(), func.count().filter(_IS_ERROR))
        .where(
            AgentTrace.started_at.between(start, now),
            AgentTrace.agent.in_(_PRODUCTION_AGENTS),
        )
        .group_by(AgentTrace.agent)
        .order_by(AgentTrace.agent)
    ).all()


def agent_days(db: Session, now: datetime, days: int) -> list[AgentDay]:
    today = now.astimezone(VIETNAM).date()
    start = midnight(today - timedelta(days=days - 1))
    trace_day = cast(func.timezone(str(VIETNAM), AgentTrace.started_at), Date)
    usage_day = cast(func.timezone(str(VIETNAM), LLMUsage.created_at), Date)
    per_trace = (
        select(
            LLMUsage.trace_id,
            func.count().label("calls"),
            func.sum(_TOTAL_INPUT).label("input_tokens"),
            func.sum(LLMUsage.output_tokens).label("output_tokens"),
            func.sum(LLMUsage.cost_usd_est).label("cost"),
            func.count().filter(_REFUSAL).label("refusals"),
            func.count().filter(_TRUNCATION).label("truncations"),
        )
        .join(AgentTrace, AgentTrace.trace_id == LLMUsage.trace_id)
        .where(AgentTrace.started_at.between(start, now), LLMUsage.created_at <= now)
        .group_by(LLMUsage.trace_id)
        .subquery()
    )
    usage = per_trace.c
    trace_refusal = or_(
        AgentTrace.status == "refused",
        AgentTrace.error_type == "LLMRefusal",
        AgentTrace.guard_flags.contains(["llm_refusal"]),
    )
    trace_truncation = AgentTrace.error_type == "LLMTruncated"
    rows = db.execute(
        select(
            trace_day,
            AgentTrace.agent,
            func.count(),
            func.count().filter(_IS_ERROR),
            func.percentile_cont(0.5).within_group(AgentTrace.duration_ms),
            func.percentile_cont(0.95).within_group(AgentTrace.duration_ms),
            func.sum(
                case(
                    (AgentTrace.agent == "tutor", AgentTrace.llm_rounds),
                    else_=func.greatest(AgentTrace.llm_rounds, usage.calls),
                )
            ),
            func.sum(
                func.coalesce(
                    usage.input_tokens,
                    AgentTrace.input_tokens + AgentTrace.cache_read_tokens,
                )
            ),
            func.sum(func.coalesce(usage.output_tokens, AgentTrace.output_tokens)),
            func.coalesce(func.sum(usage.cost), 0),
            func.sum(func.greatest(usage.refusals, case((trace_refusal, 1), else_=0))),
            func.sum(
                func.greatest(usage.truncations, case((trace_truncation, 1), else_=0))
            ),
            func.count().filter(AgentTrace.status == "blocked"),
            func.count().filter(AgentTrace.status == "fallback"),
        )
        .outerjoin(per_trace, AgentTrace.trace_id == usage.trace_id)
        .where(AgentTrace.started_at.between(start, now))
        .group_by(trace_day, AgentTrace.agent)
    )
    result = [
        AgentDay(
            day,
            agent,
            None,
            runs,
            errors,
            p50,
            p95,
            int(rounds),
            int(tokens_in),
            int(tokens_out),
            cost,
            int(refusals),
            int(truncations),
            blocked,
            fallbacks,
        )
        for (
            day,
            agent,
            runs,
            errors,
            p50,
            p95,
            rounds,
            tokens_in,
            tokens_out,
            cost,
            refusals,
            truncations,
            blocked,
            fallbacks,
        ) in rows
    ]
    untraced = db.execute(
        select(
            usage_day,
            LLMUsage.task,
            func.count(),
            func.sum(_TOTAL_INPUT),
            func.sum(LLMUsage.output_tokens),
            func.sum(LLMUsage.cost_usd_est),
            func.count().filter(_REFUSAL),
            func.count().filter(_TRUNCATION),
        )
        .outerjoin(AgentTrace, AgentTrace.trace_id == LLMUsage.trace_id)
        .where(LLMUsage.created_at.between(start, now), AgentTrace.trace_id.is_(None))
        .group_by(usage_day, LLMUsage.task)
    )
    result.extend(
        AgentDay(
            day,
            "(không trace)",
            task,
            0,
            0,
            None,
            None,
            calls,
            int(tokens_in),
            int(tokens_out),
            cost,
            refusals,
            truncations,
            blocked=0,
            fallbacks=0,
        )
        for day, task, calls, tokens_in, tokens_out, cost, refusals, truncations in untraced
    )
    return sorted(
        result,
        key=lambda row: (
            -row.day.toordinal(),
            row.task is not None,
            row.agent,
            row.task or "",
        ),
    )
