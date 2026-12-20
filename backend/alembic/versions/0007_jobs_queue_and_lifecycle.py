"""Durable PostgreSQL background job queue.

Revision ID: 0007_jobs_queue_and_lifecycle
Revises: 0006_candidate_assessments
Create Date: 2026-12-20 23:50:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_jobs_queue_and_lifecycle"
down_revision: str | None = "0006_candidate_assessments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.create_table(
        "background_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("payload_json", json_type, nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'DEAD_LETTER', 'CANCELLED')",
            name="ck_bg_jobs_status_valid",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_bg_jobs_attempts_non_neg"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_bg_jobs_max_attempts_pos"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_bg_jobs_claim",
        "background_jobs",
        ["status", "priority", "run_after"],
        unique=False,
    )
    op.create_index(
        "ix_bg_jobs_lease",
        "background_jobs",
        ["status", "lease_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_bg_jobs_active_idempotency",
        "background_jobs",
        ["idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL AND status IN ('PENDING', 'RUNNING')"),
        sqlite_where=sa.text("idempotency_key IS NOT NULL AND status IN ('PENDING', 'RUNNING')"),
    )


def downgrade() -> None:
    op.drop_index("ix_bg_jobs_active_idempotency", table_name="background_jobs")
    op.drop_index("ix_bg_jobs_lease", table_name="background_jobs")
    op.drop_index("ix_bg_jobs_claim", table_name="background_jobs")
    op.drop_table("background_jobs")
