from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth, require_roles
from app.models.identity import RoleName
from app.modules.assessments.service import (
    evaluate_candidate_for_job,
    get_assessment_for_actor,
    list_assessments,
    list_my_assessments,
    submit_assessment_review,
)
from app.schemas.assessments import (
    AssessmentEvaluateRequest,
    AssessmentReviewRequest,
    CandidateAssessmentOut,
    CandidateAssessmentPublicOut,
)

router = APIRouter(prefix="/assessments", tags=["candidate-assessments"])


@router.post("/evaluate", response_model=CandidateAssessmentOut)
def evaluate_candidate_endpoint(
    payload: AssessmentEvaluateRequest,
    response: Response,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> CandidateAssessmentOut:
    out, reused = evaluate_candidate_for_job(
        db,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
    )
    response.status_code = status.HTTP_200_OK if reused else status.HTTP_201_CREATED
    return out


@router.get("", response_model=list[CandidateAssessmentOut])
def list_assessments_endpoint(
    job_version_id: UUID | None = Query(default=None),
    candidate_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> list[CandidateAssessmentOut]:
    return list_assessments(
        db,
        job_version_id=job_version_id,
        candidate_id=candidate_id,
        limit=limit,
        offset=offset,
    )


@router.get("/me", response_model=list[CandidateAssessmentPublicOut])
def list_my_assessments_endpoint(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> list[CandidateAssessmentPublicOut]:
    return list_my_assessments(db, user_id=auth.user.id, limit=limit, offset=offset)


@router.get(
    "/{assessment_id}",
    response_model=CandidateAssessmentOut | CandidateAssessmentPublicOut,
)
def get_assessment_endpoint(
    assessment_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> CandidateAssessmentOut | CandidateAssessmentPublicOut:
    return get_assessment_for_actor(
        db,
        assessment_id=assessment_id,
        user_id=auth.user.id,
        roles=auth.roles,
    )


@router.post("/{assessment_id}/review", response_model=CandidateAssessmentOut)
def review_assessment_endpoint(
    assessment_id: UUID,
    payload: AssessmentReviewRequest,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> CandidateAssessmentOut:
    return submit_assessment_review(
        db,
        assessment_id=assessment_id,
        payload=payload,
        reviewer_id=auth.user.id,
        reviewer_role=auth.primary_role,
    )
