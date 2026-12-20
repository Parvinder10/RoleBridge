import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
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


class AiEvaluationDataset(Base):
    """Versioned evaluation datasets explicitly labeled as synthetic or real."""

    __tablename__ = "ai_evaluation_datasets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    dataset_key: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    eval_type: Mapped[str] = mapped_column(String(24), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(24), nullable=False, default="synthetic")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    cases_json: Mapped[dict[str, Any]] = mapped_column(JSON_VARIANT, nullable=False, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "eval_type IN ('retrieval', 'rag', 'agent')",
            name="ck_ai_eval_dataset_type_valid",
        ),
        CheckConstraint(
            "source_kind IN ('synthetic', 'real')",
            name="ck_ai_eval_dataset_source_valid",
        ),
        UniqueConstraint(
            "tenant_key",
            "dataset_key",
            "version",
            name="uq_ai_eval_dataset_tenant_key_ver",
        ),
        Index("ix_ai_eval_datasets_tenant_type", "tenant_key", "eval_type"),
    )


class AiEvaluationRun(Base):
    """Reproducible AI evaluation run with baseline regression comparison."""

    __tablename__ = "ai_evaluation_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ai_evaluation_datasets.id", ondelete="SET NULL"), nullable=True
    )
    eval_type: Mapped[str] = mapped_column(String(24), nullable=False)
    dataset_key: Mapped[str] = mapped_column(String(80), nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(32), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    model_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="COMPLETED")
    regression_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    baseline_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ai_evaluation_runs.id", ondelete="SET NULL"), nullable=True
    )
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON_VARIANT, nullable=False, default=dict)
    regression_deltas_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )
    case_results_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    executed_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "eval_type IN ('retrieval', 'rag', 'agent')",
            name="ck_ai_eval_run_type_valid",
        ),
        CheckConstraint(
            "status IN ('COMPLETED', 'FAILED')",
            name="ck_ai_eval_run_status_valid",
        ),
        Index("ix_ai_eval_runs_tenant_created", "tenant_key", "eval_type", "created_at"),
    )


class ModelInvocationLog(Base):
    """PII-free MLOps observability telemetry for model/provider invocations."""

    __tablename__ = "model_invocation_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    operation_type: Mapped[str] = mapped_column(String(48), nullable=False)
    provider_key: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="SUCCEEDED")
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    structured_output_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(300), nullable=True)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('SUCCEEDED', 'FALLBACK_USED', 'FAILED')",
            name="ck_model_invoc_status_valid",
        ),
        Index("ix_model_invoc_tenant_created", "tenant_key", "created_at"),
    )


class AiHumanFeedback(Base):
    """Auditable human reviewer feedback and evidence corrections (no auto-training)."""

    __tablename__ = "ai_human_feedback"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_key: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    evaluation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ai_evaluation_runs.id", ondelete="SET NULL"), nullable=True
    )
    verdict: Mapped[str] = mapped_column(String(32), nullable=False)
    correction_note: Mapped[str] = mapped_column(Text, nullable=False)
    expected_evidence_ids_json: Mapped[list[str]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING_REVIEW")
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    submitted_role: Mapped[str] = mapped_column(String(32), nullable=False)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "target_type IN ('evaluation_run', 'workflow_summary', 'search_result', 'rag_output')",
            name="ck_ai_feedback_target_valid",
        ),
        CheckConstraint(
            "verdict IN ('HELPFUL', 'INACCURATE', 'UNSUPPORTED_CLAIM', "
            "'MISSING_EVIDENCE', 'RANKING_MISMATCH', 'NEEDS_CORRECTION')",
            name="ck_ai_feedback_verdict_valid",
        ),
        CheckConstraint(
            "review_status IN "
            "('PENDING_REVIEW', 'ACKNOWLEDGED', 'APPLIED_TO_BENCHMARK', 'DISMISSED')",
            name="ck_ai_feedback_review_valid",
        ),
        Index("ix_ai_feedback_tenant_status", "tenant_key", "review_status", "created_at"),
    )
