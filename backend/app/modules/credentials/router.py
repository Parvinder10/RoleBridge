from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth, require_roles
from app.models.identity import RoleName
from app.modules.credentials.service import (
    attach_credential_evidence,
    check_external_issuer,
    create_candidate_credential,
    decide_credential_verification,
    dispute_or_correct_credential,
    get_credential_detail,
    list_candidate_credentials,
)
from app.modules.resumes.service import get_candidate_for_user
from app.schemas.credentials import (
    CandidateCredentialOut,
    CredentialAttachEvidenceIn,
    CredentialCreateIn,
    CredentialDecisionIn,
    CredentialDetailOut,
    CredentialDisputeIn,
    ExternalVerificationCheckOut,
)

router = APIRouter(prefix="/credentials", tags=["credentials"])


@router.get("/me", response_model=list[CandidateCredentialOut])
def get_my_credentials(
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> list[CandidateCredentialOut]:
    candidate = get_candidate_for_user(db, auth.user.id)
    return list_candidate_credentials(
        db, candidate_id=candidate.id, user_id=auth.user.id, roles=auth.roles
    )


@router.get("/candidates/{candidate_id}", response_model=list[CandidateCredentialOut])
def get_candidate_credentials(
    candidate_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> list[CandidateCredentialOut]:
    return list_candidate_credentials(
        db, candidate_id=candidate_id, user_id=auth.user.id, roles=auth.roles
    )


@router.post(
    "/candidates/{candidate_id}",
    response_model=CandidateCredentialOut,
    status_code=status.HTTP_201_CREATED,
)
def create_credential(
    candidate_id: UUID,
    payload: CredentialCreateIn,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> CandidateCredentialOut:
    return create_candidate_credential(
        db,
        candidate_id=candidate_id,
        payload=payload,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.get("/{credential_id}", response_model=CredentialDetailOut)
def get_credential(
    credential_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> CredentialDetailOut:
    return get_credential_detail(
        db, credential_id=credential_id, user_id=auth.user.id, roles=auth.roles
    )


@router.post("/{credential_id}/evidence", response_model=CandidateCredentialOut)
def attach_evidence(
    credential_id: UUID,
    payload: CredentialAttachEvidenceIn,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> CandidateCredentialOut:
    return attach_credential_evidence(
        db,
        credential_id=credential_id,
        payload=payload,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/{credential_id}/decision", response_model=CandidateCredentialOut)
def record_decision(
    credential_id: UUID,
    payload: CredentialDecisionIn,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> CandidateCredentialOut:
    return decide_credential_verification(
        db,
        credential_id=credential_id,
        payload=payload,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/{credential_id}/dispute", response_model=CandidateCredentialOut)
def dispute_credential(
    credential_id: UUID,
    payload: CredentialDisputeIn,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> CandidateCredentialOut:
    return dispute_or_correct_credential(
        db,
        credential_id=credential_id,
        payload=payload,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/{credential_id}/external-check", response_model=ExternalVerificationCheckOut)
def external_check(
    credential_id: UUID,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> ExternalVerificationCheckOut:
    return check_external_issuer(
        db, credential_id=credential_id, user_id=auth.user.id, roles=auth.roles
    )
