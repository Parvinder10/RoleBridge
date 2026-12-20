import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles
from app.core.errors import AppError
from app.core.rate_limit import enforce_rate_limit
from app.models.identity import RoleName
from app.models.mlops import AiHumanFeedback
from app.modules.mlops.datasets import create_eval_dataset, ensure_default_eval_datasets
from app.modules.mlops.service import (
    execute_evaluation_run,
    get_mlops_overview,
    list_evaluation_runs,
    list_invocation_logs,
    probe_model_provider,
    review_human_feedback,
    submit_human_feedback,
)
from app.schemas.mlops import (
    AiEvaluationDatasetCreateIn,
    AiEvaluationDatasetOut,
    AiEvaluationRunOut,
    AiHumanFeedbackCreateIn,
    AiHumanFeedbackOut,
    AiHumanFeedbackReviewIn,
    ExecuteEvalRunIn,
    MLOpsOverviewOut,
    ModelInvocationLogOut,
    ProviderProbeIn,
)

router = APIRouter(prefix="/mlops", tags=["ai-evaluation-mlops"])

_TENANT_RE = re.compile(r"^[a-z0-9_-]{1,64}$")


def _resolve_tenant(x_tenant_key: str | None = Header(default=None)) -> str:
    if not x_tenant_key or not x_tenant_key.strip():
        return "default"
    val = x_tenant_key.strip()
    if not _TENANT_RE.match(val):
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_TENANT_KEY",
            "X-Tenant-Key must match ^[a-z0-9_-]{1,64}$.",
        )
    return val


@router.get("/overview", response_model=MLOpsOverviewOut)
def get_overview(
    tenant_key: str = Depends(_resolve_tenant),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> MLOpsOverviewOut:
    return get_mlops_overview(db, tenant_key=tenant_key)


@router.get("/datasets", response_model=list[AiEvaluationDatasetOut])
def get_datasets(
    tenant_key: str = Depends(_resolve_tenant),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> list[AiEvaluationDatasetOut]:
    rows = ensure_default_eval_datasets(db, tenant_key=tenant_key)
    return [AiEvaluationDatasetOut.model_validate(r) for r in rows]


@router.post(
    "/datasets",
    response_model=AiEvaluationDatasetOut,
    status_code=status.HTTP_201_CREATED,
)
def register_dataset(
    payload: AiEvaluationDatasetCreateIn,
    tenant_key: str = Depends(_resolve_tenant),
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> AiEvaluationDatasetOut:
    return create_eval_dataset(db, payload=payload, actor_id=auth.user.id, tenant_key=tenant_key)


@router.get("/runs", response_model=list[AiEvaluationRunOut])
def get_runs(
    eval_type: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=200),
    tenant_key: str = Depends(_resolve_tenant),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> list[AiEvaluationRunOut]:
    return list_evaluation_runs(db, tenant_key=tenant_key, eval_type=eval_type, limit=limit)


@router.post(
    "/runs/execute",
    response_model=AiEvaluationRunOut,
    status_code=status.HTTP_201_CREATED,
)
def run_evaluation(
    payload: ExecuteEvalRunIn,
    tenant_key: str = Depends(_resolve_tenant),
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    _rl: None = Depends(enforce_rate_limit("ai_ops")),
    db: Session = Depends(get_db),
) -> AiEvaluationRunOut:
    return execute_evaluation_run(
        db,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        tenant_key=tenant_key,
    )


@router.get("/invocations", response_model=list[ModelInvocationLogOut])
def get_invocations(
    limit: int = Query(default=50, ge=1, le=200),
    tenant_key: str = Depends(_resolve_tenant),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> list[ModelInvocationLogOut]:
    return list_invocation_logs(db, tenant_key=tenant_key, limit=limit)


@router.post("/providers/probe")
def probe_provider(
    payload: ProviderProbeIn,
    tenant_key: str = Depends(_resolve_tenant),
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    _rl: None = Depends(enforce_rate_limit("ai_ops")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return probe_model_provider(
        db,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        tenant_key=tenant_key,
    )


@router.get("/feedback", response_model=list[AiHumanFeedbackOut])
def list_feedback(
    limit: int = Query(default=50, ge=1, le=200),
    tenant_key: str = Depends(_resolve_tenant),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> list[AiHumanFeedbackOut]:
    rows = db.scalars(
        select(AiHumanFeedback)
        .where(AiHumanFeedback.tenant_key == tenant_key)
        .order_by(AiHumanFeedback.created_at.desc())
        .limit(limit)
    ).all()
    return [AiHumanFeedbackOut.model_validate(r) for r in rows]


@router.post(
    "/feedback",
    response_model=AiHumanFeedbackOut,
    status_code=status.HTTP_201_CREATED,
)
def create_feedback(
    payload: AiHumanFeedbackCreateIn,
    tenant_key: str = Depends(_resolve_tenant),
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> AiHumanFeedbackOut:
    return submit_human_feedback(
        db,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        tenant_key=tenant_key,
    )


@router.post("/feedback/{feedback_id}/review", response_model=AiHumanFeedbackOut)
def decide_feedback(
    feedback_id: UUID,
    payload: AiHumanFeedbackReviewIn,
    tenant_key: str = Depends(_resolve_tenant),
    auth: AuthContext = Depends(require_roles(RoleName.REVIEWER, RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> AiHumanFeedbackOut:
    return review_human_feedback(
        db,
        feedback_id=feedback_id,
        decision=payload.decision,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        tenant_key=tenant_key,
    )
