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


class ResumeExtraction(Base):
    """Versioned extraction record for a validated resume; never overwrites prior runs."""

    __tablename__ = "resume_extractions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    resume_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    extractor_name: Mapped[str] = mapped_column(String(64), nullable=False)
    extractor_version: Mapped[str] = mapped_column(String(32), nullable=False)
    extraction_method: Mapped[str] = mapped_column(String(32), nullable=False, default="pdf_text")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality_flags_json: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    diagnostics_json: Mapped[dict] = mapped_column(JSONVariant, nullable=False, default=dict)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    blocks: Mapped[list["ResumeEvidenceBlock"]] = relationship(
        back_populates="extraction",
        cascade="all, delete-orphan",
        order_by="ResumeEvidenceBlock.block_index.asc()",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'COMPLETED', 'FAILED')",
            name="ck_resume_extractions_status_valid",
        ),
        CheckConstraint("extraction_version >= 1", name="ck_resume_extractions_version_pos"),
        UniqueConstraint(
            "resume_id", "extraction_version", name="uq_resume_extractions_resume_version"
        ),
    )


class ResumeEvidenceBlock(Base):
    """Immutable original extracted text anchored to a resume page or document block."""

    __tablename__ = "resume_evidence_blocks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("resume_extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resume_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    block_index: Mapped[int] = mapped_column(Integer, nullable=False)
    block_type: Mapped[str] = mapped_column(String(32), nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(32), nullable=False, default="pdf_text")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    section_hint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    extraction: Mapped["ResumeExtraction"] = relationship(back_populates="blocks")
    corrections: Mapped[list["ResumeEvidenceCorrection"]] = relationship(
        back_populates="evidence_block",
        cascade="all, delete-orphan",
        order_by="ResumeEvidenceCorrection.created_at.desc()",
    )

    __table_args__ = (
        CheckConstraint(
            "block_type IN ('page', 'paragraph', 'table')",
            name="ck_resume_evidence_blocks_type_valid",
        ),
        UniqueConstraint(
            "extraction_id", "block_index", name="uq_resume_evidence_blocks_extraction_idx"
        ),
    )


class ResumeEvidenceCorrection(Base):
    """Candidate-submitted corrections stored separately from immutable raw_text."""

    __tablename__ = "resume_evidence_corrections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    evidence_block_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("resume_evidence_blocks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    corrected_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    corrected_text: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    evidence_block: Mapped["ResumeEvidenceBlock"] = relationship(back_populates="corrections")
