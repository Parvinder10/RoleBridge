from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AssessmentEvaluateRequest(BaseModel):
    job_version_id: UUID
    candidate_id: UUID
    force: bool = False


class AssessmentReviewRequest(BaseModel):
    expected_review_version: int = Field(..., ge=1)
    action: Literal["APPROVED", "HOLD", "OVERRIDDEN"]
    new_decision: Literal["ELIGIBLE", "NOT_ELIGIBLE", "INSUFFICIENT_EVIDENCE"] | None = None
    reason_code: str = Field(..., min_length=2, max_length=64)
    rationale: str = Field(..., min_length=10, max_length=2000)


class AssessmentEvidenceRefOut(BaseModel):
    target_type: str
    target_id: str
    evidence_block_id: str
    resume_id: str
    page_number: int | None = None
    source_snippet: str
    review_status: str
    evidence_type: str
    evidence_purged: bool = False


class AssessmentCriterionPublicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_requirement_id: UUID
    requirement_snapshot: dict
    status: str
    evidence_refs: list[AssessmentEvidenceRefOut]
    missing_information: list[str]
    candidate_explanation: str


class AssessmentCriterionInternalOut(AssessmentCriterionPublicOut):
    internal_explanation: str


class AssessmentReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    assessment_id: UUID
    reviewer_id: UUID
    reviewer_role: str
    action: str
    previous_review_status: str
    new_review_status: str
    previous_decision: str | None
    new_decision: str | None
    reason_code: str
    rationale: str
    created_at: datetime


class CandidateAssessmentPublicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    candidate_id: UUID
    job_id: UUID
    job_version_id: UUID
    profile_extraction_id: UUID | None
    resume_id: UUID | None
    assessment_version: int
    rule_engine_version: str
    overall_status: str
    required_met_count: int
    required_missing_count: int
    required_unmet_count: int
    preferred_met_count: int
    human_review_status: str
    reviewed_decision: str | None
    created_at: datetime
    criterion_results: list[AssessmentCriterionPublicOut] = Field(default_factory=list)


class CandidateAssessmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    candidate_id: UUID
    job_id: UUID
    job_version_id: UUID
    profile_extraction_id: UUID | None
    resume_id: UUID | None
    assessment_version: int
    rule_engine_version: str
    overall_status: str
    required_met_count: int
    required_missing_count: int
    required_unmet_count: int
    preferred_met_count: int
    human_review_status: str
    reviewed_decision: str | None
    review_version: int
    evaluated_by: UUID
    created_at: datetime
    idempotent_reused: bool = False
    criterion_results: list[AssessmentCriterionInternalOut] = Field(default_factory=list)
    reviews: list[AssessmentReviewOut] = Field(default_factory=list)
