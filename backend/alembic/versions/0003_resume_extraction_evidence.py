"""Resume extraction runs, immutable evidence blocks, and candidate corrections.

Revision ID: 0003_resume_extraction_evidence
Revises: 0002_phase2_1_resumes
Create Date: 2026-12-20 01:32:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_resume_extraction_evidence"
down_revision: Union[str, None] = "0002_phase2_1_resumes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "resume_extractions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("resume_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("extraction_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("extractor_name", sa.String(length=64), nullable=False),
        sa.Column("extractor_version", sa.String(length=32), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("block_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING', 'COMPLETED', 'FAILED')",
            name="ck_resume_extractions_status_valid",
        ),
        sa.CheckConstraint("extraction_version >= 1", name="ck_resume_extractions_version_pos"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "resume_id", "extraction_version", name="uq_resume_extractions_resume_version"
        ),
    )
    op.create_index(
        "ix_resume_extractions_resume_id", "resume_extractions", ["resume_id"], unique=False
    )
    op.create_index(
        "ix_resume_extractions_candidate_id", "resume_extractions", ["candidate_id"], unique=False
    )

    op.create_table(
        "resume_evidence_blocks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("extraction_id", sa.Uuid(), nullable=False),
        sa.Column("resume_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("block_index", sa.Integer(), nullable=False),
        sa.Column("block_type", sa.String(length=32), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "block_type IN ('page', 'paragraph', 'table')",
            name="ck_resume_evidence_blocks_type_valid",
        ),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["extraction_id"], ["resume_extractions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "extraction_id", "block_index", name="uq_resume_evidence_blocks_extraction_idx"
        ),
    )
    op.create_index(
        "ix_resume_evidence_blocks_extraction_id",
        "resume_evidence_blocks",
        ["extraction_id"],
        unique=False,
    )
    op.create_index(
        "ix_resume_evidence_blocks_resume_id", "resume_evidence_blocks", ["resume_id"], unique=False
    )
    op.create_index(
        "ix_resume_evidence_blocks_candidate_id",
        "resume_evidence_blocks",
        ["candidate_id"],
        unique=False,
    )

    op.create_table(
        "resume_evidence_corrections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("evidence_block_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("corrected_by", sa.Uuid(), nullable=True),
        sa.Column("corrected_text", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corrected_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["evidence_block_id"], ["resume_evidence_blocks.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_resume_evidence_corrections_evidence_block_id",
        "resume_evidence_corrections",
        ["evidence_block_id"],
        unique=False,
    )
    op.create_index(
        "ix_resume_evidence_corrections_candidate_id",
        "resume_evidence_corrections",
        ["candidate_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_resume_evidence_corrections_candidate_id", table_name="resume_evidence_corrections"
    )
    op.drop_index(
        "ix_resume_evidence_corrections_evidence_block_id",
        table_name="resume_evidence_corrections",
    )
    op.drop_table("resume_evidence_corrections")

    op.drop_index("ix_resume_evidence_blocks_candidate_id", table_name="resume_evidence_blocks")
    op.drop_index("ix_resume_evidence_blocks_resume_id", table_name="resume_evidence_blocks")
    op.drop_index("ix_resume_evidence_blocks_extraction_id", table_name="resume_evidence_blocks")
    op.drop_table("resume_evidence_blocks")

    op.drop_index("ix_resume_extractions_candidate_id", table_name="resume_extractions")
    op.drop_index("ix_resume_extractions_resume_id", table_name="resume_extractions")
    op.drop_table("resume_extractions")
