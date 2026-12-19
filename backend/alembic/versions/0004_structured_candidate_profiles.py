"""Structured candidate profile tables (skills, entries, extractions, corrections).

Revision ID: 0004_structured_candidate_profiles
Revises: 0003_resume_extraction_evidence
Create Date: 2026-12-20 01:48:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_structured_candidate_profiles"
down_revision: Union[str, None] = "0003_resume_extraction_evidence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    json_type = (
        postgresql.JSONB(astext_type=sa.Text())
        if bind.dialect.name == "postgresql"
        else sa.JSON()
    )

    op.create_table(
        "profile_extractions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("resume_id", sa.Uuid(), nullable=False),
        sa.Column("resume_extraction_id", sa.Uuid(), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("extractor_name", sa.String(length=64), nullable=False),
        sa.Column("extractor_version", sa.String(length=32), nullable=False),
        sa.Column("taxonomy_version", sa.String(length=32), nullable=False),
        sa.Column("items_extracted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('COMPLETED', 'FAILED')",
            name="ck_profile_extractions_status_valid",
        ),
        sa.CheckConstraint("profile_version >= 1", name="ck_profile_extractions_version_pos"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resume_extraction_id"], ["resume_extractions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "resume_extraction_id",
            "profile_version",
            name="uq_profile_extractions_ext_version",
        ),
    )
    op.create_index("ix_profile_extractions_candidate_id", "profile_extractions", ["candidate_id"])
    op.create_index("ix_profile_extractions_resume_id", "profile_extractions", ["resume_id"])
    op.create_index(
        "ix_profile_extractions_resume_extraction_id",
        "profile_extractions",
        ["resume_extraction_id"],
    )

    op.create_table(
        "candidate_skills",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("profile_extraction_id", sa.Uuid(), nullable=False),
        sa.Column("resume_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_block_id", sa.Uuid(), nullable=False),
        sa.Column("skill_taxonomy_id", sa.Uuid(), nullable=True),
        sa.Column("original_text", sa.String(length=255), nullable=False),
        sa.Column("normalized_name", sa.String(length=255), nullable=False),
        sa.Column("source_snippet", sa.Text(), nullable=False),
        sa.Column("evidence_type", sa.String(length=32), nullable=False),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.Column("dedup_key", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "evidence_type IN ('DIRECT', 'NORMALIZED', 'INFERRED')",
            name="ck_candidate_skills_evidence_type_valid",
        ),
        sa.CheckConstraint(
            "review_status IN ('EXTRACTED', 'UNCERTAIN', 'CORRECTED', 'CONFIRMED')",
            name="ck_candidate_skills_review_status_valid",
        ),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["evidence_block_id"], ["resume_evidence_blocks.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["profile_extraction_id"], ["profile_extractions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["skill_taxonomy_id"], ["skill_taxonomy.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "profile_extraction_id", "dedup_key", name="uq_candidate_skills_extraction_dedup"
        ),
    )
    op.create_index("ix_candidate_skills_candidate_id", "candidate_skills", ["candidate_id"])
    op.create_index(
        "ix_candidate_skills_profile_extraction_id", "candidate_skills", ["profile_extraction_id"]
    )
    op.create_index("ix_candidate_skills_resume_id", "candidate_skills", ["resume_id"])
    op.create_index(
        "ix_candidate_skills_evidence_block_id", "candidate_skills", ["evidence_block_id"]
    )
    op.create_index(
        "ix_candidate_skills_skill_taxonomy_id", "candidate_skills", ["skill_taxonomy_id"]
    )
    op.create_index("ix_candidate_skills_normalized_name", "candidate_skills", ["normalized_name"])

    op.create_table(
        "candidate_profile_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("profile_extraction_id", sa.Uuid(), nullable=False),
        sa.Column("resume_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_block_id", sa.Uuid(), nullable=False),
        sa.Column("entry_type", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("organization", sa.String(length=255), nullable=True),
        sa.Column("start_date_text", sa.String(length=64), nullable=True),
        sa.Column("end_date_text", sa.String(length=64), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_snippet", sa.Text(), nullable=False),
        sa.Column("evidence_type", sa.String(length=32), nullable=False),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.Column("dedup_key", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "entry_type IN ('education', 'experience', 'project', 'certification')",
            name="ck_candidate_profile_entries_type_valid",
        ),
        sa.CheckConstraint(
            "evidence_type IN ('DIRECT', 'NORMALIZED', 'INFERRED')",
            name="ck_candidate_profile_entries_evidence_type_valid",
        ),
        sa.CheckConstraint(
            "review_status IN ('EXTRACTED', 'UNCERTAIN', 'CORRECTED', 'CONFIRMED')",
            name="ck_candidate_profile_entries_review_status_valid",
        ),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["evidence_block_id"], ["resume_evidence_blocks.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["profile_extraction_id"], ["profile_extractions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "profile_extraction_id",
            "entry_type",
            "dedup_key",
            name="uq_candidate_profile_entries_ext_type_dedup",
        ),
    )
    op.create_index(
        "ix_candidate_profile_entries_candidate_id", "candidate_profile_entries", ["candidate_id"]
    )
    op.create_index(
        "ix_candidate_profile_entries_profile_extraction_id",
        "candidate_profile_entries",
        ["profile_extraction_id"],
    )
    op.create_index(
        "ix_candidate_profile_entries_resume_id", "candidate_profile_entries", ["resume_id"]
    )
    op.create_index(
        "ix_candidate_profile_entries_evidence_block_id",
        "candidate_profile_entries",
        ["evidence_block_id"],
    )
    op.create_index(
        "ix_candidate_profile_entries_entry_type", "candidate_profile_entries", ["entry_type"]
    )

    op.create_table(
        "profile_field_corrections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("corrected_by", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("previous_values", json_type, nullable=False),
        sa.Column("corrected_values", json_type, nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "target_type IN ('skill', 'entry')",
            name="ck_profile_field_corrections_target_valid",
        ),
        sa.CheckConstraint(
            "action IN ('CORRECTED', 'CONFIRMED')",
            name="ck_profile_field_corrections_action_valid",
        ),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corrected_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_profile_field_corrections_candidate_id", "profile_field_corrections", ["candidate_id"]
    )
    op.create_index(
        "ix_profile_field_corrections_target_id", "profile_field_corrections", ["target_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_profile_field_corrections_target_id", table_name="profile_field_corrections")
    op.drop_index(
        "ix_profile_field_corrections_candidate_id", table_name="profile_field_corrections"
    )
    op.drop_table("profile_field_corrections")

    op.drop_index("ix_candidate_profile_entries_entry_type", table_name="candidate_profile_entries")
    op.drop_index(
        "ix_candidate_profile_entries_evidence_block_id", table_name="candidate_profile_entries"
    )
    op.drop_index("ix_candidate_profile_entries_resume_id", table_name="candidate_profile_entries")
    op.drop_index(
        "ix_candidate_profile_entries_profile_extraction_id", table_name="candidate_profile_entries"
    )
    op.drop_index(
        "ix_candidate_profile_entries_candidate_id", table_name="candidate_profile_entries"
    )
    op.drop_table("candidate_profile_entries")

    op.drop_index("ix_candidate_skills_normalized_name", table_name="candidate_skills")
    op.drop_index("ix_candidate_skills_skill_taxonomy_id", table_name="candidate_skills")
    op.drop_index("ix_candidate_skills_evidence_block_id", table_name="candidate_skills")
    op.drop_index("ix_candidate_skills_resume_id", table_name="candidate_skills")
    op.drop_index("ix_candidate_skills_profile_extraction_id", table_name="candidate_skills")
    op.drop_index("ix_candidate_skills_candidate_id", table_name="candidate_skills")
    op.drop_table("candidate_skills")

    op.drop_index("ix_profile_extractions_resume_extraction_id", table_name="profile_extractions")
    op.drop_index("ix_profile_extractions_resume_id", table_name="profile_extractions")
    op.drop_index("ix_profile_extractions_candidate_id", table_name="profile_extractions")
    op.drop_table("profile_extractions")
