from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth, require_roles
from app.models.identity import RoleName
from app.models.jobs import SkillTaxonomy
from app.modules.jobs.service import (
    create_draft_job,
    create_new_version_from_job,
    get_job,
    get_published_version,
    list_job_versions,
    list_jobs,
    publish_job_version,
    update_draft_version,
)
from app.schemas.jobs import (
    JobCreateRequest,
    JobOut,
    JobVersionOut,
    JobVersionUpdateRequest,
    SkillTaxonomyOut,
)

router = APIRouter(tags=["jobs"])


def _can_view_drafts(auth: AuthContext) -> bool:
    return bool(
        auth.roles & {RoleName.ADMIN.value, RoleName.RECRUITER.value, RoleName.REVIEWER.value}
    )


@router.get("/skills", response_model=list[SkillTaxonomyOut])
def list_skills(
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> list[SkillTaxonomyOut]:
    stmt = select(SkillTaxonomy).order_by(SkillTaxonomy.canonical_name.asc()).limit(limit)
    if q:
        stmt = stmt.where(SkillTaxonomy.canonical_name.ilike(f"%{q.strip()}%"))
    skills = db.scalars(stmt).all()
    return [SkillTaxonomyOut.model_validate(s) for s in skills]


@router.post("/jobs", response_model=JobOut, status_code=status.HTTP_201_CREATED)
def create_job(
    payload: JobCreateRequest,
    auth: AuthContext = Depends(require_roles(RoleName.ADMIN, RoleName.RECRUITER)),
    db: Session = Depends(get_db),
) -> JobOut:
    return create_draft_job(db, payload, actor_id=auth.user.id, actor_role=auth.primary_role)


@router.get("/jobs", response_model=list[JobOut])
def get_jobs(
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> list[JobOut]:
    return list_jobs(db, include_unpublished=_can_view_drafts(auth))


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job_detail(
    job_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> JobOut:
    return get_job(db, job_id, include_unpublished=_can_view_drafts(auth))


@router.get("/jobs/{job_id}/published", response_model=JobVersionOut)
def get_job_published_version(
    job_id: UUID,
    _auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> JobVersionOut:
    return get_published_version(db, job_id=job_id)


@router.get("/jobs/{job_id}/versions", response_model=list[JobVersionOut])
def get_job_versions(
    job_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> list[JobVersionOut]:
    return list_job_versions(db, job_id=job_id, include_unpublished=_can_view_drafts(auth))


@router.post(
    "/jobs/{job_id}/versions", response_model=JobVersionOut, status_code=status.HTTP_201_CREATED
)
def create_job_version(
    job_id: UUID,
    payload: JobCreateRequest | None = None,
    auth: AuthContext = Depends(require_roles(RoleName.ADMIN, RoleName.RECRUITER)),
    db: Session = Depends(get_db),
) -> JobVersionOut:
    return create_new_version_from_job(
        db,
        job_id=job_id,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
    )


@router.patch("/jobs/{job_id}/versions/{version_id}", response_model=JobVersionOut)
def patch_job_version(
    job_id: UUID,
    version_id: UUID,
    payload: JobVersionUpdateRequest,
    auth: AuthContext = Depends(require_roles(RoleName.ADMIN, RoleName.RECRUITER)),
    db: Session = Depends(get_db),
) -> JobVersionOut:
    return update_draft_version(
        db,
        job_id=job_id,
        version_id=version_id,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
    )


@router.post("/jobs/{job_id}/versions/{version_id}/publish", response_model=JobVersionOut)
def publish_version(
    job_id: UUID,
    version_id: UUID,
    auth: AuthContext = Depends(require_roles(RoleName.ADMIN, RoleName.RECRUITER)),
    db: Session = Depends(get_db),
) -> JobVersionOut:
    return publish_job_version(
        db,
        job_id=job_id,
        version_id=version_id,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
    )
