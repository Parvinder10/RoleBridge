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
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

JSON_VARIANT = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class DataContract(Base):
    """Versioned schema contract for core RoleBridge recruitment and evidence entities."""

    __tablename__ = "data_contracts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    compatibility_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="BACKWARD")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
    schema_json: Mapped[dict[str, Any]] = mapped_column(JSON_VARIANT, nullable=False, default=dict)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "entity_type IN ('candidate', 'job', 'application', 'skill', 'credential', 'evidence')",
            name="ck_data_contracts_entity_valid",
        ),
        CheckConstraint(
            "compatibility_mode IN ('BACKWARD', 'STRICT')",
            name="ck_data_contracts_compat_valid",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'DEPRECATED')",
            name="ck_data_contracts_status_valid",
        ),
        CheckConstraint("version >= 1", name="ck_data_contracts_version_pos"),
        UniqueConstraint(
            "tenant_key", "entity_type", "version", name="uq_data_contracts_tenant_entity_ver"
        ),
    )


class DataLineageEvent(Base):
    """Traceable transformation lineage from source document/batch row to targets."""

    __tablename__ = "data_lineage_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    source_row_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    transformation_stage: Mapped[str] = mapped_column(String(32), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    contract_entity: Mapped[str | None] = mapped_column(String(32), nullable=True)
    contract_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="SUCCEEDED")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "transformation_stage IN "
            "('RAW_INGEST', 'CONTRACT_VALIDATED', 'NORMALIZED', "
            "'INDEX_SYNCED', 'GRAPH_SYNCED', 'WEBHOOK_INGEST')",
            name="ck_data_lineage_stage_valid",
        ),
        CheckConstraint(
            "status IN ('SUCCEEDED', 'REJECTED', 'FAILED')",
            name="ck_data_lineage_status_valid",
        ),
        Index("ix_data_lineage_tenant_created", "tenant_key", "created_at"),
        Index("ix_data_lineage_target", "target_type", "target_id"),
    )


class IntegrationConnection(Base):
    """Configured external integration adapter metadata (env/vault secret refs only)."""

    __tablename__ = "integration_connections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    provider_key: Mapped[str] = mapped_column(String(64), nullable=False)
    adapter_type: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str] = mapped_column(String(150), nullable=False)
    endpoint_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    auth_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="hmac_webhook")
    secret_env_var: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON_VARIANT, nullable=False, default=dict)
    last_status: Mapped[str] = mapped_column(String(32), nullable=False, default="UNCONFIGURED")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "adapter_type IN "
            "('ats_rest', 'webhook_inbound', 'webhook_outbound', 'storage', 'registry')",
            name="ck_integrations_adapter_type_valid",
        ),
        UniqueConstraint("tenant_key", "provider_key", name="uq_integrations_tenant_provider"),
    )


class WebhookDelivery(Base):
    """Idempotent inbound webhook delivery & replay-protection log."""

    __tablename__ = "webhook_deliveries"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    provider_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    delivery_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    signature_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PROCESSED")
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    records_affected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('PROCESSED', 'REJECTED', 'DUPLICATE_REPLAY', 'FAILED')",
            name="ck_webhook_deliveries_status_valid",
        ),
        UniqueConstraint(
            "tenant_key", "provider_key", "delivery_id", name="uq_webhook_provider_delivery"
        ),
    )
