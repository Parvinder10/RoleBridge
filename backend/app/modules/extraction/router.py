from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth, require_roles
from app.core.storage import StorageBackend
from app.models.identity import RoleName
from app.modules.extraction.service import (
    get_resume_evidence,
    list_resume_extractions,
    run_resume_extraction,
    submit_evidence_correction,
)
from app.modules.resumes.service import get_resume_storage
from app.schemas.extraction import (
    EvidenceCorrectionIn,
    EvidenceCorrectionOut,
    ResumeEvidenceOut,
    ResumeExtractionOut,
)

router = APIRouter(prefix="/resumes", tags=["resume-extraction"])


@router.post("/{resume_id}/extract", response_model=ResumeExtractionOut)
def extract_resume(
    resume_id: UUID,
    force: bool = Query(default=False),
    auth: AuthContext = Depends(
        require_roles(RoleName.CANDIDATE, RoleName.RECRUITER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_resume_storage),
) -> ResumeExtractionOut:
    return run_resume_extraction(
        db,
        resume_id=resume_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        storage=storage,
        force=force,
    )


@router.get("/{resume_id}/extractions", response_model=list[ResumeExtractionOut])
def get_extractions(
    resume_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> list[ResumeExtractionOut]:
    return list_resume_extractions(
        db,
        resume_id=resume_id,
        user_id=auth.user.id,
        roles=auth.roles,
    )


@router.get("/{resume_id}/evidence", response_model=ResumeEvidenceOut)
def get_evidence(
    resume_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> ResumeEvidenceOut:
    return get_resume_evidence(
        db,
        resume_id=resume_id,
        user_id=auth.user.id,
        roles=auth.roles,
    )


@router.post(
    "/{resume_id}/evidence/{block_id}/corrections",
    response_model=EvidenceCorrectionOut,
    status_code=status.HTTP_201_CREATED,
)
def correct_evidence(
    resume_id: UUID,
    block_id: UUID,
    payload: EvidenceCorrectionIn,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> EvidenceCorrectionOut:
    return submit_evidence_correction(
        db,
        resume_id=resume_id,
        block_id=block_id,
        payload=payload,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
    )
