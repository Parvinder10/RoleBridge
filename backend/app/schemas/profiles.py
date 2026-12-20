from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ProfileExtractionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    candidate_id: UUID
    resume_id: UUID
    resume_extraction_id: UUID
    profile_version: int
    status: str
    extractor_name: str
    extractor_version: str
    taxonomy_version: str
    items_extracted: int
    quality_flags_json: list[str] = Field(default_factory=list)
    diagnostics_json: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    created_at: datetime


class CandidateSkillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    candidate_id: UUID
    profile_extraction_id: UUID
    resume_id: UUID
    evidence_block_id: UUID
    skill_taxonomy_id: UUID | None
    original_text: str
    normalized_name: str
    source_snippet: str
    evidence_type: str
    review_status: str
    confidence: float | None = None
    created_at: datetime
    updated_at: datetime


class CandidateProfileEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    candidate_id: UUID
    profile_extraction_id: UUID
    resume_id: UUID
    evidence_block_id: UUID
    entry_type: str
    title: str | None
    organization: str | None
    start_date_text: str | None
    end_date_text: str | None
    description: str | None
    source_snippet: str
    evidence_type: str
    review_status: str
    confidence: float | None = None
    quality_flags_json: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ProfileFieldCorrectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    target_type: str
    target_id: UUID
    action: str
    previous_values: dict[str, Any]
    corrected_values: dict[str, Any]
    reason: str | None
    created_at: datetime


class StructuredProfileOut(BaseModel):
    candidate_id: UUID
    latest_extraction: ProfileExtractionOut | None = None
    skills: list[CandidateSkillOut] = Field(default_factory=list)
    education: list[CandidateProfileEntryOut] = Field(default_factory=list)
    experience: list[CandidateProfileEntryOut] = Field(default_factory=list)
    projects: list[CandidateProfileEntryOut] = Field(default_factory=list)
    certifications: list[CandidateProfileEntryOut] = Field(default_factory=list)


class ProfileItemEvidenceOut(BaseModel):
    target_type: Literal["skill", "entry"]
    target_id: UUID
    source_snippet: str
    evidence_block_id: UUID
    resume_id: UUID
    block_type: str
    page_number: int | None
    block_raw_text: str
    correction_history: list[ProfileFieldCorrectionOut] = Field(default_factory=list)


class SkillCorrectionIn(BaseModel):
    action: Literal["CORRECTED", "CONFIRMED"] = "CORRECTED"
    normalized_name: str | None = Field(default=None, min_length=1, max_length=255)
    reason: str | None = Field(default=None, max_length=255)


class EntryCorrectionIn(BaseModel):
    action: Literal["CORRECTED", "CONFIRMED"] = "CORRECTED"
    title: str | None = Field(default=None, max_length=255)
    organization: str | None = Field(default=None, max_length=255)
    start_date_text: str | None = Field(default=None, max_length=64)
    end_date_text: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=5000)
    reason: str | None = Field(default=None, max_length=255)
