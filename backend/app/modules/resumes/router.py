from uuid import UUID

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth, require_roles
from app.core.rate_limit import enforce_rate_limit
from app.core.storage import StorageBackend
from app.models.identity import RoleName
from app.modules.resumes.service import (
    activate_candidate_resume,
    delete_candidate_resume,
    get_resume_metadata,
    get_resume_storage,
    list_candidate_resumes,
    upload_candidate_resume,
)
from app.schemas.resumes import ResumeOut

router = APIRouter(prefix="/resumes", tags=["resumes"])


@router.post("", response_model=ResumeOut, status_code=status.HTTP_201_CREATED)
async def upload_resume(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    _rl: None = Depends(enforce_rate_limit("upload")),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_resume_storage),
) -> ResumeOut:
    return await upload_candidate_resume(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        upload=file,
        storage=storage,
    )


@router.get("", response_model=list[ResumeOut])
def list_my_resumes(
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> list[ResumeOut]:
    return list_candidate_resumes(db, user_id=auth.user.id)


@router.get("/{resume_id}", response_model=ResumeOut)
def get_resume(
    resume_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> ResumeOut:
    return get_resume_metadata(
        db,
        resume_id=resume_id,
        user_id=auth.user.id,
        roles=auth.roles,
    )


@router.post("/{resume_id}/activate", response_model=ResumeOut)
def activate_resume(
    resume_id: UUID,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> ResumeOut:
    return activate_candidate_resume(
        db,
        resume_id=resume_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
    )


@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resume(
    resume_id: UUID,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_resume_storage),
) -> None:
    delete_candidate_resume(
        db,
        resume_id=resume_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        storage=storage,
    )
