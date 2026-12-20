from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

CredentialTypeLiteral = Literal[
    "education", "certification", "license", "employment", "identity_doc"
]
CredentialStatusLiteral = Literal[
    "pending",
    "evidence_received",
    "under_review",
    "verified",
    "rejected",
    "expired",
    "unable_to_verify",
]
VerificationMethodLiteral = Literal[
    "unverified_extraction",
    "candidate_attestation",
    "document_inspection",
    "manual_review",
    "issuer_registry",
]


class CredentialCreateIn(BaseModel):
    credential_type: CredentialTypeLiteral
    title: str = Field(min_length=2, max_length=255)
    issuer: str | None = Field(default=None, max_length=255)
    credential_identifier: str | None = Field(default=None, max_length=128)
    issue_date_text: str | None = Field(default=None, max_length=64)
    expiry_date_text: str | None = Field(default=None, max_length=64)
    resume_id: UUID | None = None
    evidence_block_id: UUID | None = None
    issuer_reference: str | None = Field(default=None, max_length=512)
    source_snippet: str | None = Field(default=None, max_length=2000)
    consent_recorded: bool = False


class CredentialAttachEvidenceIn(BaseModel):
    resume_id: UUID | None = None
    evidence_block_id: UUID | None = None
    credential_identifier: str | None = Field(default=None, max_length=128)
    issuer_reference: str | None = Field(default=None, max_length=512)
    source_snippet: str | None = Field(default=None, max_length=2000)
    consent_recorded: bool | None = None
    note: str = Field(default="Supporting evidence attached.", min_length=3, max_length=500)


class CredentialDecisionIn(BaseModel):
    new_status: Literal["under_review", "verified", "rejected", "expired", "unable_to_verify"]
    verification_method: Literal["document_inspection", "manual_review", "issuer_registry"] = (
        "manual_review"
    )
    issuer_reference: str | None = Field(default=None, max_length=512)
    rationale: str = Field(min_length=10, max_length=2000)
    expected_review_version: int = Field(ge=1)


class CredentialDisputeIn(BaseModel):
    action: Literal["DISPUTED", "CORRECTED", "REVERIFICATION_REQUESTED"] = "CORRECTED"
    title: str | None = Field(default=None, max_length=255)
    issuer: str | None = Field(default=None, max_length=255)
    credential_identifier: str | None = Field(default=None, max_length=128)
    issue_date_text: str | None = Field(default=None, max_length=64)
    expiry_date_text: str | None = Field(default=None, max_length=64)
    issuer_reference: str | None = Field(default=None, max_length=512)
    consent_recorded: bool | None = None
    rationale: str = Field(min_length=5, max_length=2000)
    expected_review_version: int = Field(ge=1)


class CredentialVerificationEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    credential_id: UUID
    actor_id: UUID | None
    actor_role: str
    action: str
    previous_status: str | None
    new_status: str
    verification_method: str | None
    issuer_reference: str | None
    rationale: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class CandidateCredentialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    candidate_id: UUID
    resume_id: UUID | None
    profile_extraction_id: UUID | None
    profile_entry_id: UUID | None
    evidence_block_id: UUID | None
    credential_type: str
    title: str
    issuer: str | None
    credential_identifier: str | None
    issue_date_text: str | None
    expiry_date_text: str | None
    parsed_issue_date: date | None
    parsed_expiry_date: date | None
    status: str
    verification_method: str
    issuer_reference: str | None
    source_snippet: str | None
    evidence_purged: bool
    confidence: float | None
    flags_json: list[str] = Field(default_factory=list)
    reviewer_id: UUID | None
    reviewed_at: datetime | None
    decision_rationale: str | None
    review_version: int
    consent_recorded: bool
    consent_recorded_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CredentialDetailOut(BaseModel):
    credential: CandidateCredentialOut
    events: list[CredentialVerificationEventOut] = Field(default_factory=list)


class ExternalVerificationCheckOut(BaseModel):
    provider_name: str
    available: bool
    status: str
    detail: str
