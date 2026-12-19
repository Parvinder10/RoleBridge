from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth, require_roles
from app.models.identity import RoleName
from app.modules.profiles.service import (
    correct_candidate_entry,
    correct_candidate_skill,
    extract_profile_from_resume,
    get_profile_item_evidence,
    get_structured_profile,
    list_profile_extractions,
)
from app.modules.resumes.service import get_candidate_for_user
from app.schemas.profiles import (
    CandidateProfileEntryOut,
    CandidateSkillOut,
    EntryCorrectionIn,
    ProfileExtractionOut,
    ProfileItemEvidenceOut,
    SkillCorrectionIn,
    StructuredProfileOut,
)

router = APIRouter(tags=["candidate-profiles"])


@router.post("/resumes/{resume_id}/profile/extract", response_model=ProfileExtractionOut)
def trigger_profile_extraction(
    resume_id: UUID,
    force: bool = Query(default=False),
    auth: AuthContext = Depends(
        require_roles(RoleName.CANDIDATE, RoleName.RECRUITER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ProfileExtractionOut:
    return extract_profile_from_resume(
        db,
        resume_id=resume_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        force=force,
    )


@router.get("/profiles/me", response_model=StructuredProfileOut)
def get_my_profile(
    resume_id: UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> StructuredProfileOut:
    candidate = get_candidate_for_user(db, auth.user.id)
    return get_structured_profile(
        db,
        candidate_id=candidate.id,
        user_id=auth.user.id,
        roles=auth.roles,
        resume_id=resume_id,
        limit=limit,
        offset=offset,
    )


@router.get("/profiles/me/extractions", response_model=list[ProfileExtractionOut])
def get_my_profile_extractions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> list[ProfileExtractionOut]:
    candidate = get_candidate_for_user(db, auth.user.id)
    return list_profile_extractions(
        db,
        candidate_id=candidate.id,
        user_id=auth.user.id,
        roles=auth.roles,
        limit=limit,
        offset=offset,
    )


@router.get("/profiles/{candidate_id}", response_model=StructuredProfileOut)
def get_candidate_profile(
    candidate_id: UUID,
    resume_id: UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> StructuredProfileOut:
    return get_structured_profile(
        db,
        candidate_id=candidate_id,
        user_id=auth.user.id,
        roles=auth.roles,
        resume_id=resume_id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/profiles/items/{target_type}/{target_id}/evidence", response_model=ProfileItemEvidenceOut
)
def get_item_evidence(
    target_type: Literal["skill", "entry"],
    target_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> ProfileItemEvidenceOut:
    return get_profile_item_evidence(
        db,
        target_type=target_type,
        target_id=target_id,
        user_id=auth.user.id,
        roles=auth.roles,
    )


@router.post("/profiles/skills/{skill_id}/correct", response_model=CandidateSkillOut)
def correct_skill(
    skill_id: UUID,
    payload: SkillCorrectionIn,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> CandidateSkillOut:
    return correct_candidate_skill(
        db,
        skill_id=skill_id,
        payload=payload,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
    )


@router.post("/profiles/entries/{entry_id}/correct", response_model=CandidateProfileEntryOut)
def correct_entry(
    entry_id: UUID,
    payload: EntryCorrectionIn,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> CandidateProfileEntryOut:
    return correct_candidate_entry(
        db,
        entry_id=entry_id,
        payload=payload,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
    )
