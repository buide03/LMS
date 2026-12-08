from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    DateTime,
    Identity,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from lms.agent.rag.models import RagChunk
from lms.core.db import Base


class LLMUsage(Base):
    __tablename__ = "llm_usage"
    __table_args__ = (
        UniqueConstraint("batch_id", "request_id", name="uq_llm_usage_batch_request"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    task: Mapped[str] = mapped_column(Text)
    ref: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text, server_default="anthropic")
    request_id: Mapped[str] = mapped_column(Text)
    batch_id: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(BigInteger)
    output_tokens: Mapped[int] = mapped_column(BigInteger)
    reasoning_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    cache_creation_input_tokens: Mapped[int] = mapped_column(BigInteger)
    cache_read_input_tokens: Mapped[int] = mapped_column(BigInteger)
    stop_reason: Mapped[str | None] = mapped_column(Text)
    cost_usd_est: Mapped[Decimal] = mapped_column(Numeric(18, 9))


class LLMBatch(Base):
    """Metadata needed to account for a batch after the submitting process exits."""

    __tablename__ = "llm_batches"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    task: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text, server_default="anthropic")
    refs: Mapped[dict[str, str | None]] = mapped_column(JSONB)


__all__ = ["Base", "LLMBatch", "LLMUsage", "RagChunk"]
