"""Phase 2.1 resumes metadata table and constraints.

Revision ID: 0002_phase2_1_resumes
Revises: 0001_phase1_foundation
Create Date: 2026-12-20 00:50:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_phase2_1_resumes"
down_revision: Union[str, None] = "0001_phase1_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    op.create_table(
        "resumes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("detected_file_type", sa.String(length=16), nullable=False),
        sa.Column("declared_mime_type", sa.String(length=128), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("failure_reason_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "detected_file_type IN ('pdf', 'docx', 'unknown')",
            name="ck_resumes_file_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('UPLOADED', 'VALIDATED', 'REJECTED', 'DELETED')",
            name="ck_resumes_status_valid",
        ),
        sa.CheckConstraint("file_size_bytes >= 0", name="ck_resumes_size_non_negative"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index("ix_resumes_candidate_id", "resumes", ["candidate_id"], unique=False)
    op.create_index(
        "ix_resumes_candidate_checksum",
        "resumes",
        ["candidate_id", "sha256_checksum"],
        unique=False,
    )
    op.create_index(
        "ix_resumes_candidate_status",
        "resumes",
        ["candidate_id", "status"],
        unique=False,
    )
    if is_pg:
        op.create_index(
            "ix_resumes_one_active_per_candidate",
            "resumes",
            ["candidate_id"],
            unique=True,
            postgresql_where=sa.text("is_active = true AND deleted_at IS NULL"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_index("ix_resumes_one_active_per_candidate", table_name="resumes")
    op.drop_index("ix_resumes_candidate_status", table_name="resumes")
    op.drop_index("ix_resumes_candidate_checksum", table_name="resumes")
    op.drop_index("ix_resumes_candidate_id", table_name="resumes")
    op.drop_table("resumes")
