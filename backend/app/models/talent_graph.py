import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


JSON_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class TalentGraphNode(Base):
    """Canonical entity node in RoleBridge's PostgreSQL-backed Talent Graph."""

    __tablename__ = "talent_graph_nodes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    node_type: Mapped[str] = mapped_column(String(32), nullable=False)
    canonical_key: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    properties_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "node_type IN ('candidate', 'talent_record', 'skill', 'qualification', "
            "'experience', 'project', 'certification', 'employer', 'job_role', 'job_requirement')",
            name="ck_tg_nodes_type_valid",
        ),
        UniqueConstraint("node_type", "canonical_key", name="uq_tg_nodes_type_key"),
        Index("ix_tg_nodes_label", "label"),
    )


class TalentGraphEdge(Base):
    """Provenance-bearing relationship edge inside PostgreSQL."""

    __tablename__ = "talent_graph_edges"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("talent_graph_nodes.id", ondelete="CASCADE"), nullable=False
    )
    edge_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("talent_graph_nodes.id", ondelete="CASCADE"), nullable=False
    )
    provenance_status: Mapped[str] = mapped_column(String(24), nullable=False)
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_record_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "edge_type IN ('HAS_SKILL', 'RELATED_SKILL', 'HOLDS_QUALIFICATION', "
            "'WORKED_IN_ROLE', 'WORKED_AT_EMPLOYER', 'BUILT_PROJECT', "
            "'HOLDS_CERTIFICATION', 'REQUIRES_SKILL', 'PREFERS_SKILL', 'REQUIRES_QUALIFICATION')",
            name="ck_tg_edges_type_valid",
        ),
        CheckConstraint(
            "provenance_status IN ('VERIFIED', 'EXPLICITLY_PROVIDED', 'EXTRACTED', 'INFERRED')",
            name="ck_tg_edges_provenance_valid",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_tg_edges_conf_bounds",
        ),
        UniqueConstraint(
            "source_node_id",
            "edge_type",
            "target_node_id",
            "source_system",
            name="uq_tg_edges_unique",
        ),
        Index("ix_tg_edges_source_type", "source_node_id", "edge_type"),
        Index("ix_tg_edges_target_type", "target_node_id", "edge_type"),
    )
