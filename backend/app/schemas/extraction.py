from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ResumeExtractionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    resume_id: UUID
    candidate_id: UUID
    extraction_version: int
    status: str
    extractor_name: str
    extractor_version: str
    extraction_method: str = "pdf_text"
    confidence: float | None = None
    quality_flags_json: list[str] = Field(default_factory=list)
    diagnostics_json: dict[str, Any] = Field(default_factory=dict)
    page_count: int | None
    block_count: int
    error_code: str | None = None
    created_at: datetime
    completed_at: datetime | None = None


class EvidenceCorrectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    evidence_block_id: UUID
    corrected_text: str
    reason: str | None
    created_at: datetime


class EvidenceBlockOut(BaseModel):
    id: UUID
    extraction_id: UUID
    block_index: int
    block_type: str
    page_number: int | None
    extraction_method: str = "pdf_text"
    confidence: float | None = None
    section_hint: str | None = None
    raw_text: str
    char_start: int
    char_end: int
    created_at: datetime
    latest_correction: EvidenceCorrectionOut | None = None


class ResumeEvidenceOut(BaseModel):
    resume_id: UUID
    extraction: ResumeExtractionOut | None = None
    blocks: list[EvidenceBlockOut] = Field(default_factory=list)


class EvidenceCorrectionIn(BaseModel):
    corrected_text: str = Field(min_length=1, max_length=50000)
    reason: str | None = Field(default=None, max_length=255)
