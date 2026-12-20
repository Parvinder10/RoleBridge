import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class TalentRecordCreateIn(BaseModel):
    external_key: str | None = Field(default=None, max_length=128)
    full_name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    current_title: str | None = Field(default=None, max_length=200)
    employer: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=150)
    years_experience: float | None = Field(default=None, ge=0.0, le=70.0)
    skills: list[str] = Field(default_factory=list)
    qualifications: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    availability_date: date | None = None
    record_status: Literal["ACTIVE", "NEEDS_REVIEW", "INCOMPLETE", "CONFLICT", "ARCHIVED"] = (
        "ACTIVE"
    )


class TalentRecordUpdateIn(BaseModel):
    expected_version: int = Field(ge=1)
    external_key: str | None = Field(default=None, max_length=128)
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    current_title: str | None = Field(default=None, max_length=200)
    employer: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=150)
    years_experience: float | None = Field(default=None, ge=0.0, le=70.0)
    skills: list[str] | None = None
    qualifications: list[str] | None = None
    certifications: list[str] | None = None
    projects: list[str] | None = None
    availability_date: date | None = None
    record_status: (
        Literal["ACTIVE", "NEEDS_REVIEW", "INCOMPLETE", "CONFLICT", "ARCHIVED"] | None
    ) = None


class BatchCellEditItem(BaseModel):
    id: uuid.UUID
    expected_version: int = Field(ge=1)
    changes: dict[str, Any]


class BulkFindReplaceIn(BaseModel):
    field: Literal["current_title", "employer", "location", "record_status"]
    find_text: str = Field(min_length=1, max_length=200)
    replace_text: str = Field(max_length=200)


class BulkUpdateIn(BaseModel):
    record_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)
    batch_edits: list[BatchCellEditItem] = Field(default_factory=list, max_length=500)
    updates: dict[str, Any] = Field(default_factory=dict)
    find_replace: BulkFindReplaceIn | None = None


class PasteRowsIn(BaseModel):
    raw_tsv_or_json: str = Field(min_length=1, max_length=2_000_000)
    format: Literal["tsv", "csv", "json"] = "tsv"


class BulkDeleteIn(BaseModel):
    record_ids: list[uuid.UUID] = Field(min_length=1, max_length=5000)
    confirm: bool = False


class TalentRecordOut(BaseModel):
    id: uuid.UUID
    external_key: str | None
    candidate_id: uuid.UUID | None
    source_import_id: uuid.UUID | None
    full_name: str
    email: str | None
    current_title: str | None
    employer: str | None
    location: str | None
    years_experience: float | None
    skills: list[str]
    qualifications: list[str]
    certifications: list[str]
    projects: list[str]
    availability_date: date | None
    record_status: str
    etl_stage: str
    extraction_confidence: float
    completeness_score: float
    data_quality_flags: list[str]
    field_provenance: dict[str, Any]
    version: int
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class TalentRecordPageOut(BaseModel):
    items: list[TalentRecordOut]
    total: int
    limit: int
    offset: int
    has_more: bool


class ExportRequestIn(BaseModel):
    export_format: Literal["csv", "xlsx", "json", "jsonl"] = "csv"
    selected_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10000)
    search: str | None = None
    record_status: str | None = None
    location: str | None = None
    employer: str | None = None
    skill: str | None = None
    min_years: float | None = Field(default=None, ge=0.0, le=70.0)
    include_sensitive: bool = False
    run_immediately: bool = False


class DataExportOut(BaseModel):
    id: uuid.UUID
    export_format: str
    status: str
    row_count: int
    file_size_bytes: int
    include_sensitive: bool
    background_job_id: uuid.UUID | None
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None
