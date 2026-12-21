from uuid import UUID

import mcp
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles
from app.core.rate_limit import enforce_rate_limit
from app.models.identity import RoleName
from app.models.workflows import McpToolInvocation
from app.modules.mcp_server.tools import list_tool_descriptors
from app.modules.workflows.orchestrator import (
    advance_workflow,
    cancel_workflow,
    create_workflow,
    decide_approval,
    enqueue_workflow_run,
    get_workflow_detail,
    list_workflows,
    pause_workflow,
    resume_workflow,
    retry_workflow,
)
from app.schemas.workflows import (
    McpStatusOut,
    McpToolDescriptorOut,
    McpToolInvocationOut,
    TalentWorkflowDetailOut,
    TalentWorkflowOut,
    WorkflowApprovalDecisionIn,
    WorkflowCreateIn,
)

router = APIRouter(prefix="/workflows", tags=["workflows"])


@router.get("", response_model=list[TalentWorkflowOut])
def get_workflows(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> list[TalentWorkflowOut]:
    return list_workflows(db, roles=auth.roles, limit=limit, offset=offset)


@router.post("", response_model=TalentWorkflowOut, status_code=status.HTTP_201_CREATED)
def create_new_workflow(
    payload: WorkflowCreateIn,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    _rl: None = Depends(enforce_rate_limit("ai_ops")),
    db: Session = Depends(get_db),
) -> TalentWorkflowOut:
    return create_workflow(
        db,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.get("/mcp/status", response_model=McpStatusOut)
def get_mcp_status(
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> McpStatusOut:
    _ = auth
    recent = db.scalars(
        select(McpToolInvocation).order_by(McpToolInvocation.created_at.desc()).limit(25)
    ).all()
    return McpStatusOut(
        protocol_version="2025-03-26",
        sdk_name="mcp",
        sdk_version=getattr(mcp, "__version__", "2.4.0"),
        transports=["stdio", "http-jsonrpc"],
        tools=[McpToolDescriptorOut(**t) for t in list_tool_descriptors()],
        recent_invocations=[McpToolInvocationOut.model_validate(r) for r in recent],
    )


@router.get("/{workflow_id}", response_model=TalentWorkflowDetailOut)
def get_workflow(
    workflow_id: UUID,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> TalentWorkflowDetailOut:
    return get_workflow_detail(db, workflow_id=workflow_id, roles=auth.roles)


@router.post("/{workflow_id}/run", response_model=TalentWorkflowOut)
def run_workflow_sync(
    workflow_id: UUID,
    async_mode: bool = Query(default=False),
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    _rl: None = Depends(enforce_rate_limit("ai_ops")),
    db: Session = Depends(get_db),
) -> TalentWorkflowOut:
    if async_mode and not get_settings().worker_inline_fallback_enabled:
        enqueue_workflow_run(
            db,
            workflow_id=workflow_id,
            actor_id=auth.user.id,
            actor_role=auth.primary_role,
            roles=auth.roles,
        )
        return get_workflow_detail(db, workflow_id=workflow_id, roles=auth.roles).workflow
    return advance_workflow(
        db,
        workflow_id=workflow_id,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/{workflow_id}/pause", response_model=TalentWorkflowOut)
def pause_workflow_route(
    workflow_id: UUID,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> TalentWorkflowOut:
    return pause_workflow(
        db,
        workflow_id=workflow_id,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/{workflow_id}/resume", response_model=TalentWorkflowOut)
def resume_workflow_route(
    workflow_id: UUID,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> TalentWorkflowOut:
    return resume_workflow(
        db,
        workflow_id=workflow_id,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/{workflow_id}/cancel", response_model=TalentWorkflowOut)
def cancel_workflow_route(
    workflow_id: UUID,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> TalentWorkflowOut:
    return cancel_workflow(
        db,
        workflow_id=workflow_id,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/{workflow_id}/retry", response_model=TalentWorkflowOut)
def retry_workflow_route(
    workflow_id: UUID,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> TalentWorkflowOut:
    return retry_workflow(
        db,
        workflow_id=workflow_id,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/{workflow_id}/approvals/{approval_id}/decide", response_model=TalentWorkflowOut)
def decide_workflow_approval(
    workflow_id: UUID,
    approval_id: UUID,
    payload: WorkflowApprovalDecisionIn,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> TalentWorkflowOut:
    return decide_approval(
        db,
        workflow_id=workflow_id,
        approval_id=approval_id,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )
