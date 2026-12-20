from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

EvalType = Literal["retrieval", "rag", "agent"]
DatasetSourceKind = Literal["synthetic", "real"]
FeedbackTargetType = Literal["evaluation_run", "workflow_summary", "search_result", "rag_output"]
FeedbackVerdict = Literal[
    "HELPFUL",
    "INACCURATE",
    "UNSUPPORTED_CLAIM",
    "MISSING_EVIDENCE",
    "RANKING_MISMATCH",
    "NEEDS_CORRECTION",
]
FeedbackReviewDecision = Literal["ACKNOWLEDGED", "APPLIED_TO_BENCHMARK", "DISMISSED"]


class AiEvaluationDatasetCreateIn(BaseModel):
    dataset_key: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9_-]+$")
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    eval_type: EvalType
    source_kind: DatasetSourceKind = "real"
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    cases: dict[str, Any] = Field(default_factory=dict)


class AiEvaluationDatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_key: str
    dataset_key: str
    version: str
    eval_type: str
    source_kind: str
    title: str
    description: str | None
    content_hash: str
    is_active: bool
    created_at: datetime


class ExecuteEvalRunIn(BaseModel):
    eval_type: EvalType
    dataset_key: str | None = Field(default=None, max_length=80)
    dataset_version: str | None = Field(default=None, max_length=32)
    provider_key: str | None = Field(default=None, max_length=64)
    baseline_run_id: UUID | None = None


class AiEvaluationRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_key: str
    dataset_id: UUID | None
    eval_type: str
    dataset_key: str
    dataset_version: str
    source_kind: str
    model_provider: str
    model_name: str
    model_version: str
    status: str
    regression_detected: bool
    baseline_run_id: UUID | None
    metrics_json: dict[str, Any] = Field(default_factory=dict)
    regression_deltas_json: dict[str, Any] = Field(default_factory=dict)
    case_results_json: list[dict[str, Any]] = Field(default_factory=list)
    duration_ms: int
    created_at: datetime


class ModelInvocationLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_key: str
    operation_type: str
    provider_key: str
    model_name: str
    model_version: str
    status: str
    fallback_used: bool
    structured_output_valid: bool
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float | None
    error_code: str | None
    error_message: str | None
    workflow_id: UUID | None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AiHumanFeedbackCreateIn(BaseModel):
    target_type: FeedbackTargetType
    target_id: str = Field(min_length=2, max_length=128)
    evaluation_run_id: UUID | None = None
    verdict: FeedbackVerdict
    correction_note: str = Field(min_length=5, max_length=1000)
    expected_evidence_ids: list[str] = Field(default_factory=list, max_length=25)


class AiHumanFeedbackReviewIn(BaseModel):
    decision: FeedbackReviewDecision


class AiHumanFeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_key: str
    target_type: str
    target_id: str
    evaluation_run_id: UUID | None
    verdict: str
    correction_note: str
    expected_evidence_ids_json: list[str] = Field(default_factory=list)
    review_status: str
    submitted_role: str
    reviewed_at: datetime | None
    created_at: datetime


class ProviderHealthOut(BaseModel):
    provider_key: str
    model_name: str
    model_version: str
    configured: bool
    pricing_configured: bool
    timeout_seconds: float
    max_retries: int
    fallback_provider: str
    recent_invocations: int
    recent_fallback_rate: float
    recent_avg_latency_ms: float


class ProviderProbeIn(BaseModel):
    provider_key: str = Field(default="deterministic_local", max_length=64)
    simulate_failure: bool = False


class MLOpsOverviewOut(BaseModel):
    tenant_key: str
    latest_runs: dict[str, AiEvaluationRunOut] = Field(default_factory=dict)
    providers: list[ProviderHealthOut] = Field(default_factory=list)
    telemetry_summary: dict[str, Any] = Field(default_factory=dict)
    pending_feedback_count: int
    auto_training_enabled: bool = False
    governance_note: str
