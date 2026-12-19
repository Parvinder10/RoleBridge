import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.models.jobs import Job, JobRequirement, JobVersion, SkillTaxonomy
from app.modules.audit.service import record_audit_event
from app.schemas.jobs import (
    JobCreateRequest,
    JobOut,
    JobRequirementIn,
    JobVersionOut,
    JobVersionUpdateRequest,
)


def _validate_skill_ids(db: Session, requirements: list[JobRequirementIn]) -> None:
    skill_ids = {r.skill_id for r in requirements if r.skill_id is not None}
    if not skill_ids:
        return
    found = set(db.scalars(select(SkillTaxonomy.id).where(SkillTaxonomy.id.in_(skill_ids))).all())
    missing = skill_ids - found
    if missing:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "INVALID_SKILL_ID",
            "One or more skill_id references do not exist in skill_taxonomy.",
            {"missing_skill_ids": [str(m) for m in missing]},
        )


def _build_requirements(version: JobVersion, reqs: list[JobRequirementIn]) -> list[JobRequirement]:
    return [
        JobRequirement(
            job_version_id=version.id,
            skill_id=r.skill_id,
            requirement_type=r.requirement_type,
            priority=r.priority,
            label=r.label.strip(),
            min_years=r.min_years,
            specification=r.specification,
        )
        for r in reqs
    ]


def _job_to_out(job: Job, *, include_unpublished: bool = True) -> JobOut:
    versions = sorted(job.versions, key=lambda v: v.version_number, reverse=True)
    published = next((v for v in versions if v.is_published), None)
    latest = versions[0] if (versions and include_unpublished) else published
    return JobOut(
        id=job.id,
        created_by=job.created_by,
        status=job.status,
        created_at=job.created_at,
        latest_version=JobVersionOut.model_validate(latest) if latest else None,
        published_version=JobVersionOut.model_validate(published) if published else None,
    )


def create_draft_job(
    db: Session,
    payload: JobCreateRequest,
    *,
    actor_id: uuid.UUID,
    actor_role: str,
) -> JobOut:
    _validate_skill_ids(db, payload.requirements)

    job = Job(created_by=actor_id, status="draft")
    db.add(job)
    db.flush()

    version = JobVersion(
        job_id=job.id,
        version_number=1,
        title=payload.title.strip(),
        department=payload.department.strip() if payload.department else None,
        location=payload.location.strip() if payload.location else None,
        description_text=payload.description_text.strip(),
        is_published=False,
        created_by=actor_id,
        updated_by=actor_id,
    )
    db.add(version)
    db.flush()

    for req in _build_requirements(version, payload.requirements):
        db.add(req)

    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="JOB_CREATED",
        entity_type="job",
        entity_id=job.id,
        metadata={"job_version_id": str(version.id), "version_number": 1},
    )
    db.commit()

    return get_job(db, job.id, include_unpublished=True)


def list_jobs(db: Session, *, include_unpublished: bool) -> list[JobOut]:
    stmt = (
        select(Job)
        .options(selectinload(Job.versions).selectinload(JobVersion.requirements))
        .order_by(Job.created_at.desc())
    )
    jobs = db.scalars(stmt).all()
    results: list[JobOut] = []
    for job in jobs:
        out = _job_to_out(job, include_unpublished=include_unpublished)
        if not include_unpublished and out.published_version is None:
            continue
        results.append(out)
    return results


def get_job(db: Session, job_id: uuid.UUID, *, include_unpublished: bool) -> JobOut:
    stmt = (
        select(Job)
        .where(Job.id == job_id)
        .options(selectinload(Job.versions).selectinload(JobVersion.requirements))
    )
    job = db.scalar(stmt)
    if job is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_NOT_FOUND", "Job not found.")
    out = _job_to_out(job, include_unpublished=include_unpublished)
    if not include_unpublished and out.published_version is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_NOT_FOUND", "Job not found.")
    return out


def update_draft_version(
    db: Session,
    *,
    job_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: JobVersionUpdateRequest,
    actor_id: uuid.UUID,
    actor_role: str,
) -> JobVersionOut:
    version = db.scalar(
        select(JobVersion)
        .where(JobVersion.id == version_id, JobVersion.job_id == job_id)
        .options(selectinload(JobVersion.requirements))
    )
    if version is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_VERSION_NOT_FOUND", "Job version not found.")

    if version.is_published:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "PUBLISHED_VERSION_IMMUTABLE",
            "Published job versions are immutable. Create a new version instead.",
        )

    if payload.title is not None:
        version.title = payload.title.strip()
    if payload.department is not None:
        version.department = payload.department.strip() if payload.department else None
    if payload.location is not None:
        version.location = payload.location.strip() if payload.location else None
    if payload.description_text is not None:
        version.description_text = payload.description_text.strip()
    if payload.requirements is not None:
        _validate_skill_ids(db, payload.requirements)
        version.requirements.clear()
        db.flush()
        for req in _build_requirements(version, payload.requirements):
            version.requirements.append(req)

    version.updated_by = actor_id
    version.updated_at = datetime.now(UTC)

    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="JOB_DRAFT_UPDATED",
        entity_type="job_version",
        entity_id=version.id,
        metadata={"job_id": str(job_id), "version_number": version.version_number},
    )
    db.commit()
    db.refresh(version)
    return JobVersionOut.model_validate(version)


def publish_job_version(
    db: Session,
    *,
    job_id: uuid.UUID,
    version_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
) -> JobVersionOut:
    # Lock the target version row to prevent concurrent duplicate publications.
    stmt = (
        select(JobVersion)
        .where(JobVersion.id == version_id, JobVersion.job_id == job_id)
        .options(selectinload(JobVersion.requirements))
        .with_for_update()
    )
    version = db.scalar(stmt)
    if version is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_VERSION_NOT_FOUND", "Job version not found.")

    if version.is_published:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "ALREADY_PUBLISHED",
            "This job version is already published.",
        )

    now = datetime.now(UTC)
    version.is_published = True
    version.published_by = actor_id
    version.published_at = now
    version.updated_by = actor_id
    version.updated_at = now

    job = db.get(Job, job_id)
    if job is not None:
        job.status = "open"

    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="JOB_VERSION_PUBLISHED",
        entity_type="job_version",
        entity_id=version.id,
        metadata={"job_id": str(job_id), "version_number": version.version_number},
    )
    db.commit()
    db.refresh(version)
    return JobVersionOut.model_validate(version)


def create_new_version_from_job(
    db: Session,
    *,
    job_id: uuid.UUID,
    payload: JobCreateRequest | None,
    actor_id: uuid.UUID,
    actor_role: str,
) -> JobVersionOut:
    job = db.scalar(
        select(Job)
        .where(Job.id == job_id)
        .options(selectinload(Job.versions).selectinload(JobVersion.requirements))
        .with_for_update()
    )
    if job is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_NOT_FOUND", "Job not found.")

    max_ver = db.scalar(
        select(func.coalesce(func.max(JobVersion.version_number), 0)).where(
            JobVersion.job_id == job_id
        )
    )
    next_ver = int(max_ver or 0) + 1
    latest = sorted(job.versions, key=lambda v: v.version_number, reverse=True)[0]

    if payload is not None:
        _validate_skill_ids(db, payload.requirements)
        title = payload.title.strip()
        department = payload.department.strip() if payload.department else None
        location = payload.location.strip() if payload.location else None
        description_text = payload.description_text.strip()
        reqs = payload.requirements
    else:
        title = latest.title
        department = latest.department
        location = latest.location
        description_text = latest.description_text
        reqs = [
            JobRequirementIn(
                skill_id=r.skill_id,
                requirement_type=r.requirement_type,  # type: ignore[arg-type]
                priority=r.priority,  # type: ignore[arg-type]
                label=r.label,
                min_years=float(r.min_years) if r.min_years is not None else None,
                specification=r.specification,
            )
            for r in latest.requirements
        ]

    new_version = JobVersion(
        job_id=job_id,
        version_number=next_ver,
        title=title,
        department=department,
        location=location,
        description_text=description_text,
        is_published=False,
        created_by=actor_id,
        updated_by=actor_id,
    )
    db.add(new_version)
    db.flush()

    for req in _build_requirements(new_version, reqs):
        db.add(req)

    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="JOB_VERSION_CREATED",
        entity_type="job_version",
        entity_id=new_version.id,
        metadata={"job_id": str(job_id), "version_number": next_ver},
    )
    db.commit()

    created = db.scalar(
        select(JobVersion)
        .where(JobVersion.id == new_version.id)
        .options(selectinload(JobVersion.requirements))
    )
    return JobVersionOut.model_validate(created)


def list_job_versions(
    db: Session, *, job_id: uuid.UUID, include_unpublished: bool
) -> list[JobVersionOut]:
    job = db.get(Job, job_id)
    if job is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_NOT_FOUND", "Job not found.")

    stmt = (
        select(JobVersion)
        .where(JobVersion.job_id == job_id)
        .options(selectinload(JobVersion.requirements))
        .order_by(JobVersion.version_number.desc())
    )
    if not include_unpublished:
        stmt = stmt.where(JobVersion.is_published.is_(True))
    versions = db.scalars(stmt).all()
    return [JobVersionOut.model_validate(v) for v in versions]


def get_published_version(db: Session, *, job_id: uuid.UUID) -> JobVersionOut:
    stmt = (
        select(JobVersion)
        .where(JobVersion.job_id == job_id, JobVersion.is_published.is_(True))
        .options(selectinload(JobVersion.requirements))
        .order_by(JobVersion.version_number.desc())
    )
    version = db.scalar(stmt)
    if version is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND, "NO_PUBLISHED_VERSION", "No published version found."
        )
    return JobVersionOut.model_validate(version)
