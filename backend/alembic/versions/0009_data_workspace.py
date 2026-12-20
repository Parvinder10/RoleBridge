"""Universal ingestion, 100k manual data workspace, exports, and ETL analytics tables.

Revision ID: 0009_data_workspace
Revises: 0008_voice_assessments
Create Date: 2026-12-21 00:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_data_workspace"
down_revision: str | None = "0008_voice_assessments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.create_table(
        "data_imports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("initiated_by", sa.Uuid(), nullable=True),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_format", sa.String(length=16), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=128), nullable=True),
        sa.Column("detected_encoding", sa.String(length=32), nullable=True),
        sa.Column("sheet_name", sa.String(length=128), nullable=True),
        sa.Column("available_sheets_json", json_type, nullable=False),
        sa.Column("headers_json", json_type, nullable=False),
        sa.Column("preview_rows_json", json_type, nullable=False),
        sa.Column("mapping_json", json_type, nullable=False),
        sa.Column("config_json", json_type, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PREVIEWED"),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("succeeded_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("inserted_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicate_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("background_job_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "file_format IN ('csv', 'xlsx', 'xls', 'tsv', 'json', 'jsonl', 'pdf', 'docx')",
            name="ck_data_imports_format_valid",
        ),
        sa.CheckConstraint(
            "status IN ('PREVIEWED', 'QUEUED', 'RUNNING', 'COMPLETED', "
            "'COMPLETED_WITH_ERRORS', 'FAILED', 'CANCELLED')",
            name="ck_data_imports_status_valid",
        ),
        sa.CheckConstraint("file_size_bytes >= 0", name="ck_data_imports_size_non_neg"),
        sa.ForeignKeyConstraint(["background_job_id"], ["background_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["initiated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index("ix_data_imports_initiated_by", "data_imports", ["initiated_by"])
    op.create_index("ix_data_imports_sha256_checksum", "data_imports", ["sha256_checksum"])
    op.create_index("ix_data_imports_tenant_created", "data_imports", ["tenant_key", "created_at"])

    op.create_table(
        "data_import_rows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("etl_stage", sa.String(length=24), nullable=False),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("raw_payload_json", json_type, nullable=False),
        sa.Column("normalized_payload_json", json_type, nullable=True),
        sa.Column("errors_json", json_type, nullable=False),
        sa.Column("retried_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('FAILED', 'SKIPPED', 'DUPLICATE', 'RETRIED_SUCCEEDED')",
            name="ck_data_import_rows_outcome_valid",
        ),
        sa.ForeignKeyConstraint(["import_id"], ["data_imports.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_data_import_rows_import_id", "data_import_rows", ["import_id"])
    op.create_index(
        "ix_data_import_rows_import_outcome",
        "data_import_rows",
        ["import_id", "outcome", "row_number"],
    )

    op.create_table(
        "talent_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("external_key", sa.String(length=128), nullable=True),
        sa.Column("candidate_id", sa.Uuid(), nullable=True),
        sa.Column("resume_id", sa.Uuid(), nullable=True),
        sa.Column("source_import_id", sa.Uuid(), nullable=True),
        sa.Column("source_row_number", sa.Integer(), nullable=True),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("current_title", sa.String(length=200), nullable=True),
        sa.Column("employer", sa.String(length=200), nullable=True),
        sa.Column("location", sa.String(length=150), nullable=True),
        sa.Column("years_experience", sa.Float(), nullable=True),
        sa.Column("skills_json", json_type, nullable=False),
        sa.Column("qualifications_json", json_type, nullable=False),
        sa.Column("certifications_json", json_type, nullable=False),
        sa.Column("projects_json", json_type, nullable=False),
        sa.Column("availability_date", sa.Date(), nullable=True),
        sa.Column("record_status", sa.String(length=32), nullable=False, server_default="ACTIVE"),
        sa.Column("etl_stage", sa.String(length=24), nullable=False, server_default="NORMALIZED"),
        sa.Column("extraction_confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("completeness_score", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("data_quality_flags_json", json_type, nullable=False),
        sa.Column("raw_data_json", json_type, nullable=False),
        sa.Column("field_provenance_json", json_type, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "record_status IN "
            "('ACTIVE', 'NEEDS_REVIEW', 'INCOMPLETE', 'CONFLICT', 'ARCHIVED', 'ANONYMIZED')",
            name="ck_talent_records_status_valid",
        ),
        sa.CheckConstraint(
            "etl_stage IN ('RAW', 'VALIDATED', 'NORMALIZED')",
            name="ck_talent_records_etl_stage_valid",
        ),
        sa.CheckConstraint(
            "extraction_confidence >= 0.0 AND extraction_confidence <= 1.0",
            name="ck_talent_records_conf_bounds",
        ),
        sa.CheckConstraint(
            "completeness_score >= 0.0 AND completeness_score <= 1.0",
            name="ck_talent_records_comp_bounds",
        ),
        sa.CheckConstraint("version >= 1", name="ck_talent_records_version_pos"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_import_id"], ["data_imports.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_talent_records_candidate_id", "talent_records", ["candidate_id"])
    op.create_index("ix_talent_records_resume_id", "talent_records", ["resume_id"])
    op.create_index("ix_talent_records_source_import_id", "talent_records", ["source_import_id"])
    op.create_index(
        "ix_talent_records_tenant_active_created",
        "talent_records",
        ["tenant_key", "deleted_at", "created_at", "id"],
    )
    op.create_index(
        "ix_talent_records_tenant_status", "talent_records", ["tenant_key", "record_status"]
    )
    op.create_index("ix_talent_records_email", "talent_records", ["email"])
    op.create_index("ix_talent_records_full_name", "talent_records", ["full_name"])
    op.create_index("ix_talent_records_title", "talent_records", ["current_title"])
    op.create_index("ix_talent_records_employer", "talent_records", ["employer"])
    op.create_index("ix_talent_records_location", "talent_records", ["location"])
    op.create_index("ix_talent_records_years", "talent_records", ["years_experience"])
    op.create_index(
        "ix_talent_records_ext_key_unique",
        "talent_records",
        ["tenant_key", "external_key"],
        unique=True,
        postgresql_where=sa.text("external_key IS NOT NULL AND deleted_at IS NULL"),
        sqlite_where=sa.text("external_key IS NOT NULL AND deleted_at IS NULL"),
    )
    if is_pg:
        op.execute(
            """
            CREATE INDEX ix_talent_records_fts_gin ON talent_records
            USING gin (
                to_tsvector(
                    'english',
                    coalesce(full_name, '') || ' ' ||
                    coalesce(email, '') || ' ' ||
                    coalesce(current_title, '') || ' ' ||
                    coalesce(employer, '') || ' ' ||
                    coalesce(location, '')
                )
            )
            """
        )

    op.create_table(
        "data_exports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("export_format", sa.String(length=16), nullable=False),
        sa.Column("filters_json", json_type, nullable=False),
        sa.Column("include_sensitive", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="QUEUED"),
        sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_key", sa.String(length=128), nullable=True),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("background_job_id", sa.Uuid(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "export_format IN ('csv', 'xlsx', 'json', 'jsonl')",
            name="ck_data_exports_format_valid",
        ),
        sa.CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED')",
            name="ck_data_exports_status_valid",
        ),
        sa.ForeignKeyConstraint(["background_job_id"], ["background_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index("ix_data_exports_requested_by", "data_exports", ["requested_by"])

    op.create_table(
        "etl_pipeline_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trigger_type", sa.String(length=32), nullable=False),
        sa.Column("source_import_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="COMPLETED"),
        sa.Column("raw_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("validated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("normalized_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicate_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("incomplete_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("contradictory_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("graph_edges_synced", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("search_docs_synced", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_import_id"], ["data_imports.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_etl_pipeline_runs_source_import_id", "etl_pipeline_runs", ["source_import_id"]
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_talent_records_fts_gin")

    op.drop_index("ix_etl_pipeline_runs_source_import_id", table_name="etl_pipeline_runs")
    op.drop_table("etl_pipeline_runs")
    op.drop_index("ix_data_exports_requested_by", table_name="data_exports")
    op.drop_table("data_exports")
    op.drop_index("ix_talent_records_ext_key_unique", table_name="talent_records")
    op.drop_index("ix_talent_records_years", table_name="talent_records")
    op.drop_index("ix_talent_records_location", table_name="talent_records")
    op.drop_index("ix_talent_records_employer", table_name="talent_records")
    op.drop_index("ix_talent_records_title", table_name="talent_records")
    op.drop_index("ix_talent_records_full_name", table_name="talent_records")
    op.drop_index("ix_talent_records_email", table_name="talent_records")
    op.drop_index("ix_talent_records_tenant_status", table_name="talent_records")
    op.drop_index("ix_talent_records_tenant_active_created", table_name="talent_records")
    op.drop_index("ix_talent_records_source_import_id", table_name="talent_records")
    op.drop_index("ix_talent_records_resume_id", table_name="talent_records")
    op.drop_index("ix_talent_records_candidate_id", table_name="talent_records")
    op.drop_table("talent_records")
    op.drop_index("ix_data_import_rows_import_outcome", table_name="data_import_rows")
    op.drop_index("ix_data_import_rows_import_id", table_name="data_import_rows")
    op.drop_table("data_import_rows")
    op.drop_index("ix_data_imports_tenant_created", table_name="data_imports")
    op.drop_index("ix_data_imports_sha256_checksum", table_name="data_imports")
    op.drop_index("ix_data_imports_initiated_by", table_name="data_imports")
    op.drop_table("data_imports")
