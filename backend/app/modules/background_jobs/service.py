import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.models.background_jobs import BackgroundJob
from app.modules.audit.service import record_audit_event
from app.schemas.background_jobs import (
    BackgroundJobDrainOut,
    BackgroundJobListResponse,
    BackgroundJobOut,
)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _to_out(job: BackgroundJob) -> BackgroundJobOut:
    return BackgroundJobOut(
        id=job.id,
        job_type=job.job_type,
        idempotency_key=job.idempotency_key,
        payload_json=job.payload_json or {},
        status=job.status,
        priority=job.priority,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        run_after=_as_utc(job.run_after) or datetime.now(UTC),
        locked_by=job.locked_by,
        lease_expires_at=_as_utc(job.lease_expires_at),
        last_error=job.last_error,
        started_at=_as_utc(job.started_at),
        completed_at=_as_utc(job.completed_at),
        created_at=_as_utc(job.created_at) or datetime.now(UTC),
        updated_at=_as_utc(job.updated_at) or datetime.now(UTC),
    )


def enqueue_job(
    db: Session,
    *,
    job_type: str,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
    max_attempts: int = 3,
    priority: int = 100,
    run_after: datetime | None = None,
) -> BackgroundJob:
    if idempotency_key:
        existing = db.scalar(
            select(BackgroundJob).where(
                BackgroundJob.idempotency_key == idempotency_key,
                BackgroundJob.status.in_(("PENDING", "RUNNING")),
            )
        )
        if existing is not None:
            return existing

    job = BackgroundJob(
        id=uuid.uuid4(),
        job_type=job_type,
        idempotency_key=idempotency_key,
        payload_json=payload,
        status="PENDING",
        priority=priority,
        attempts=0,
        max_attempts=max_attempts,
        run_after=run_after or datetime.now(UTC),
    )
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
    except IntegrityError:
        if idempotency_key:
            existing = db.scalar(
                select(BackgroundJob).where(
                    BackgroundJob.idempotency_key == idempotency_key,
                    BackgroundJob.status.in_(("PENDING", "RUNNING")),
                )
            )
            if existing is not None:
                return existing
        raise
    return job


def claim_next_job(
    db: Session,
    *,
    worker_id: str,
    lease_seconds: int = 120,
    now: datetime | None = None,
) -> BackgroundJob | None:
    """Atomically claim the next ready PENDING job or recover an expired RUNNING lease."""
    current = now or datetime.now(UTC)
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"

    while True:
        stmt = (
            select(BackgroundJob)
            .where(
                or_(
                    (BackgroundJob.status == "PENDING") & (BackgroundJob.run_after <= current),
                    (BackgroundJob.status == "RUNNING")
                    & (BackgroundJob.lease_expires_at.is_not(None))
                    & (BackgroundJob.lease_expires_at < current),
                )
            )
            .order_by(BackgroundJob.priority.asc(), BackgroundJob.created_at.asc())
            .limit(1)
        )
        if is_pg:
            stmt = stmt.with_for_update(skip_locked=True)

        job = db.scalar(stmt)
        if job is None:
            return None

        if job.status == "RUNNING" and job.attempts >= job.max_attempts:
            job.status = "DEAD_LETTER"
            job.locked_by = None
            job.lease_expires_at = None
            job.completed_at = current
            job.last_error = job.last_error or "Worker lease expired after max attempts."
            db.commit()
            continue

        job.status = "RUNNING"
        job.attempts += 1
        job.locked_by = worker_id
        job.lease_expires_at = current + timedelta(seconds=lease_seconds)
        if job.started_at is None:
            job.started_at = current
        db.commit()
        db.refresh(job)
        return job


def mark_job_succeeded(db: Session, *, job_id: uuid.UUID, worker_id: str) -> BackgroundJob:
    job = db.scalar(select(BackgroundJob).where(BackgroundJob.id == job_id))
    if job is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_NOT_FOUND", "Background job not found.")
    if job.locked_by != worker_id:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "JOB_LEASE_LOST",
            "Worker no longer holds the lease for this job.",
        )
    now = datetime.now(UTC)
    job.status = "SUCCEEDED"
    job.locked_by = None
    job.lease_expires_at = None
    job.completed_at = now
    job.last_error = None
    db.commit()
    db.refresh(job)
    return job


def mark_job_failed(
    db: Session,
    *,
    job_id: uuid.UUID,
    worker_id: str,
    error_message: str,
    base_backoff_seconds: int = 5,
    now: datetime | None = None,
) -> BackgroundJob:
    job = db.scalar(select(BackgroundJob).where(BackgroundJob.id == job_id))
    if job is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_NOT_FOUND", "Background job not found.")
    current = now or datetime.now(UTC)
    safe_error = (error_message or "Unknown worker error")[:1000]
    job.last_error = safe_error
    job.locked_by = None
    job.lease_expires_at = None

    if job.attempts >= job.max_attempts:
        job.status = "DEAD_LETTER"
        job.completed_at = current
    else:
        backoff = base_backoff_seconds * (2 ** max(job.attempts - 1, 0))
        job.status = "PENDING"
        job.run_after = current + timedelta(seconds=backoff)

    db.commit()
    db.refresh(job)
    return job


def retry_dead_letter_job(
    db: Session,
    *,
    job_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
) -> BackgroundJobOut:
    job = db.scalar(select(BackgroundJob).where(BackgroundJob.id == job_id))
    if job is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_NOT_FOUND", "Background job not found.")
    if job.status != "DEAD_LETTER":
        raise AppError(
            status.HTTP_409_CONFLICT,
            "JOB_NOT_DEAD_LETTER",
            "Only DEAD_LETTER jobs can be manually retried.",
        )

    job.status = "PENDING"
    job.attempts = 0
    job.locked_by = None
    job.lease_expires_at = None
    job.completed_at = None
    job.run_after = datetime.now(UTC)

    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="BACKGROUND_JOB_RETRIED",
        entity_type="background_job",
        entity_id=job.id,
        metadata={"job_type": job.job_type},
    )
    db.commit()
    db.refresh(job)
    return _to_out(job)


def prepare_inline_lease(
    db: Session,
    job: BackgroundJob,
    *,
    conflict_code: str = "JOB_ALREADY_RUNNING",
    conflict_message: str = "A background worker is already executing this job.",
) -> bool:
    """Acquire an atomic inline lease before commit so a daemon worker cannot double-execute."""
    if job.status == "RUNNING":
        if job.locked_by == "inline-exec":
            return True
        raise AppError(status.HTTP_409_CONFLICT, conflict_code, conflict_message)
    if job.status != "PENDING":
        return False
    now_inline = datetime.now(UTC)
    job.status = "RUNNING"
    job.attempts += 1
    job.locked_by = "inline-exec"
    job.started_at = job.started_at or now_inline
    job.lease_expires_at = now_inline + timedelta(seconds=get_settings().worker_lease_seconds)
    return True


def finish_inline_job(
    db: Session,
    *,
    job_id: uuid.UUID,
    owns_lease: bool,
    exc: Exception | None = None,
) -> None:
    if not owns_lease:
        return
    if exc is None:
        mark_job_succeeded(db, job_id=job_id, worker_id="inline-exec")
    else:
        mark_job_failed(
            db,
            job_id=job_id,
            worker_id="inline-exec",
            error_message=f"{type(exc).__name__}: {exc}",
        )


def list_background_jobs(
    db: Session,
    *,
    status_filter: str | None = None,
    limit: int = 50,
) -> BackgroundJobListResponse:
    settings = get_settings()
    stmt = select(BackgroundJob).order_by(BackgroundJob.created_at.desc()).limit(limit)
    if status_filter:
        stmt = stmt.where(BackgroundJob.status == status_filter)
    jobs = list(db.scalars(stmt).all())

    count_rows = db.execute(
        select(BackgroundJob.status, func.count(BackgroundJob.id)).group_by(BackgroundJob.status)
    ).all()
    counts = {row[0]: int(row[1]) for row in count_rows}

    cutoff = datetime.now(UTC) - timedelta(seconds=settings.worker_stale_pending_seconds)
    stale_pending = int(
        db.scalar(
            select(func.count(BackgroundJob.id)).where(
                BackgroundJob.status == "PENDING",
                BackgroundJob.created_at <= cutoff,
            )
        )
        or 0
    )
    return BackgroundJobListResponse(
        items=[_to_out(j) for j in jobs],
        counts=counts,
        stale_pending_count=stale_pending,
        worker_inline_fallback_enabled=settings.worker_inline_fallback_enabled,
    )


def drain_pending_jobs(
    db: Session,
    *,
    actor_id: uuid.UUID,
    actor_role: str,
    limit: int = 20,
) -> BackgroundJobDrainOut:
    from app.modules.background_jobs.worker import process_one_job

    processed = 0
    for _ in range(limit):
        if not process_one_job(db, worker_id="admin-drain"):
            break
        processed += 1

    remaining = int(
        db.scalar(select(func.count(BackgroundJob.id)).where(BackgroundJob.status == "PENDING"))
        or 0
    )
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="BACKGROUND_JOBS_DRAINED",
        entity_type="background_job",
        entity_id=None,
        metadata={"processed": processed, "remaining_pending": remaining, "limit": limit},
    )
    db.commit()
    return BackgroundJobDrainOut(processed=processed, remaining_pending=remaining)
