"""AI Evaluation datasets, reproducible runs, model telemetry, and human feedback.

Revision ID: 0015_ai_eval_mlops
Revises: 0014_data_eng_integrations
Create Date: 2026-12-21 04:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015_ai_eval_mlops"
down_revision: str | None = "0014_data_eng_integrations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()

    op.create_table(
        "ai_evaluation_datasets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("dataset_key", sa.String(length=80), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False, server_default="1.0.0"),
        sa.Column("eval_type", sa.String(length=24), nullable=False),
        sa.Column("source_kind", sa.String(length=24), nullable=False, server_default="synthetic"),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("cases_json", json_type, nullable=False, server_default="{}"),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "eval_type IN ('retrieval', 'rag', 'agent')",
            name="ck_ai_eval_dataset_type_valid",
        ),
        sa.CheckConstraint(
            "source_kind IN ('synthetic', 'real')",
            name="ck_ai_eval_dataset_source_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_key",
            "dataset_key",
            "version",
            name="uq_ai_eval_dataset_tenant_key_ver",
        ),
    )
    op.create_index(
        "ix_ai_eval_datasets_tenant_type",
        "ai_evaluation_datasets",
        ["tenant_key", "eval_type"],
        unique=False,
    )

    op.create_table(
        "ai_evaluation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("eval_type", sa.String(length=24), nullable=False),
        sa.Column("dataset_key", sa.String(length=80), nullable=False),
        sa.Column("dataset_version", sa.String(length=32), nullable=False),
        sa.Column("source_kind", sa.String(length=24), nullable=False),
        sa.Column("model_provider", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="COMPLETED"),
        sa.Column("regression_detected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("baseline_run_id", sa.Uuid(), nullable=True),
        sa.Column("metrics_json", json_type, nullable=False, server_default="{}"),
        sa.Column("regression_deltas_json", json_type, nullable=False, server_default="{}"),
        sa.Column("case_results_json", json_type, nullable=False, server_default="[]"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("executed_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["ai_evaluation_datasets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["baseline_run_id"], ["ai_evaluation_runs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["executed_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "eval_type IN ('retrieval', 'rag', 'agent')",
            name="ck_ai_eval_run_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('COMPLETED', 'FAILED')",
            name="ck_ai_eval_run_status_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ai_eval_runs_tenant_created",
        "ai_evaluation_runs",
        ["tenant_key", "eval_type", "created_at"],
        unique=False,
    )

    op.create_table(
        "model_invocation_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("operation_type", sa.String(length=48), nullable=False),
        sa.Column("provider_key", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="SUCCEEDED"),
        sa.Column("fallback_used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "structured_output_valid", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=300), nullable=True),
        sa.Column("workflow_id", sa.Uuid(), nullable=True),
        sa.Column("metadata_json", json_type, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('SUCCEEDED', 'FALLBACK_USED', 'FAILED')",
            name="ck_model_invoc_status_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_model_invoc_tenant_created",
        "model_invocation_logs",
        ["tenant_key", "created_at"],
        unique=False,
    )

    op.create_table(
        "ai_human_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_key", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("evaluation_run_id", sa.Uuid(), nullable=True),
        sa.Column("verdict", sa.String(length=32), nullable=False),
        sa.Column("correction_note", sa.Text(), nullable=False),
        sa.Column("expected_evidence_ids_json", json_type, nullable=False, server_default="[]"),
        sa.Column(
            "review_status", sa.String(length=32), nullable=False, server_default="PENDING_REVIEW"
        ),
        sa.Column("submitted_by", sa.Uuid(), nullable=True),
        sa.Column("submitted_role", sa.String(length=32), nullable=False),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["evaluation_run_id"], ["ai_evaluation_runs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["submitted_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "target_type IN ('evaluation_run', 'workflow_summary', 'search_result', 'rag_output')",
            name="ck_ai_feedback_target_valid",
        ),
        sa.CheckConstraint(
            "verdict IN ('HELPFUL', 'INACCURATE', 'UNSUPPORTED_CLAIM', "
            "'MISSING_EVIDENCE', 'RANKING_MISMATCH', 'NEEDS_CORRECTION')",
            name="ck_ai_feedback_verdict_valid",
        ),
        sa.CheckConstraint(
            "review_status IN "
            "('PENDING_REVIEW', 'ACKNOWLEDGED', 'APPLIED_TO_BENCHMARK', 'DISMISSED')",
            name="ck_ai_feedback_review_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ai_feedback_tenant_status",
        "ai_human_feedback",
        ["tenant_key", "review_status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_ai_feedback_tenant_status", table_name="ai_human_feedback")
    op.drop_table("ai_human_feedback")
    op.drop_index("ix_model_invoc_tenant_created", table_name="model_invocation_logs")
    op.drop_table("model_invocation_logs")
    op.drop_index("ix_ai_eval_runs_tenant_created", table_name="ai_evaluation_runs")
    op.drop_table("ai_evaluation_runs")
    op.drop_index("ix_ai_eval_datasets_tenant_type", table_name="ai_evaluation_datasets")
    op.drop_table("ai_evaluation_datasets")
