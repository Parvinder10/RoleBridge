import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


JSON_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class DataImport(Base):
    """Universal dataset & document import provenance, configuration, and progress state."""

    __tablename__ = "data_imports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    initiated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    storage_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    detected_encoding: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sheet_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    available_sheets_json: Mapped[list[str]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    headers_json: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    preview_rows_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    mapping_json: Mapped[dict[str, str]] = mapped_column(JSON_VARIANT, nullable=False, default=dict)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON_VARIANT, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PREVIEWED")
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    succeeded_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inserted_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("background_jobs.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "file_format IN ('csv', 'xlsx', 'xls', 'tsv', 'json', 'jsonl', 'pdf', 'docx')",
            name="ck_data_imports_format_valid",
        ),
        CheckConstraint(
            "status IN ('PREVIEWED', 'QUEUED', 'RUNNING', 'COMPLETED', "
            "'COMPLETED_WITH_ERRORS', 'FAILED', 'CANCELLED')",
            name="ck_data_imports_status_valid",
        ),
        CheckConstraint("file_size_bytes >= 0", name="ck_data_imports_size_non_neg"),
        Index("ix_data_imports_tenant_created", "tenant_key", "created_at"),
    )


class DataImportRow(Base):
    """Persisted failed, skipped, or duplicate import rows for inspection, reports, and retries."""

    __tablename__ = "data_import_rows"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("data_imports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    etl_stage: Mapped[str] = mapped_column(String(24), nullable=False)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    raw_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )
    normalized_payload_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_VARIANT, nullable=True
    )
    errors_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    retried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "outcome IN ('FAILED', 'SKIPPED', 'DUPLICATE', 'RETRIED_SUCCEEDED')",
            name="ck_data_import_rows_outcome_valid",
        ),
        Index("ix_data_import_rows_import_outcome", "import_id", "outcome", "row_number"),
    )


class TalentRecord(Base):
    """Normalized, editable recruitment dataset record (scalable to 100,000+ rows)."""

    __tablename__ = "talent_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    external_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    resume_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_import_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("data_imports.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    current_title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    employer: Mapped[str | None] = mapped_column(String(200), nullable=True)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    years_experience: Mapped[float | None] = mapped_column(Float, nullable=True)
    skills_json: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    qualifications_json: Mapped[list[str]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    certifications_json: Mapped[list[str]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    projects_json: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    availability_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    record_status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    etl_stage: Mapped[str] = mapped_column(String(24), nullable=False, default="NORMALIZED")
    extraction_confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    completeness_score: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    data_quality_flags_json: Mapped[list[str]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    raw_data_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )
    field_provenance_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )

    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "record_status IN "
            "('ACTIVE', 'NEEDS_REVIEW', 'INCOMPLETE', 'CONFLICT', 'ARCHIVED', 'ANONYMIZED')",
            name="ck_talent_records_status_valid",
        ),
        CheckConstraint(
            "etl_stage IN ('RAW', 'VALIDATED', 'NORMALIZED')",
            name="ck_talent_records_etl_stage_valid",
        ),
        CheckConstraint(
            "extraction_confidence >= 0.0 AND extraction_confidence <= 1.0",
            name="ck_talent_records_conf_bounds",
        ),
        CheckConstraint(
            "completeness_score >= 0.0 AND completeness_score <= 1.0",
            name="ck_talent_records_comp_bounds",
        ),
        CheckConstraint("version >= 1", name="ck_talent_records_version_pos"),
        Index(
            "ix_talent_records_tenant_active_created",
            "tenant_key",
            "deleted_at",
            "created_at",
            "id",
        ),
        Index("ix_talent_records_tenant_status", "tenant_key", "record_status"),
        Index("ix_talent_records_email", "email"),
        Index("ix_talent_records_full_name", "full_name"),
        Index("ix_talent_records_title", "current_title"),
        Index("ix_talent_records_employer", "employer"),
        Index("ix_talent_records_location", "location"),
        Index("ix_talent_records_years", "years_experience"),
        Index(
            "ix_talent_records_ext_key_unique",
            "tenant_key",
            "external_key",
            unique=True,
            postgresql_where=text("external_key IS NOT NULL AND deleted_at IS NULL"),
            sqlite_where=text("external_key IS NOT NULL AND deleted_at IS NULL"),
        ),
    )


class DataExport(Base):
    """Asynchronous dataset export jobs supporting filtered/selected CSV, XLSX, JSON, JSONL."""

    __tablename__ = "data_exports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    export_format: Mapped[str] = mapped_column(String(16), nullable=False)
    filters_json: Mapped[dict[str, Any]] = mapped_column(JSON_VARIANT, nullable=False, default=dict)
    include_sensitive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="QUEUED")
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("background_jobs.id", ondelete="SET NULL"), nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "export_format IN ('csv', 'xlsx', 'json', 'jsonl')",
            name="ck_data_exports_format_valid",
        ),
        CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED')",
            name="ck_data_exports_status_valid",
        ),
    )


class EtlPipelineRun(Base):
    """ETL pipeline run observability: stage counts, duration, duplicates, and index sync."""

    __tablename__ = "etl_pipeline_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_import_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("data_imports.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="COMPLETED")
    raw_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    validated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    normalized_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incomplete_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    contradictory_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    graph_edges_synced: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    search_docs_synced: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
