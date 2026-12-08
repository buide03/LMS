"""Create aitutor.rag_chunk table with pgvector HNSW and FTS GIN indexes."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

from lms.agent.rag.models import EMBEDDING_DIM, Vector

revision = "20261208_03"
down_revision = "20261208_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    op.create_table(
        "rag_chunk",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column("lesson_id", sa.Text(), nullable=False),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("content_md", sa.Text(), nullable=False),
        sa.Column(
            "metadata",
            JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "answer_bearing",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("question_id", sa.Text(), nullable=True),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.Column("tsv", TSVECTOR(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "courseid", "content_hash", name="uq_rag_chunk_course_hash"
        ),
        schema="aitutor",
    )
    op.create_index(
        "ix_rag_chunk_embedding_hnsw",
        "rag_chunk",
        ["embedding"],
        schema="aitutor",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_rag_chunk_tsv_gin",
        "rag_chunk",
        ["tsv"],
        schema="aitutor",
        postgresql_using="gin",
    )
    op.create_index(
        "ix_rag_chunk_course_lesson",
        "rag_chunk",
        ["courseid", "lesson_id"],
        schema="aitutor",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_rag_chunk_course_lesson", table_name="rag_chunk", schema="aitutor"
    )
    op.drop_index("ix_rag_chunk_tsv_gin", table_name="rag_chunk", schema="aitutor")
    op.drop_index(
        "ix_rag_chunk_embedding_hnsw", table_name="rag_chunk", schema="aitutor"
    )
    op.drop_table("rag_chunk", schema="aitutor")
