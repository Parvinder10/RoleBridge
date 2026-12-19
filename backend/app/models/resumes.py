import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class Resume(Base):
    """Candidate resume upload metadata (raw file bytes live in private StorageBackend)."""

    __tablename__ = "resumes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    detected_file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    declared_mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="UPLOADED")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failure_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "detected_file_type IN ('pdf', 'docx', 'unknown')",
            name="ck_resumes_file_type_valid",
        ),
        CheckConstraint(
            "status IN ('UPLOADED', 'VALIDATED', 'REJECTED', 'DELETED')",
            name="ck_resumes_status_valid",
        ),
        CheckConstraint("file_size_bytes >= 0", name="ck_resumes_size_non_negative"),
        Index("ix_resumes_candidate_checksum", "candidate_id", "sha256_checksum"),
        Index("ix_resumes_candidate_status", "candidate_id", "status"),
        Index(
            "ix_resumes_one_active_per_candidate",
            "candidate_id",
            unique=True,
            postgresql_where=text("is_active = true AND deleted_at IS NULL"),
        ),
    )
