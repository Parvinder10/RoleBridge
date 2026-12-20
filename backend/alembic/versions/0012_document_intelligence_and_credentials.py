"""Document intelligence diagnostics and credential verification lifecycle.

Revision ID: 0012_doc_intel_credentials
Revises: 0011_search_reranked_mode
Create Date: 2026-12-21 01:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_doc_intel_credentials"
down_revision: str | None = "0011_search_reranked_mode"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.add_column(
        "resume_extractions",
        sa.Column(
            "extraction_method",
            sa.String(length=32),
            nullable=False,
            server_default="pdf_text",
        ),
    )
    op.add_column("resume_extractions", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column(
        "resume_extractions",
        sa.Column("quality_flags_json", json_type, nullable=False, server_default="[]"),
    )
    op.add_column(
        "resume_extractions",
        sa.Column("diagnostics_json", json_type, nullable=False, server_default="{}"),
    )

    op.add_column(
        "resume_evidence_blocks",
        sa.Column(
            "extraction_method",
            sa.String(length=32),
            nullable=False,
            server_default="pdf_text",
        ),
    )
    op.add_column("resume_evidence_blocks", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column(
        "resume_evidence_blocks",
        sa.Column("section_hint", sa.String(length=64), nullable=True),
    )

    op.add_column(
        "profile_extractions",
        sa.Column("quality_flags_json", json_type, nullable=False, server_default="[]"),
    )
    op.add_column(
        "profile_extractions",
        sa.Column("diagnostics_json", json_type, nullable=False, server_default="{}"),
    )
    op.add_column("candidate_skills", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column("candidate_profile_entries", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column(
        "candidate_profile_entries",
        sa.Column("quality_flags_json", json_type, nullable=False, server_default="[]"),
    )

    op.create_table(
        "candidate_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("resume_id", sa.Uuid(), nullable=True),
        sa.Column("profile_extraction_id", sa.Uuid(), nullable=True),
        sa.Column("profile_entry_id", sa.Uuid(), nullable=True),
        sa.Column("evidence_block_id", sa.Uuid(), nullable=True),
        sa.Column("credential_type", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("issuer", sa.String(length=255), nullable=True),
        sa.Column("credential_identifier", sa.String(length=128), nullable=True),
        sa.Column("issue_date_text", sa.String(length=64), nullable=True),
        sa.Column("expiry_date_text", sa.String(length=64), nullable=True),
        sa.Column("parsed_issue_date", sa.Date(), nullable=True),
        sa.Column("parsed_expiry_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column(
            "verification_method",
            sa.String(length=64),
            nullable=False,
            server_default="unverified_extraction",
        ),
        sa.Column("issuer_reference", sa.String(length=512), nullable=True),
        sa.Column("source_snippet", sa.Text(), nullable=True),
        sa.Column("evidence_purged", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("flags_json", json_type, nullable=False, server_default="[]"),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_rationale", sa.Text(), nullable=True),
        sa.Column("review_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("consent_recorded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("consent_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dedup_key", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "credential_type IN ('education', 'certification', 'license', 'employment', 'identity_doc')",
            name="ck_candidate_credentials_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'evidence_received', 'under_review', "
            "'verified', 'rejected', 'expired', 'unable_to_verify')",
            name="ck_candidate_credentials_status_valid",
        ),
        sa.CheckConstraint(
            "verification_method IN ('unverified_extraction', 'candidate_attestation', "
            "'document_inspection', 'manual_review', 'issuer_registry')",
            name="ck_candidate_credentials_method_valid",
        ),
        sa.CheckConstraint("review_version >= 1", name="ck_candidate_credentials_review_ver_pos"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["evidence_block_id"], ["resume_evidence_blocks.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["profile_entry_id"], ["candidate_profile_entries.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["profile_extraction_id"], ["profile_extractions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "candidate_id", "dedup_key", name="uq_candidate_credentials_cand_dedup"
        ),
    )
    op.create_index(
        "ix_candidate_credentials_candidate_id", "candidate_credentials", ["candidate_id"]
    )
    op.create_index("ix_candidate_credentials_resume_id", "candidate_credentials", ["resume_id"])
    op.create_index("ix_candidate_credentials_status", "candidate_credentials", ["status"])
    op.create_index("ix_candidate_credentials_type", "candidate_credentials", ["credential_type"])
    op.create_index("ix_candidate_credentials_dedup_key", "candidate_credentials", ["dedup_key"])

    op.create_table(
        "credential_verification_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("credential_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("previous_status", sa.String(length=32), nullable=True),
        sa.Column("new_status", sa.String(length=32), nullable=False),
        sa.Column("verification_method", sa.String(length=64), nullable=True),
        sa.Column("issuer_reference", sa.String(length=512), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("metadata_json", json_type, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action IN ('CREATED', 'EVIDENCE_ATTACHED', 'SUBMITTED_FOR_REVIEW', "
            "'VERIFIED', 'REJECTED', 'MARKED_EXPIRED', 'MARKED_UNABLE_TO_VERIFY', "
            "'DISPUTED', 'CORRECTED', 'REVERIFICATION_REQUESTED', 'EVIDENCE_PURGED')",
            name="ck_credential_events_action_valid",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["credential_id"], ["candidate_credentials.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_credential_verification_events_credential_id",
        "credential_verification_events",
        ["credential_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_credential_verification_events_credential_id",
        table_name="credential_verification_events",
    )
    op.drop_table("credential_verification_events")
    op.drop_index("ix_candidate_credentials_dedup_key", table_name="candidate_credentials")
    op.drop_index("ix_candidate_credentials_type", table_name="candidate_credentials")
    op.drop_index("ix_candidate_credentials_status", table_name="candidate_credentials")
    op.drop_index("ix_candidate_credentials_resume_id", table_name="candidate_credentials")
    op.drop_index("ix_candidate_credentials_candidate_id", table_name="candidate_credentials")
    op.drop_table("candidate_credentials")

    op.drop_column("candidate_profile_entries", "quality_flags_json")
    op.drop_column("candidate_profile_entries", "confidence")
    op.drop_column("candidate_skills", "confidence")
    op.drop_column("profile_extractions", "diagnostics_json")
    op.drop_column("profile_extractions", "quality_flags_json")
    op.drop_column("resume_evidence_blocks", "section_hint")
    op.drop_column("resume_evidence_blocks", "confidence")
    op.drop_column("resume_evidence_blocks", "extraction_method")
    op.drop_column("resume_extractions", "diagnostics_json")
    op.drop_column("resume_extractions", "quality_flags_json")
    op.drop_column("resume_extractions", "confidence")
    op.drop_column("resume_extractions", "extraction_method")
