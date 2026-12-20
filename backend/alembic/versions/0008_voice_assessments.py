"""Consent-gated voice assessment and private audio storage tables.

Revision ID: 0008_voice_assessments
Revises: 0007_jobs_queue_and_lifecycle
Create Date: 2026-12-20 23:55:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_voice_assessments"
down_revision: str | None = "0007_jobs_queue_and_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.create_table(
        "voice_consent_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("job_version_id", sa.Uuid(), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("consent_version", sa.String(length=32), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_version_id"], ["job_versions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_voice_consent_records_candidate_id",
        "voice_consent_records",
        ["candidate_id"],
        unique=False,
    )
    op.create_index(
        "ix_voice_consent_records_job_version_id",
        "voice_consent_records",
        ["job_version_id"],
        unique=False,
    )
    op.create_index(
        "ix_voice_consent_candidate_job",
        "voice_consent_records",
        ["candidate_id", "job_version_id"],
        unique=False,
    )
    op.create_index(
        "ix_voice_consent_active",
        "voice_consent_records",
        ["candidate_id", "job_version_id"],
        unique=True,
        postgresql_where=sa.text("granted = true AND revoked_at IS NULL"),
        sqlite_where=sa.text("granted = 1 AND revoked_at IS NULL"),
    )

    op.create_table(
        "voice_interview_questions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_version_id", sa.Uuid(), nullable=False),
        sa.Column("question_order", sa.Integer(), nullable=False),
        sa.Column("prompt_text", sa.Text(), nullable=False),
        sa.Column("rubric_criteria_json", json_type, nullable=False),
        sa.Column("max_duration_seconds", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_version_id"], ["job_versions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_voice_interview_questions_job_version_id",
        "voice_interview_questions",
        ["job_version_id"],
        unique=False,
    )

    op.create_table(
        "voice_responses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("job_version_id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("consent_record_id", sa.Uuid(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("detected_format", sa.String(length=16), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "detected_format IN ('wav', 'webm', 'ogg', 'mp3', 'm4a')",
            name="ck_voice_resp_format_valid",
        ),
        sa.CheckConstraint(
            "status IN ('UPLOADED', 'TRANSCRIBED', 'CORRECTED', 'ASSESSED', 'DELETED')",
            name="ck_voice_resp_status_valid",
        ),
        sa.CheckConstraint("file_size_bytes >= 0", name="ck_voice_resp_size_non_neg"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["consent_record_id"], ["voice_consent_records.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_version_id"], ["job_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["question_id"], ["voice_interview_questions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index(
        "ix_voice_responses_candidate_id", "voice_responses", ["candidate_id"], unique=False
    )
    op.create_index(
        "ix_voice_responses_job_version_id", "voice_responses", ["job_version_id"], unique=False
    )
    op.create_index(
        "ix_voice_responses_question_id", "voice_responses", ["question_id"], unique=False
    )

    op.create_table(
        "voice_transcripts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("voice_response_id", sa.Uuid(), nullable=False),
        sa.Column("stt_provider", sa.String(length=64), nullable=False),
        sa.Column("stt_model_version", sa.String(length=64), nullable=False),
        sa.Column("original_text", sa.Text(), nullable=False),
        sa.Column("segments_json", json_type, nullable=False),
        sa.Column("corrected_text", sa.Text(), nullable=True),
        sa.Column("corrected_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("corrected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corrected_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["voice_response_id"], ["voice_responses.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("voice_response_id"),
    )

    op.create_table(
        "voice_rubric_assessments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("voice_response_id", sa.Uuid(), nullable=False),
        sa.Column("rubric_version", sa.String(length=32), nullable=False),
        sa.Column("criterion_scores_json", json_type, nullable=False),
        sa.Column("total_score", sa.Integer(), nullable=False),
        sa.Column("max_total_score", sa.Integer(), nullable=False),
        sa.Column("review_status", sa.String(length=24), nullable=False),
        sa.Column("reviewed_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_rationale", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "review_status IN ('PENDING_REVIEW', 'APPROVED', 'OVERRIDDEN')",
            name="ck_voice_rubric_review_status",
        ),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["voice_response_id"], ["voice_responses.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("voice_response_id"),
    )


def downgrade() -> None:
    op.drop_table("voice_rubric_assessments")
    op.drop_table("voice_transcripts")
    op.drop_index("ix_voice_responses_question_id", table_name="voice_responses")
    op.drop_index("ix_voice_responses_job_version_id", table_name="voice_responses")
    op.drop_index("ix_voice_responses_candidate_id", table_name="voice_responses")
    op.drop_table("voice_responses")
    op.drop_index("ix_voice_interview_questions_job_version_id", table_name="voice_interview_questions")
    op.drop_table("voice_interview_questions")
    op.drop_index("ix_voice_consent_active", table_name="voice_consent_records")
    op.drop_index("ix_voice_consent_candidate_job", table_name="voice_consent_records")
    op.drop_index("ix_voice_consent_records_job_version_id", table_name="voice_consent_records")
    op.drop_index("ix_voice_consent_records_candidate_id", table_name="voice_consent_records")
    op.drop_table("voice_consent_records")
