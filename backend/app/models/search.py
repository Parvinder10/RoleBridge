import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator, UserDefinedType

from app.core.database import Base

JSONVariant = JSON().with_variant(JSONB(), "postgresql")
TSVectorVariant = Text().with_variant(TSVECTOR(), "postgresql")


class _PGVector384(UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **kw) -> str:
        return "VECTOR(384)"


class Vector384(TypeDecorator):
    """Stores 384-dim vectors as pgvector VECTOR(384) on PostgreSQL and JSON text on SQLite."""

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(_PGVector384())
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if dialect.name == "postgresql":
            return "[" + ",".join(str(float(x)) for x in value) + "]"
        return json.dumps([float(x) for x in value])

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, list):
            return [float(x) for x in value]
        s = str(value).strip()
        if s.startswith("[") and s.endswith("]"):
            return json.loads(s)
        return None


def utcnow() -> datetime:
    return datetime.now(UTC)


class CandidateSearchDocument(Base):
    """Searchable projection of a candidate's latest verified structured profile."""

    __tablename__ = "candidate_search_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("candidates.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    profile_extraction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("profile_extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resume_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    weighted_skills_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    weighted_titles_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    weighted_details_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    searchable_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    search_tsv: Mapped[str | None] = mapped_column(TSVectorVariant, nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector384(), nullable=True)
    embedding_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_status: Mapped[str] = mapped_column(String(32), nullable=False, default="MISSING")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "embedding_status IN ('READY', 'MISSING', 'FAILED')",
            name="ck_candidate_search_docs_emb_status",
        ),
    )


class SearchRun(Base):
    """Audit and observability record for recruiter candidate searches."""

    __tablename__ = "search_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_query: Mapped[dict] = mapped_column(JSONVariant, default=dict, nullable=False)
    retrieval_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    total_results: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    semantic_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "retrieval_mode IN ('lexical', 'semantic', 'hybrid', 'reranked')",
            name="ck_search_runs_mode_valid",
        ),
    )
