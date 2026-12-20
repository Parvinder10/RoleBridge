import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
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


class ProfileExtraction(Base):
    """Versioned structured profile extraction run linked to a resume text extraction."""

    __tablename__ = "profile_extractions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resume_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resume_extraction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("resume_extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    extractor_name: Mapped[str] = mapped_column(String(64), nullable=False)
    extractor_version: Mapped[str] = mapped_column(String(32), nullable=False)
    taxonomy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    items_extracted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_flags_json: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    diagnostics_json: Mapped[dict] = mapped_column(JSONVariant, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    skills: Mapped[list["CandidateSkill"]] = relationship(
        back_populates="profile_extraction", cascade="all, delete-orphan"
    )
    entries: Mapped[list["CandidateProfileEntry"]] = relationship(
        back_populates="profile_extraction", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('COMPLETED', 'FAILED')",
            name="ck_profile_extractions_status_valid",
        ),
        CheckConstraint("profile_version >= 1", name="ck_profile_extractions_version_pos"),
        UniqueConstraint(
            "resume_extraction_id",
            "profile_version",
            name="uq_profile_extractions_ext_version",
        ),
    )


class CandidateSkill(Base):
    """Evidence-linked candidate skill with original wording, normalized name, and review state."""

    __tablename__ = "candidate_skills"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    profile_extraction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("profile_extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resume_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_block_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("resume_evidence_blocks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    skill_taxonomy_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("skill_taxonomy.id", ondelete="SET NULL"), nullable=True, index=True
    )
    original_text: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source_snippet: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(32), nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="EXTRACTED")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    dedup_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    profile_extraction: Mapped["ProfileExtraction"] = relationship(back_populates="skills")

    __table_args__ = (
        CheckConstraint(
            "evidence_type IN ('DIRECT', 'NORMALIZED', 'INFERRED')",
            name="ck_candidate_skills_evidence_type_valid",
        ),
        CheckConstraint(
            "review_status IN ('EXTRACTED', 'UNCERTAIN', 'CORRECTED', 'CONFIRMED')",
            name="ck_candidate_skills_review_status_valid",
        ),
        UniqueConstraint(
            "profile_extraction_id", "dedup_key", name="uq_candidate_skills_extraction_dedup"
        ),
    )


class CandidateProfileEntry(Base):
    """Evidence-linked education, work experience, project, or certification entry."""

    __tablename__ = "candidate_profile_entries"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    profile_extraction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("profile_extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resume_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_block_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("resume_evidence_blocks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    organization: Mapped[str | None] = mapped_column(String(255), nullable=True)
    start_date_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    end_date_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_snippet: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(32), nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="EXTRACTED")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality_flags_json: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    dedup_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    profile_extraction: Mapped["ProfileExtraction"] = relationship(back_populates="entries")

    __table_args__ = (
        CheckConstraint(
            "entry_type IN ('education', 'experience', 'project', 'certification')",
            name="ck_candidate_profile_entries_type_valid",
        ),
        CheckConstraint(
            "evidence_type IN ('DIRECT', 'NORMALIZED', 'INFERRED')",
            name="ck_candidate_profile_entries_evidence_type_valid",
        ),
        CheckConstraint(
            "review_status IN ('EXTRACTED', 'UNCERTAIN', 'CORRECTED', 'CONFIRMED')",
            name="ck_candidate_profile_entries_review_status_valid",
        ),
        UniqueConstraint(
            "profile_extraction_id",
            "entry_type",
            "dedup_key",
            name="uq_candidate_profile_entries_ext_type_dedup",
        ),
    )


class ProfileFieldCorrection(Base):
    """Append-only history of candidate corrections and confirmations on profile items."""

    __tablename__ = "profile_field_corrections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    corrected_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_values: Mapped[dict] = mapped_column(JSONVariant, default=dict, nullable=False)
    corrected_values: Mapped[dict] = mapped_column(JSONVariant, default=dict, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "target_type IN ('skill', 'entry')",
            name="ck_profile_field_corrections_target_valid",
        ),
        CheckConstraint(
            "action IN ('CORRECTED', 'CONFIRMED')",
            name="ck_profile_field_corrections_action_valid",
        ),
    )
