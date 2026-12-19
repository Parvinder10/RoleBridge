import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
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


class CandidateAssessment(Base):
    """Versioned deterministic eligibility assessment for a candidate against a job version."""

    __tablename__ = "candidate_assessments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="RESTRICT"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False
    )
    job_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("job_versions.id", ondelete="RESTRICT"), nullable=False
    )
    profile_extraction_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("profile_extractions.id", ondelete="SET NULL"), nullable=True
    )
    resume_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True
    )
    assessment_version: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    overall_status: Mapped[str] = mapped_column(String(32), nullable=False)
    required_met_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    required_missing_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    required_unmet_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    preferred_met_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    human_review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING_REVIEW"
    )
    reviewed_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    review_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    evaluated_by: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    criterion_results: Mapped[list["AssessmentCriterionResult"]] = relationship(
        back_populates="assessment",
        cascade="all, delete-orphan",
        order_by="AssessmentCriterionResult.id.asc()",
    )
    reviews: Mapped[list["AssessmentReview"]] = relationship(
        back_populates="assessment",
        cascade="all, delete-orphan",
        order_by="AssessmentReview.created_at.asc()",
    )

    __table_args__ = (
        UniqueConstraint(
            "candidate_id",
            "job_version_id",
            "assessment_version",
            name="uq_candidate_assessments_version",
        ),
        CheckConstraint("assessment_version >= 1", name="ck_candidate_assessments_pos_ver"),
        CheckConstraint("review_version >= 1", name="ck_candidate_assessments_pos_rev_ver"),
        CheckConstraint(
            "overall_status IN ('ELIGIBLE', 'NOT_ELIGIBLE', 'INSUFFICIENT_EVIDENCE')",
            name="ck_candidate_assessments_overall_status",
        ),
        CheckConstraint(
            "human_review_status IN ('PENDING_REVIEW', 'APPROVED', 'HOLD', 'OVERRIDDEN')",
            name="ck_candidate_assessments_review_status",
        ),
        CheckConstraint(
            "reviewed_decision IS NULL OR "
            "reviewed_decision IN ('ELIGIBLE', 'NOT_ELIGIBLE', 'INSUFFICIENT_EVIDENCE')",
            name="ck_candidate_assessments_reviewed_decision",
        ),
        Index(
            "ix_candidate_assessments_job_cand_ver",
            "job_version_id",
            "candidate_id",
            "assessment_version",
        ),
        Index("ix_candidate_assessments_cand_created", "candidate_id", "created_at"),
        Index("ix_candidate_assessments_review_status", "human_review_status"),
    )


class AssessmentCriterionResult(Base):
    """Per-requirement deterministic evaluation outcome with immutable evidence snapshots."""

    __tablename__ = "assessment_criterion_results"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assessment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidate_assessments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    job_requirement_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("job_requirements.id", ondelete="RESTRICT"), nullable=False
    )
    requirement_snapshot: Mapped[dict] = mapped_column(JSONVariant, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_refs: Mapped[list[dict]] = mapped_column(JSONVariant, nullable=False, default=list)
    missing_information: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list
    )
    candidate_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    internal_explanation: Mapped[str] = mapped_column(Text, nullable=False)

    assessment: Mapped["CandidateAssessment"] = relationship(back_populates="criterion_results")

    __table_args__ = (
        CheckConstraint(
            "status IN ('ELIGIBLE', 'NOT_ELIGIBLE', 'INSUFFICIENT_EVIDENCE')",
            name="ck_assessment_criterion_status",
        ),
    )


class AssessmentReview(Base):
    """Append-only human review history for candidate assessments."""

    __tablename__ = "assessment_reviews"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assessment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidate_assessments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    reviewer_role: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_review_status: Mapped[str] = mapped_column(String(32), nullable=False)
    new_review_status: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    assessment: Mapped["CandidateAssessment"] = relationship(back_populates="reviews")

    __table_args__ = (
        CheckConstraint(
            "action IN ('APPROVED', 'HOLD', 'OVERRIDDEN')",
            name="ck_assessment_reviews_action",
        ),
    )
