from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles
from app.core.errors import AppError
from app.models.identity import Candidate, RoleName
from app.models.resumes import Resume
from app.modules.audit.service import record_audit_event
from app.modules.background_jobs.service import (
    drain_pending_jobs,
    enqueue_job,
    finish_inline_job,
    list_background_jobs,
    prepare_inline_lease,
    retry_dead_letter_job,
)
from app.modules.resumes.service import get_resume_storage
from app.schemas.background_jobs import (
    AsyncExtractionAcceptedResponse,
    BackgroundJobDrainOut,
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


@router.post("/background-jobs/drain", response_model=BackgroundJobDrainOut)
def drain_background_jobs(
    limit: int = Query(default=20, ge=1, le=100),
    auth: AuthContext = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> BackgroundJobDrainOut:
    return drain_pending_jobs(
        db,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        limit=limit,
    )


@router.post(
    "/resumes/{resume_id}/extract-async",
    response_model=AsyncExtractionAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_resume_extraction(
    resume_id: UUID,
    force: bool = Query(default=False),
    run_immediately: bool = Query(default=False),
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

    effective_inline = run_immediately or get_settings().worker_inline_fallback_enabled
    payload = {
        "resume_id": str(resume.id),
        "user_id": str(auth.user.id),
        "actor_role": auth.primary_role,
        "roles": sorted(auth.roles),
        "force": force,
    }
    job = enqueue_job(
        db,
        job_type="resume.extract_and_index",
        idempotency_key=f"resume_extract:{resume.id}:{'force' if force else 'std'}",
        payload=payload,
        max_attempts=1 if effective_inline else 3,
    )
    owns_lease = (
        prepare_inline_lease(
            db,
            job,
            conflict_code="EXTRACTION_ALREADY_RUNNING",
            conflict_message="A background worker is already extracting this resume.",
        )
        if effective_inline
        else False
    )
    record_audit_event(
        db,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        action="RESUME_EXTRACTION_QUEUED",
        entity_type="resume",
        entity_id=resume.id,
        metadata={"job_id": str(job.id), "force": force, "inline_fallback": effective_inline},
    )
    db.commit()

    if effective_inline:
        from app.modules.background_jobs.worker import _handle_resume_extract_and_index

        try:
            _handle_resume_extract_and_index(db, payload, storage=get_resume_storage())
        except Exception as exc:
            finish_inline_job(db, job_id=job.id, owns_lease=owns_lease, exc=exc)
            raise
        finish_inline_job(db, job_id=job.id, owns_lease=owns_lease)
        db.refresh(job)
        return AsyncExtractionAcceptedResponse(
            job_id=job.id,
            resume_id=resume.id,
            status=job.status,
            message="Resume extraction and indexing completed via inline fallback.",
        )

    return AsyncExtractionAcceptedResponse(
        job_id=job.id,
        resume_id=resume.id,
        status=job.status,
        message="Resume extraction queued for asynchronous processing.",
    )
