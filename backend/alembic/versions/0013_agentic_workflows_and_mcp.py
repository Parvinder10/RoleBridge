"""Persistent agentic talent workflows, human approvals, and MCP invocation audit log.

Revision ID: 0013_agentic_workflows_mcp
Revises: 0012_doc_intel_credentials
Create Date: 2026-12-21 02:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_agentic_workflows_mcp"
down_revision: str | None = "0012_doc_intel_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.create_table(
        "talent_workflows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "workflow_type",
            sa.String(length=64),
            nullable=False,
            server_default="recruitment_pipeline",
        ),
        sa.Column(
            "definition_version",
            sa.String(length=32),
            nullable=False,
            server_default="1.0.0",
        ),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("job_version_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column(
            "current_step", sa.String(length=64), nullable=False, server_default="job_intake"
        ),
        sa.Column("step_order_json", json_type, nullable=False, server_default="[]"),
        sa.Column("config_json", json_type, nullable=False, server_default="{}"),
        sa.Column(
            "requirement_interpretation_json",
            json_type,
            nullable=False,
            server_default="{}",
        ),
        sa.Column("shortlist_json", json_type, nullable=False, server_default="{}"),
        sa.Column("interview_plan_json", json_type, nullable=False, server_default="{}"),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'PAUSED', 'AWAITING_APPROVAL', "
            "'APPROVED', 'REJECTED', 'COMPLETED', 'FAILED', 'CANCELLED')",
            name="ck_talent_workflows_status_valid",
        ),
        sa.CheckConstraint("version >= 1", name="ck_talent_workflows_version_pos"),
        sa.CheckConstraint("retry_count >= 0", name="ck_talent_workflows_retry_non_neg"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_version_id"], ["job_versions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_talent_workflows_job_id", "talent_workflows", ["job_id"])
    op.create_index("ix_talent_workflows_job_version_id", "talent_workflows", ["job_version_id"])
    op.create_index("ix_talent_workflows_created_by", "talent_workflows", ["created_by"])
    op.create_index("ix_talent_workflows_status", "talent_workflows", ["status"])
    op.create_index("ix_talent_workflows_correlation_id", "talent_workflows", ["correlation_id"])

    op.create_table(
        "workflow_steps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("step_name", sa.String(length=64), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("input_json", json_type, nullable=False, server_default="{}"),
        sa.Column("output_json", json_type, nullable=False, server_default="{}"),
        sa.Column("evidence_refs_json", json_type, nullable=False, server_default="[]"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED', "
            "'SKIPPED', 'AWAITING_APPROVAL')",
            name="ck_workflow_steps_status_valid",
        ),
        sa.ForeignKeyConstraint(["workflow_id"], ["talent_workflows.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_id", "step_name", name="uq_workflow_steps_wf_name"),
    )
    op.create_index("ix_workflow_steps_workflow_id", "workflow_steps", ["workflow_id"])

    op.create_table(
        "workflow_approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("action_type", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("reviewer_role", sa.String(length=32), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("requested_payload_json", json_type, nullable=False, server_default="{}"),
        sa.Column("decision_metadata_json", json_type, nullable=False, server_default="{}"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action_type IN ('SHORTLIST_APPROVAL', 'INTERVIEW_PLAN_APPROVAL', 'REQUEST_EVIDENCE')",
            name="ck_workflow_approvals_action_valid",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'EVIDENCE_REQUESTED')",
            name="ck_workflow_approvals_status_valid",
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workflow_id"], ["talent_workflows.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_approvals_workflow_id", "workflow_approvals", ["workflow_id"])
    op.create_index("ix_workflow_approvals_status", "workflow_approvals", ["status"])

    op.create_table(
        "mcp_tool_invocations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column("is_write_tool", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("redacted_args_json", json_type, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="SUCCEEDED"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('SUCCEEDED', 'DENIED', 'FAILED', 'RATE_LIMITED')",
            name="ck_mcp_invocations_status_valid",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_mcp_tool_invocations_correlation_id", "mcp_tool_invocations", ["correlation_id"]
    )
    op.create_index("ix_mcp_tool_invocations_actor_id", "mcp_tool_invocations", ["actor_id"])
    op.create_index("ix_mcp_tool_invocations_tool_name", "mcp_tool_invocations", ["tool_name"])
    op.create_index(
        "ix_mcp_tool_invocations_idempotency_key", "mcp_tool_invocations", ["idempotency_key"]
    )


def downgrade() -> None:
    op.drop_index("ix_mcp_tool_invocations_idempotency_key", table_name="mcp_tool_invocations")
    op.drop_index("ix_mcp_tool_invocations_tool_name", table_name="mcp_tool_invocations")
    op.drop_index("ix_mcp_tool_invocations_actor_id", table_name="mcp_tool_invocations")
    op.drop_index("ix_mcp_tool_invocations_correlation_id", table_name="mcp_tool_invocations")
    op.drop_table("mcp_tool_invocations")

    op.drop_index("ix_workflow_approvals_status", table_name="workflow_approvals")
    op.drop_index("ix_workflow_approvals_workflow_id", table_name="workflow_approvals")
    op.drop_table("workflow_approvals")

    op.drop_index("ix_workflow_steps_workflow_id", table_name="workflow_steps")
    op.drop_table("workflow_steps")

    op.drop_index("ix_talent_workflows_correlation_id", table_name="talent_workflows")
    op.drop_index("ix_talent_workflows_status", table_name="talent_workflows")
    op.drop_index("ix_talent_workflows_created_by", table_name="talent_workflows")
    op.drop_index("ix_talent_workflows_job_version_id", table_name="talent_workflows")
    op.drop_index("ix_talent_workflows_job_id", table_name="talent_workflows")
    op.drop_table("talent_workflows")
