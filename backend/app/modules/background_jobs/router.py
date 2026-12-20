from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles
from app.core.errors import AppError
from app.models.identity import Candidate, RoleName
from app.models.resumes import Resume
from app.modules.audit.service import record_audit_event
from app.modules.background_jobs.service import (
    enqueue_job,
    list_background_jobs,
    retry_dead_letter_job,
)
from app.schemas.background_jobs import (
    AsyncExtractionAcceptedResponse,
    BackgroundJobListResponse,
    BackgroundJobOut,
)

router = APIRouter(tags=["background-jobs"])


@router.get("/background-jobs", response_model=BackgroundJobListResponse)
def get_background_jobs(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    _auth: AuthContext = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> BackgroundJobListResponse:
    return list_background_jobs(db, status_filter=status_filter, limit=limit)


@router.post("/background-jobs/{job_id}/retry", response_model=BackgroundJobOut)
def retry_background_job(
    job_id: UUID,
    auth: AuthContext = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> BackgroundJobOut:
    return retry_dead_letter_job(
        db,
        job_id=job_id,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
    )


@router.post(
    "/resumes/{resume_id}/extract-async",
    response_model=AsyncExtractionAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_resume_extraction(
    resume_id: UUID,
    force: bool = Query(default=False),
    auth: AuthContext = Depends(
        require_roles(RoleName.CANDIDATE, RoleName.RECRUITER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> AsyncExtractionAcceptedResponse:
    resume = db.scalar(select(Resume).where(Resume.id == resume_id, Resume.deleted_at.is_(None)))
    if resume is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "RESUME_NOT_FOUND", "Resume not found.")

    if RoleName.ADMIN.value not in auth.roles and RoleName.RECRUITER.value not in auth.roles:
        candidate = db.scalar(select(Candidate).where(Candidate.user_id == auth.user.id))
        if candidate is None or resume.candidate_id != candidate.id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "You do not have permission to extract this resume.",
            )

    if resume.status != "VALIDATED":
        raise AppError(
            status.HTTP_409_CONFLICT,
            "RESUME_NOT_VALIDATED",
            "Only validated resumes can be queued for extraction.",
        )

    job = enqueue_job(
        db,
        job_type="resume.extract_and_index",
        idempotency_key=f"resume_extract:{resume.id}:{'force' if force else 'std'}",
        payload={
            "resume_id": str(resume.id),
            "user_id": str(auth.user.id),
            "actor_role": auth.primary_role,
            "roles": sorted(auth.roles),
            "force": force,
        },
    )
    record_audit_event(
        db,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        action="RESUME_EXTRACTION_QUEUED",
        entity_type="resume",
        entity_id=resume.id,
        metadata={"job_id": str(job.id), "force": force},
    )
    db.commit()
    return AsyncExtractionAcceptedResponse(
        job_id=job.id,
        resume_id=resume.id,
        status=job.status,
        message="Resume extraction queued for asynchronous processing.",
    )
