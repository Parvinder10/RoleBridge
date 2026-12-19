"""Candidate search documents, pgvector HNSW index, FTS GIN index, and search runs.

Revision ID: 0005_candidate_search_index
Revises: 0004_structured_profiles
Create Date: 2026-12-20 02:10:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_candidate_search_index"
down_revision: Union[str, None] = "0004_structured_profiles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()
    tsv_type = postgresql.TSVECTOR() if is_pg else sa.Text()

    op.create_table(
        "candidate_search_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("profile_extraction_id", sa.Uuid(), nullable=False),
        sa.Column("resume_id", sa.Uuid(), nullable=False),
        sa.Column("weighted_skills_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("weighted_titles_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("weighted_details_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("searchable_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("search_tsv", tsv_type, nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("embedding", sa.Text(), nullable=True) if not is_pg else sa.Column("embedding", sa.Text(), nullable=True),
        sa.Column("embedding_provider", sa.String(length=64), nullable=True),
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
        sa.Column("embedding_model_version", sa.String(length=64), nullable=True),
        sa.Column("embedding_dimension", sa.Integer(), nullable=True),
        sa.Column("embedding_status", sa.String(length=32), nullable=False, server_default="MISSING"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "embedding_status IN ('READY', 'MISSING', 'FAILED')",
            name="ck_candidate_search_docs_emb_status",
        ),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["profile_extraction_id"], ["profile_extractions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id"),
    )
    if is_pg:
        op.execute(
            "ALTER TABLE candidate_search_documents "
            "ALTER COLUMN embedding TYPE vector(384) USING NULL"
        )
        op.execute(
            "CREATE INDEX ix_candidate_search_tsv ON candidate_search_documents "
            "USING GIN (search_tsv)"
        )
        op.execute(
            "CREATE INDEX ix_candidate_search_embedding_hnsw ON candidate_search_documents "
            "USING hnsw (embedding vector_cosine_ops)"
        )

    op.create_index(
        "ix_candidate_search_documents_profile_extraction_id",
        "candidate_search_documents",
        ["profile_extraction_id"],
    )
    op.create_index(
        "ix_candidate_search_documents_resume_id",
        "candidate_search_documents",
        ["resume_id"],
    )

    op.create_table(
        "search_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("parsed_query", json_type, nullable=False),
        sa.Column("retrieval_mode", sa.String(length=32), nullable=False),
        sa.Column("total_results", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("semantic_available", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "retrieval_mode IN ('lexical', 'semantic', 'hybrid')",
            name="ck_search_runs_mode_valid",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_search_runs_actor_id", "search_runs", ["actor_id"])


def downgrade() -> None:
    bind = op.get_bind()
    op.drop_index("ix_search_runs_actor_id", table_name="search_runs")
    op.drop_table("search_runs")

    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_candidate_search_embedding_hnsw")
        op.execute("DROP INDEX IF EXISTS ix_candidate_search_tsv")
    op.drop_index(
        "ix_candidate_search_documents_resume_id", table_name="candidate_search_documents"
    )
    op.drop_index(
        "ix_candidate_search_documents_profile_extraction_id",
        table_name="candidate_search_documents",
    )
    op.drop_table("candidate_search_documents")
