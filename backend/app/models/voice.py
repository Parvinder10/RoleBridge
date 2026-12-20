import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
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


class VoiceConsentRecord(Base):
    """Explicit timestamped candidate consent gate for voice assessment."""

    __tablename__ = "voice_consent_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    job_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("job_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    consent_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        Index("ix_voice_consent_candidate_job", "candidate_id", "job_version_id"),
        Index(
            "ix_voice_consent_active",
            "candidate_id",
            "job_version_id",
            unique=True,
            postgresql_where=text("granted = true AND revoked_at IS NULL"),
            sqlite_where=text("granted = 1 AND revoked_at IS NULL"),
        ),
    )


class VoiceInterviewQuestion(Base):
    """Standardized job-version-specific interview question with transparent rubric."""

    __tablename__ = "voice_interview_questions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("job_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    question_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    rubric_criteria_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    max_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=180)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class VoiceResponse(Base):
    """Private audio upload metadata linked to an explicit consent record."""

    __tablename__ = "voice_responses"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    job_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("job_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    question_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("voice_interview_questions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    consent_record_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("voice_consent_records.id", ondelete="RESTRICT"),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    detected_format: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="UPLOADED")
    retention_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "detected_format IN ('wav', 'webm', 'ogg', 'mp3', 'm4a')",
            name="ck_voice_resp_format_valid",
        ),
        CheckConstraint(
            "status IN ('UPLOADED', 'TRANSCRIBED', 'CORRECTED', 'ASSESSED', 'DELETED')",
            name="ck_voice_resp_status_valid",
        ),
        CheckConstraint("file_size_bytes >= 0", name="ck_voice_resp_size_non_neg"),
    )


class VoiceTranscript(Base):
    """Speech-to-text transcript preserving original text alongside candidate corrections."""

    __tablename__ = "voice_transcripts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    voice_response_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("voice_responses.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    stt_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    stt_model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    segments_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    corrected_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    corrected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class VoiceRubricAssessment(Base):
    """Content-only rubric assessment citing transcript quotes; requires human review."""

    __tablename__ = "voice_rubric_assessments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    voice_response_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("voice_responses.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    rubric_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    criterion_scores_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    total_score: Mapped[int] = mapped_column(Integer, nullable=False)
    max_total_score: Mapped[int] = mapped_column(Integer, nullable=False)
    review_status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING_REVIEW")
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "review_status IN ('PENDING_REVIEW', 'APPROVED', 'OVERRIDDEN')",
            name="ck_voice_rubric_review_status",
        ),
    )
