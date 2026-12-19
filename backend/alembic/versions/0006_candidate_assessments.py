"""Candidate assessments, criterion results, and append-only human reviews.

Revision ID: 0006_candidate_assessments
Revises: 0005_candidate_search_index
Create Date: 2026-12-20 03:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_candidate_assessments"
down_revision: str | None = "0005_candidate_search_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.create_table(
        "candidate_assessments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("job_version_id", sa.Uuid(), nullable=False),
        sa.Column("profile_extraction_id", sa.Uuid(), nullable=True),
        sa.Column("resume_id", sa.Uuid(), nullable=True),
        sa.Column("assessment_version", sa.Integer(), nullable=False),
        sa.Column("rule_engine_version", sa.String(length=32), nullable=False),
        sa.Column("overall_status", sa.String(length=32), nullable=False),
        sa.Column("required_met_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("required_missing_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("required_unmet_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("preferred_met_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "human_review_status",
            sa.String(length=32),
            nullable=False,
            server_default="PENDING_REVIEW",
        ),
        sa.Column("reviewed_decision", sa.String(length=32), nullable=True),
        sa.Column("review_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("evaluated_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("assessment_version >= 1", name="ck_candidate_assessments_pos_ver"),
        sa.CheckConstraint("review_version >= 1", name="ck_candidate_assessments_pos_rev_ver"),
        sa.CheckConstraint(
            "overall_status IN ('ELIGIBLE', 'NOT_ELIGIBLE', 'INSUFFICIENT_EVIDENCE')",
            name="ck_candidate_assessments_overall_status",
        ),
        sa.CheckConstraint(
            "human_review_status IN ('PENDING_REVIEW', 'APPROVED', 'HOLD', 'OVERRIDDEN')",
            name="ck_candidate_assessments_review_status",
        ),
        sa.CheckConstraint(
            "reviewed_decision IS NULL OR "
            "reviewed_decision IN ('ELIGIBLE', 'NOT_ELIGIBLE', 'INSUFFICIENT_EVIDENCE')",
            name="ck_candidate_assessments_reviewed_decision",
        ),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evaluated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_version_id"], ["job_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["profile_extraction_id"], ["profile_extractions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "candidate_id",
            "job_version_id",
            "assessment_version",
            name="uq_candidate_assessments_version",
        ),
    )
    op.create_index(
        "ix_candidate_assessments_job_cand_ver",
        "candidate_assessments",
        ["job_version_id", "candidate_id", "assessment_version"],
    )
    op.create_index(
        "ix_candidate_assessments_cand_created",
        "candidate_assessments",
        ["candidate_id", "created_at"],
    )
    op.create_index(
        "ix_candidate_assessments_review_status",
        "candidate_assessments",
        ["human_review_status"],
    )

    op.create_table(
        "assessment_criterion_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("assessment_id", sa.Uuid(), nullable=False),
        sa.Column("job_requirement_id", sa.Uuid(), nullable=False),
        sa.Column("requirement_snapshot", json_type, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("evidence_refs", json_type, nullable=False),
        sa.Column("missing_information", json_type, nullable=False),
        sa.Column("candidate_explanation", sa.Text(), nullable=False),
        sa.Column("internal_explanation", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('ELIGIBLE', 'NOT_ELIGIBLE', 'INSUFFICIENT_EVIDENCE')",
            name="ck_assessment_criterion_status",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_id"], ["candidate_assessments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["job_requirement_id"], ["job_requirements.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_assessment_criterion_results_assessment_id",
        "assessment_criterion_results",
        ["assessment_id"],
    )

    op.create_table(
        "assessment_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("assessment_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_role", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("previous_review_status", sa.String(length=32), nullable=False),
        sa.Column("new_review_status", sa.String(length=32), nullable=False),
        sa.Column("previous_decision", sa.String(length=32), nullable=True),
        sa.Column("new_decision", sa.String(length=32), nullable=True),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action IN ('APPROVED', 'HOLD', 'OVERRIDDEN')",
            name="ck_assessment_reviews_action",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_id"], ["candidate_assessments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_assessment_reviews_assessment_id",
        "assessment_reviews",
        ["assessment_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_assessment_reviews_assessment_id", table_name="assessment_reviews")
    op.drop_table("assessment_reviews")
    op.drop_index(
        "ix_assessment_criterion_results_assessment_id",
        table_name="assessment_criterion_results",
    )
    op.drop_table("assessment_criterion_results")
    op.drop_index("ix_candidate_assessments_review_status", table_name="candidate_assessments")
    op.drop_index("ix_candidate_assessments_cand_created", table_name="candidate_assessments")
    op.drop_index("ix_candidate_assessments_job_cand_ver", table_name="candidate_assessments")
    op.drop_table("candidate_assessments")
