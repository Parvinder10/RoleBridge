"""Versioned data contracts, lineage observability, and integration/webhook models.

Revision ID: 0014_data_eng_integrations
Revises: 0013_agentic_workflows_mcp
Create Date: 2026-12-21 03:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014_data_eng_integrations"
down_revision: str | None = "0013_agentic_workflows_mcp"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.create_table(
        "data_contracts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "compatibility_mode", sa.String(length=24), nullable=False, server_default="BACKWARD"
        ),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="ACTIVE"),
        sa.Column("schema_json", json_type, nullable=False, server_default="{}"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "entity_type IN ('candidate', 'job', 'application', 'skill', 'credential', 'evidence')",
            name="ck_data_contracts_entity_valid",
        ),
        sa.CheckConstraint(
            "compatibility_mode IN ('BACKWARD', 'STRICT')",
            name="ck_data_contracts_compat_valid",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'DEPRECATED')",
            name="ck_data_contracts_status_valid",
        ),
        sa.CheckConstraint("version >= 1", name="ck_data_contracts_version_pos"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_key", "entity_type", "version", name="uq_data_contracts_tenant_entity_ver"
        ),
    )
    op.create_index("ix_data_contracts_entity_type", "data_contracts", ["entity_type"])

    op.create_table(
        "data_lineage_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.String(length=128), nullable=False),
        sa.Column("source_row_ref", sa.String(length=128), nullable=True),
        sa.Column("transformation_stage", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("contract_entity", sa.String(length=32), nullable=True),
        sa.Column("contract_version", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="SUCCEEDED"),
        sa.Column("metadata_json", json_type, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "transformation_stage IN "
            "('RAW_INGEST', 'CONTRACT_VALIDATED', 'NORMALIZED', 'INDEX_SYNCED', 'GRAPH_SYNCED', 'WEBHOOK_INGEST')",
            name="ck_data_lineage_stage_valid",
        ),
        sa.CheckConstraint(
            "status IN ('SUCCEEDED', 'REJECTED', 'FAILED')",
            name="ck_data_lineage_status_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_data_lineage_events_source_id", "data_lineage_events", ["source_id"])
    op.create_index("ix_data_lineage_events_target_id", "data_lineage_events", ["target_id"])
    op.create_index(
        "ix_data_lineage_tenant_created", "data_lineage_events", ["tenant_key", "created_at"]
    )
    op.create_index("ix_data_lineage_target", "data_lineage_events", ["target_type", "target_id"])

    op.create_table(
        "integration_connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("provider_key", sa.String(length=64), nullable=False),
        sa.Column("adapter_type", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=150), nullable=False),
        sa.Column("endpoint_url", sa.String(length=512), nullable=True),
        sa.Column("auth_mode", sa.String(length=32), nullable=False, server_default="hmac_webhook"),
        sa.Column("secret_env_var", sa.String(length=128), nullable=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("config_json", json_type, nullable=False, server_default="{}"),
        sa.Column(
            "last_status", sa.String(length=32), nullable=False, server_default="UNCONFIGURED"
        ),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "adapter_type IN ('ats_rest', 'webhook_inbound', 'webhook_outbound', 'storage', 'registry')",
            name="ck_integrations_adapter_type_valid",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_key", "provider_key", name="uq_integrations_tenant_provider"),
    )

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("provider_key", sa.String(length=64), nullable=False),
        sa.Column("delivery_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("signature_valid", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PROCESSED"),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("records_affected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PROCESSED', 'REJECTED', 'DUPLICATE_REPLAY', 'FAILED')",
            name="ck_webhook_deliveries_status_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_key", "provider_key", "delivery_id", name="uq_webhook_provider_delivery"
        ),
    )
    op.create_index("ix_webhook_deliveries_provider_key", "webhook_deliveries", ["provider_key"])


def downgrade() -> None:
    op.drop_index("ix_webhook_deliveries_provider_key", table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")
    op.drop_table("integration_connections")
    op.drop_index("ix_data_lineage_target", table_name="data_lineage_events")
    op.drop_index("ix_data_lineage_tenant_created", table_name="data_lineage_events")
    op.drop_index("ix_data_lineage_events_target_id", table_name="data_lineage_events")
    op.drop_index("ix_data_lineage_events_source_id", table_name="data_lineage_events")
    op.drop_table("data_lineage_events")
    op.drop_index("ix_data_contracts_entity_type", table_name="data_contracts")
    op.drop_table("data_contracts")
