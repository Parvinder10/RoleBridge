import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

CANONICAL_WORKSPACE_FIELDS = (
    "external_key",
    "full_name",
    "email",
    "current_title",
    "employer",
    "location",
    "years_experience",
    "skills",
    "qualifications",
    "certifications",
    "projects",
    "availability_date",
    "record_status",
)


class ImportConfigIn(BaseModel):
    sheet_name: str | None = None
    mapping: dict[str, str] = Field(default_factory=dict)
    import_mode: Literal["insert_only", "update_only", "upsert"] = "upsert"
    unique_key: Literal["external_key", "email"] = "external_key"
    on_invalid: Literal["skip", "fail_import"] = "skip"
    batch_size: int = Field(default=2000, ge=50, le=10000)
    critical_error_ratio: float = Field(default=0.5, ge=0.05, le=1.0)
    sync_talent_graph: bool = True
    run_immediately: bool = False
    contract_version: int | None = Field(default=None, ge=1)
    schema_overrides: dict[str, dict[str, Any]] | None = None


class ImportPreviewResponse(BaseModel):
    id: uuid.UUID
    original_filename: str
    file_format: str
    file_size_bytes: int
    detected_encoding: str | None
    sheet_name: str | None
    available_sheets: list[str]
    headers: list[str]
    suggested_mapping: dict[str, str]
    preview_rows: list[dict[str, Any]]
    estimated_total_rows: int
    status: str


class ImportValidationSummary(BaseModel):
    import_id: uuid.UUID
    total_checked: int
    valid_rows: int
    invalid_rows: int
    duplicate_rows: int
    missing_required_fields: list[str]
    sample_errors: list[dict[str, Any]]
    can_proceed: bool


class DataImportOut(BaseModel):
    id: uuid.UUID
    initiated_by: uuid.UUID | None
    original_filename: str
    file_format: str
    file_size_bytes: int
    sha256_checksum: str
    detected_encoding: str | None
    sheet_name: str | None
    available_sheets: list[str]
    headers: list[str]
    mapping: dict[str, str]
    config: dict[str, Any]
    status: str
    total_rows: int
    processed_rows: int
    succeeded_rows: int
    inserted_rows: int
    updated_rows: int
    failed_rows: int
    skipped_rows: int
    duplicate_rows: int
    error_summary: str | None
    background_job_id: uuid.UUID | None
    processing_duration_ms: int | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime


class DataImportRowOut(BaseModel):
    id: uuid.UUID
    import_id: uuid.UUID
    row_number: int
    etl_stage: str
    outcome: str
    raw_payload: dict[str, Any]
    normalized_payload: dict[str, Any] | None
    errors: list[dict[str, Any]]
    retried_at: datetime | None
    created_at: datetime


class EtlAnalyticsOut(BaseModel):
    total_imports: int
    completed_imports: int
    failed_imports: int
    cancelled_imports: int
    total_talent_records: int
    active_records: int
    incomplete_records: int
    needs_review_records: int
    avg_completeness_score: float
    avg_extraction_confidence: float
    total_duplicate_rows_seen: int
    avg_import_duration_ms: float
    talent_graph_nodes: int
    talent_graph_edges: int
    search_documents_count: int
    recent_runs: list[dict[str, Any]]
