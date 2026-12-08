"""SQLAlchemy models for the RAG chunk store."""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Identity,
    Index,
    Text,
    UniqueConstraint,
    cast,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import BindParameter, ColumnElement
from sqlalchemy.types import UserDefinedType

from lms.core.db import Base

EMBEDDING_DIM = 1024


class Vector(UserDefinedType[list[float]]):
    """Minimal pgvector column type without adding an external dependency."""

    cache_ok = True

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim

    def get_col_spec(self, **kw: object) -> str:
        return f"vector({self.dim})"

    def bind_processor(
        self, dialect: Dialect
    ) -> Callable[[list[float] | None], str | None]:
        def process(value: list[float] | None) -> str | None:
            if value is None:
                return None
            if len(value) != self.dim:
                raise ValueError(
                    f"Expected {self.dim}-dimensional vector, got {len(value)}"
                )
            return "[" + ",".join(str(float(x)) for x in value) + "]"

        return process

    def bind_expression(self, bindvalue: BindParameter[Any]) -> ColumnElement[Any]:
        return cast(bindvalue, self)

    def result_processor(
        self, dialect: Dialect, coltype: object
    ) -> Callable[[str | list[float] | None], list[float] | None]:
        def process(value: str | list[float] | None) -> list[float] | None:
            if value is None:
                return None
            if isinstance(value, str):
                stripped = value.strip("[]")
                if not stripped:
                    return []
                return [float(x) for x in stripped.split(",")]
            return [float(x) for x in value]

        return process


class RagChunk(Base):
    __tablename__ = "rag_chunk"
    __table_args__ = (
        UniqueConstraint("courseid", "content_hash", name="uq_rag_chunk_course_hash"),
        Index(
            "ix_rag_chunk_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_rag_chunk_tsv_gin", "tsv", postgresql_using="gin"),
        Index("ix_rag_chunk_course_lesson", "courseid", "lesson_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    courseid: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lesson_id: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    answer_bearing: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    question_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding: Mapped[list[float]] = mapped_column(
        Vector(EMBEDDING_DIM), nullable=False
    )
    tsv: Mapped[str] = mapped_column(TSVECTOR, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
