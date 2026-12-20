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
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

JSONVariant = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class CandidateCredential(Base):
    """Candidate credential record linked to document evidence with explicit verification state."""

    __tablename__ = "candidate_credentials"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    resume_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    profile_extraction_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("profile_extractions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    profile_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("candidate_profile_entries.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    evidence_block_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("resume_evidence_blocks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    credential_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    issuer: Mapped[str | None] = mapped_column(String(255), nullable=True)
    credential_identifier: Mapped[str | None] = mapped_column(String(128), nullable=True)
    issue_date_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expiry_date_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parsed_issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    parsed_expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    verification_method: Mapped[str] = mapped_column(
        String(64), nullable=False, default="unverified_extraction"
    )
    issuer_reference: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_purged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    flags_json: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    consent_recorded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_recorded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    dedup_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    events: Mapped[list["CredentialVerificationEvent"]] = relationship(
        back_populates="credential",
        cascade="all, delete-orphan",
        order_by="CredentialVerificationEvent.created_at.desc()",
    )

    __table_args__ = (
        CheckConstraint(
            "credential_type IN ('education', 'certification', 'license', "
            "'employment', 'identity_doc')",
            name="ck_candidate_credentials_type_valid",
        ),
        CheckConstraint(
            "status IN ('pending', 'evidence_received', 'under_review', "
            "'verified', 'rejected', 'expired', 'unable_to_verify')",
            name="ck_candidate_credentials_status_valid",
        ),
        CheckConstraint(
            "verification_method IN ('unverified_extraction', 'candidate_attestation', "
            "'document_inspection', 'manual_review', 'issuer_registry')",
            name="ck_candidate_credentials_method_valid",
        ),
        CheckConstraint("review_version >= 1", name="ck_candidate_credentials_review_ver_pos"),
        UniqueConstraint("candidate_id", "dedup_key", name="uq_candidate_credentials_cand_dedup"),
    )


class CredentialVerificationEvent(Base):
    """Append-only verification, dispute, correction, and re-verification decision log."""

    __tablename__ = "credential_verification_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    credential_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidate_credentials.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    verification_method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issuer_reference: Mapped[str | None] = mapped_column(String(512), nullable=True)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    credential: Mapped["CandidateCredential"] = relationship(back_populates="events")

    __table_args__ = (
        CheckConstraint(
            "action IN ('CREATED', 'EVIDENCE_ATTACHED', 'SUBMITTED_FOR_REVIEW', "
            "'VERIFIED', 'REJECTED', 'MARKED_EXPIRED', 'MARKED_UNABLE_TO_VERIFY', "
            "'DISPUTED', 'CORRECTED', 'REVERIFICATION_REQUESTED', 'EVIDENCE_PURGED')",
            name="ck_credential_events_action_valid",
        ),
    )
