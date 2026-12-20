"""PostgreSQL-backed Talent Graph nodes and provenance-tracked edges.

Revision ID: 0010_talent_graph
Revises: 0009_data_workspace
Create Date: 2026-12-21 00:35:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_talent_graph"
down_revision: str | None = "0009_data_workspace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.create_table(
        "talent_graph_nodes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("node_type", sa.String(length=32), nullable=False),
        sa.Column("canonical_key", sa.String(length=255), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("properties_json", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "node_type IN ('candidate', 'talent_record', 'skill', 'qualification', "
            "'experience', 'project', 'certification', 'employer', 'job_role', 'job_requirement')",
            name="ck_tg_nodes_type_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("node_type", "canonical_key", name="uq_tg_nodes_type_key"),
    )
    op.create_index("ix_tg_nodes_entity_id", "talent_graph_nodes", ["entity_id"])
    op.create_index("ix_tg_nodes_label", "talent_graph_nodes", ["label"])

    op.create_table(
        "talent_graph_edges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_node_id", sa.Uuid(), nullable=False),
        sa.Column("edge_type", sa.String(length=40), nullable=False),
        sa.Column("target_node_id", sa.Uuid(), nullable=False),
        sa.Column("provenance_status", sa.String(length=24), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_record_id", sa.Uuid(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("metadata_json", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "edge_type IN ('HAS_SKILL', 'RELATED_SKILL', 'HOLDS_QUALIFICATION', "
            "'WORKED_IN_ROLE', 'WORKED_AT_EMPLOYER', 'BUILT_PROJECT', "
            "'HOLDS_CERTIFICATION', 'REQUIRES_SKILL', 'PREFERS_SKILL', 'REQUIRES_QUALIFICATION')",
            name="ck_tg_edges_type_valid",
        ),
        sa.CheckConstraint(
            "provenance_status IN ('VERIFIED', 'EXPLICITLY_PROVIDED', 'EXTRACTED', 'INFERRED')",
            name="ck_tg_edges_provenance_valid",
        ),
        sa.CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_tg_edges_conf_bounds"),
        sa.ForeignKeyConstraint(["source_node_id"], ["talent_graph_nodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_node_id"], ["talent_graph_nodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_node_id",
            "edge_type",
            "target_node_id",
            "source_system",
            name="uq_tg_edges_unique",
        ),
    )
    op.create_index("ix_tg_edges_source_type", "talent_graph_edges", ["source_node_id", "edge_type"])
    op.create_index("ix_tg_edges_target_type", "talent_graph_edges", ["target_node_id", "edge_type"])
    op.create_index("ix_tg_edges_source_record_id", "talent_graph_edges", ["source_record_id"])


def downgrade() -> None:
    op.drop_index("ix_tg_edges_source_record_id", table_name="talent_graph_edges")
    op.drop_index("ix_tg_edges_target_type", table_name="talent_graph_edges")
    op.drop_index("ix_tg_edges_source_type", table_name="talent_graph_edges")
    op.drop_table("talent_graph_edges")
    op.drop_index("ix_tg_nodes_label", table_name="talent_graph_nodes")
    op.drop_index("ix_tg_nodes_entity_id", table_name="talent_graph_nodes")
    op.drop_table("talent_graph_nodes")
