from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class WorkflowCreateIn(BaseModel):
    job_id: UUID
    job_version_id: UUID | None = None
    title: str | None = Field(default=None, max_length=255)
    search_mode: Literal["reranked", "hybrid", "lexical", "semantic"] = "reranked"
    top_k: int = Field(default=5, ge=1, le=20)
    require_human_approval: bool = True
    idempotency_key: str | None = Field(default=None, max_length=128)
    auto_run: bool = False
    auto_enqueue: bool = False


class WorkflowApprovalDecisionIn(BaseModel):
    decision: Literal["APPROVED", "REJECTED", "EVIDENCE_REQUESTED"]
    rationale: str = Field(min_length=10, max_length=2000)
    expected_version: int = Field(ge=1)


class WorkflowStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workflow_id: UUID
    step_name: str
    step_index: int
    status: str
    attempt: int
    input_json: dict[str, Any] = Field(default_factory=dict)
    output_json: dict[str, Any] = Field(default_factory=dict)
    evidence_refs_json: list[dict[str, Any]] = Field(default_factory=list)
    error_message: str | None
    latency_ms: int | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class WorkflowApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workflow_id: UUID
    action_type: str
    status: str
    requested_by: UUID | None
    reviewer_id: UUID | None
    reviewer_role: str | None
    rationale: str | None
    requested_payload_json: dict[str, Any] = Field(default_factory=dict)
    decision_metadata_json: dict[str, Any] = Field(default_factory=dict)
    decided_at: datetime | None
    created_at: datetime


class TalentWorkflowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workflow_type: str
    definition_version: str
    job_id: UUID
    job_version_id: UUID
    created_by: UUID
    title: str
    status: str
    current_step: str
    step_order_json: list[str] = Field(default_factory=list)
    config_json: dict[str, Any] = Field(default_factory=dict)
    requirement_interpretation_json: dict[str, Any] = Field(default_factory=dict)
    shortlist_json: dict[str, Any] = Field(default_factory=dict)
    interview_plan_json: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None
    retry_count: int
    max_retries: int
    version: int
    last_error: str | None
    correlation_id: str | None
    started_at: datetime | None
    paused_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class McpToolInvocationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    correlation_id: str
    actor_id: UUID | None
    actor_role: str
    tool_name: str
    is_write_tool: bool
    idempotency_key: str | None
    redacted_args_json: dict[str, Any] = Field(default_factory=dict)
    status: str
    error_code: str | None
    latency_ms: int
    created_at: datetime


class TalentWorkflowDetailOut(BaseModel):
    workflow: TalentWorkflowOut
    steps: list[WorkflowStepOut] = Field(default_factory=list)
    approvals: list[WorkflowApprovalOut] = Field(default_factory=list)
    recent_tool_invocations: list[McpToolInvocationOut] = Field(default_factory=list)


class McpToolDescriptorOut(BaseModel):
    name: str
    description: str
    is_write_tool: bool
    requires_human_approval: bool
    allowed_roles: list[str]


class McpStatusOut(BaseModel):
    protocol_version: str
    sdk_name: str
    sdk_version: str
    transports: list[str]
    tools: list[McpToolDescriptorOut] = Field(default_factory=list)
    recent_invocations: list[McpToolInvocationOut] = Field(default_factory=list)
