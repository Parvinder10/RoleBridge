import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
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


class SkillTaxonomy(Base):
    """Canonical skill taxonomy seeded from O*NET v29.0 with full provenance."""

    __tablename__ = "skill_taxonomy"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    canonical_name: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    onet_element_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    aliases: Mapped[list[str]] = mapped_column(JSONVariant, default=list, nullable=False)
    related_skill_ids: Mapped[list[str]] = mapped_column(JSONVariant, default=list, nullable=False)
    source_dataset: Mapped[str] = mapped_column(String(64), default="onet", nullable=False)
    source_version: Mapped[str] = mapped_column(String(32), default="29.0", nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    versions: Mapped[list["JobVersion"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        order_by="JobVersion.version_number.desc()",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'open', 'closed', 'archived')",
            name="ck_jobs_status_valid",
        ),
    )


class JobVersion(Base):
    """Immutable once is_published=True. Edits after publish must create a new version."""

    __tablename__ = "job_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    department: Mapped[str | None] = mapped_column(String(150), nullable=True)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    description_text: Mapped[str] = mapped_column(Text, nullable=False)
    is_published: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    job: Mapped["Job"] = relationship(back_populates="versions")
    requirements: Mapped[list["JobRequirement"]] = relationship(
        back_populates="job_version", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("job_id", "version_number", name="uq_job_versions_job_version"),
        CheckConstraint("version_number >= 1", name="ck_job_versions_positive_version"),
    )


class JobRequirement(Base):
    __tablename__ = "job_requirements"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("job_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    skill_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("skill_taxonomy.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    requirement_type: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    min_years: Mapped[float | None] = mapped_column(Numeric(4, 1), nullable=True)
    specification: Mapped[dict] = mapped_column(JSONVariant, default=dict, nullable=False)

    job_version: Mapped["JobVersion"] = relationship(back_populates="requirements")
    skill: Mapped["SkillTaxonomy | None"] = relationship()

    __table_args__ = (
        CheckConstraint(
            "requirement_type IN "
            "('skill', 'experience', 'education', 'certification', 'work_auth')",
            name="ck_job_requirements_type_valid",
        ),
        CheckConstraint(
            "priority IN ('required', 'preferred')",
            name="ck_job_requirements_priority_valid",
        ),
    )
