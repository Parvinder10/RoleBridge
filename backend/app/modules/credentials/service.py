import hashlib
import re
import uuid
from datetime import UTC, date, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.models.credentials import CandidateCredential, CredentialVerificationEvent
from app.models.extraction import ResumeEvidenceBlock
from app.models.identity import Candidate, RoleName
from app.models.profiles import CandidateProfileEntry
from app.models.resumes import Resume
from app.modules.audit.service import record_audit_event
from app.modules.credentials.providers import get_credential_verification_provider
from app.modules.resumes.service import get_candidate_for_user
from app.modules.search.indexer import sync_candidate_search_document
from app.modules.talent_graph.service import sync_candidate_profile_to_graph
from app.schemas.credentials import (
    CandidateCredentialOut,
    CredentialAttachEvidenceIn,
    CredentialCreateIn,
    CredentialDecisionIn,
    CredentialDetailOut,
    CredentialDisputeIn,
    CredentialVerificationEventOut,
    ExternalVerificationCheckOut,
)

_PRIVILEGED_ROLES = {RoleName.ADMIN.value, RoleName.RECRUITER.value, RoleName.REVIEWER.value}
_CRED_ID_RE = re.compile(
    r"\b(?:id|license(?:\s*no\.?|\s*#)?|cert(?:ificate)?\s*(?:no\.?|#|:))\s*[:#-]?\s*"
    r"([A-Z0-9-]*\d[A-Z0-9-]{2,31})\b",
    re.IGNORECASE,
)


def _cred_dedup_key(credential_type: str, title: str, issuer: str | None) -> str:
    raw = "|".join(
        [
            credential_type.strip().lower(),
            title.strip().lower(),
            (issuer or "").strip().lower(),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parse_date_hint(val: str | None) -> date | None:
    if not val:
        return None
    s = val.strip()
    if s.lower() in {"present", "current", "now"}:
        return None
    m = re.search(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})\b", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m_ym = re.search(r"\b(\d{1,2})/((?:19|20)\d{2})\b", s)
    if m_ym:
        try:
            return date(int(m_ym.group(2)), int(m_ym.group(1)), 1)
        except ValueError:
            return None
    m_y = re.search(r"\b((?:19|20)\d{2})\b", s)
    if m_y:
        return date(int(m_y.group(1)), 1, 1)
    return None


def _compute_credential_flags(
    *,
    issuer: str | None,
    credential_identifier: str | None,
    parsed_issue: date | None,
    parsed_expiry: date | None,
    confidence: float | None,
    existing_count_same_title: int = 0,
) -> list[str]:
    flags: list[str] = []
    if not issuer:
        flags.append("MISSING_ISSUER")
    if not credential_identifier:
        flags.append("MISSING_IDENTIFIER")
    if parsed_expiry is not None and parsed_expiry < datetime.now(UTC).date():
        flags.append("EXPIRED_DATE")
    if parsed_issue is not None and parsed_expiry is not None and parsed_issue > parsed_expiry:
        flags.append("INCONSISTENT_DATES")
    if confidence is not None and confidence < 0.75:
        flags.append("LOW_CONFIDENCE")
    if existing_count_same_title > 0:
        flags.append("DUPLICATE_CANDIDATE_CREDENTIAL")
    return flags


def _authorize_candidate_scope(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
    require_owner: bool = False,
) -> Candidate:
    cand = db.get(Candidate, candidate_id)
    if cand is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CANDIDATE_NOT_FOUND", "Candidate not found.")
    is_priv = bool(roles & _PRIVILEGED_ROLES)
    if require_owner or not is_priv:
        own = get_candidate_for_user(db, user_id)
        if own.id != cand.id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "You do not have permission to access this candidate's credentials.",
            )
    return cand


def _sync_downstream(db: Session, *, candidate_id: uuid.UUID) -> None:
    sync_candidate_search_document(db, candidate_id=candidate_id)
    sync_candidate_profile_to_graph(db, candidate_id=candidate_id)


def sync_credentials_from_profile_extraction(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    resume_id: uuid.UUID,
    profile_extraction_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
) -> list[CandidateCredential]:
    """Create/refresh unverified credential records from extracted education & certs."""
    entries = db.scalars(
        select(CandidateProfileEntry).where(
            CandidateProfileEntry.profile_extraction_id == profile_extraction_id,
            CandidateProfileEntry.entry_type.in_(("education", "certification")),
        )
    ).all()

    existing_all = db.scalars(
        select(CandidateCredential).where(CandidateCredential.candidate_id == candidate_id)
    ).all()
    by_dedup = {c.dedup_key: c for c in existing_all}
    title_counts: dict[str, int] = {}
    for c in existing_all:
        t_low = c.title.strip().lower()
        title_counts[t_low] = title_counts.get(t_low, 0) + 1

    created_or_updated: list[CandidateCredential] = []
    for ent in entries:
        title = (ent.title or ent.source_snippet[:120]).strip()[:255]
        if not title:
            continue
        cred_type = "education" if ent.entry_type == "education" else "certification"
        dkey = _cred_dedup_key(cred_type, title, ent.organization)

        id_match = _CRED_ID_RE.search(ent.source_snippet or "")
        cred_ident = id_match.group(1) if id_match else None
        p_issue = _parse_date_hint(ent.start_date_text)
        p_expiry = _parse_date_hint(ent.end_date_text) if cred_type == "certification" else None

        existing = by_dedup.get(dkey)
        if existing is not None:
            # Never downgrade/overwrite a human-verified or explicitly decided credential
            if existing.status in ("pending", "evidence_received"):
                existing.resume_id = resume_id
                existing.profile_extraction_id = profile_extraction_id
                existing.profile_entry_id = ent.id
                existing.evidence_block_id = ent.evidence_block_id
                existing.source_snippet = ent.source_snippet
                existing.evidence_purged = False
                existing.confidence = ent.confidence
                if cred_ident and not existing.credential_identifier:
                    existing.credential_identifier = cred_ident
                created_or_updated.append(existing)
            continue

        same_title_cnt = title_counts.get(title.lower(), 0)
        flags = _compute_credential_flags(
            issuer=ent.organization,
            credential_identifier=cred_ident,
            parsed_issue=p_issue,
            parsed_expiry=p_expiry,
            confidence=ent.confidence,
            existing_count_same_title=same_title_cnt,
        )
        initial_status = (
            "evidence_received"
            if (ent.evidence_block_id and ent.organization and ent.source_snippet)
            else "pending"
        )
        if "EXPIRED_DATE" in flags:
            initial_status = "expired"

        cred = CandidateCredential(
            id=uuid.uuid4(),
            candidate_id=candidate_id,
            resume_id=resume_id,
            profile_extraction_id=profile_extraction_id,
            profile_entry_id=ent.id,
            evidence_block_id=ent.evidence_block_id,
            credential_type=cred_type,
            title=title,
            issuer=ent.organization,
            credential_identifier=cred_ident,
            issue_date_text=ent.start_date_text,
            expiry_date_text=ent.end_date_text,
            parsed_issue_date=p_issue,
            parsed_expiry_date=p_expiry,
            status=initial_status,
            verification_method="unverified_extraction",
            source_snippet=ent.source_snippet,
            evidence_purged=False,
            confidence=ent.confidence,
            flags_json=flags,
            dedup_key=dkey,
        )
        db.add(cred)
        db.flush()
        by_dedup[dkey] = cred
        title_counts[title.lower()] = same_title_cnt + 1

        db.add(
            CredentialVerificationEvent(
                credential_id=cred.id,
                actor_id=actor_id,
                actor_role=actor_role,
                action="CREATED",
                previous_status=None,
                new_status=initial_status,
                verification_method="unverified_extraction",
                rationale=(
                    "Extracted from resume evidence; requires independent verification "
                    "before being treated as verified."
                ),
                metadata_json={"profile_entry_id": str(ent.id), "flags": flags},
            )
        )
        created_or_updated.append(cred)

    return created_or_updated


def create_candidate_credential(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    payload: CredentialCreateIn,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> CandidateCredentialOut:
    _authorize_candidate_scope(
        db, candidate_id=candidate_id, user_id=user_id, roles=roles, require_owner=False
    )

    if payload.resume_id is not None:
        res = db.get(Resume, payload.resume_id)
        if res is None or res.candidate_id != candidate_id or res.deleted_at is not None:
            raise AppError(status.HTTP_404_NOT_FOUND, "RESUME_NOT_FOUND", "Resume not found.")
    if payload.evidence_block_id is not None:
        blk = db.get(ResumeEvidenceBlock, payload.evidence_block_id)
        if blk is None or blk.candidate_id != candidate_id:
            raise AppError(
                status.HTTP_404_NOT_FOUND,
                "EVIDENCE_BLOCK_NOT_FOUND",
                "Evidence block not found for candidate.",
            )

    dkey = _cred_dedup_key(payload.credential_type, payload.title, payload.issuer)
    existing = db.scalar(
        select(CandidateCredential).where(
            CandidateCredential.candidate_id == candidate_id,
            CandidateCredential.dedup_key == dkey,
        )
    )
    if existing is not None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "DUPLICATE_CREDENTIAL",
            "An equivalent credential already exists for this candidate.",
        )

    p_issue = _parse_date_hint(payload.issue_date_text)
    p_expiry = _parse_date_hint(payload.expiry_date_text)
    flags = _compute_credential_flags(
        issuer=payload.issuer,
        credential_identifier=payload.credential_identifier,
        parsed_issue=p_issue,
        parsed_expiry=p_expiry,
        confidence=1.0,
    )
    has_evidence = bool(
        payload.evidence_block_id or payload.source_snippet or payload.issuer_reference
    )
    init_status = (
        "expired"
        if "EXPIRED_DATE" in flags
        else ("evidence_received" if has_evidence else "pending")
    )

    now = datetime.now(UTC)
    cred = CandidateCredential(
        id=uuid.uuid4(),
        candidate_id=candidate_id,
        resume_id=payload.resume_id,
        evidence_block_id=payload.evidence_block_id,
        credential_type=payload.credential_type,
        title=payload.title.strip(),
        issuer=payload.issuer.strip() if payload.issuer else None,
        credential_identifier=(
            payload.credential_identifier.strip() if payload.credential_identifier else None
        ),
        issue_date_text=payload.issue_date_text.strip() if payload.issue_date_text else None,
        expiry_date_text=payload.expiry_date_text.strip() if payload.expiry_date_text else None,
        parsed_issue_date=p_issue,
        parsed_expiry_date=p_expiry,
        status=init_status,
        verification_method="candidate_attestation",
        issuer_reference=payload.issuer_reference.strip() if payload.issuer_reference else None,
        source_snippet=payload.source_snippet.strip() if payload.source_snippet else None,
        evidence_purged=False,
        confidence=1.0,
        flags_json=flags,
        consent_recorded=payload.consent_recorded,
        consent_recorded_at=now if payload.consent_recorded else None,
        dedup_key=dkey,
    )
    db.add(cred)
    db.flush()
    db.add(
        CredentialVerificationEvent(
            credential_id=cred.id,
            actor_id=user_id,
            actor_role=actor_role,
            action="CREATED",
            previous_status=None,
            new_status=init_status,
            verification_method="candidate_attestation",
            issuer_reference=cred.issuer_reference,
            rationale="Credential record submitted for verification.",
            metadata_json={"flags": flags, "consent_recorded": payload.consent_recorded},
        )
    )
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="CREDENTIAL_CREATED",
        entity_type="candidate_credential",
        entity_id=cred.id,
        metadata={"candidate_id": str(candidate_id), "credential_type": cred.credential_type},
    )
    db.commit()
    db.refresh(cred)
    return CandidateCredentialOut.model_validate(cred)


def list_candidate_credentials(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
) -> list[CandidateCredentialOut]:
    _authorize_candidate_scope(db, candidate_id=candidate_id, user_id=user_id, roles=roles)
    rows = db.scalars(
        select(CandidateCredential)
        .where(CandidateCredential.candidate_id == candidate_id)
        .order_by(CandidateCredential.created_at.desc())
    ).all()
    return [CandidateCredentialOut.model_validate(r) for r in rows]


def get_credential_detail(
    db: Session,
    *,
    credential_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
) -> CredentialDetailOut:
    cred = db.scalar(
        select(CandidateCredential)
        .where(CandidateCredential.id == credential_id)
        .options(selectinload(CandidateCredential.events))
    )
    if cred is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CREDENTIAL_NOT_FOUND", "Credential not found.")
    _authorize_candidate_scope(db, candidate_id=cred.candidate_id, user_id=user_id, roles=roles)
    return CredentialDetailOut(
        credential=CandidateCredentialOut.model_validate(cred),
        events=[CredentialVerificationEventOut.model_validate(ev) for ev in cred.events],
    )


def attach_credential_evidence(
    db: Session,
    *,
    credential_id: uuid.UUID,
    payload: CredentialAttachEvidenceIn,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> CandidateCredentialOut:
    cred = db.scalar(
        select(CandidateCredential).where(CandidateCredential.id == credential_id).with_for_update()
    )
    if cred is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CREDENTIAL_NOT_FOUND", "Credential not found.")
    _authorize_candidate_scope(db, candidate_id=cred.candidate_id, user_id=user_id, roles=roles)

    if payload.resume_id is not None:
        res = db.get(Resume, payload.resume_id)
        if res is None or res.candidate_id != cred.candidate_id or res.deleted_at is not None:
            raise AppError(status.HTTP_404_NOT_FOUND, "RESUME_NOT_FOUND", "Resume not found.")
        cred.resume_id = payload.resume_id
    if payload.evidence_block_id is not None:
        blk = db.get(ResumeEvidenceBlock, payload.evidence_block_id)
        if blk is None or blk.candidate_id != cred.candidate_id:
            raise AppError(
                status.HTTP_404_NOT_FOUND,
                "EVIDENCE_BLOCK_NOT_FOUND",
                "Evidence block not found for candidate.",
            )
        cred.evidence_block_id = payload.evidence_block_id
    if payload.credential_identifier is not None:
        cred.credential_identifier = payload.credential_identifier.strip() or None
    if payload.issuer_reference is not None:
        cred.issuer_reference = payload.issuer_reference.strip() or None
    if payload.source_snippet is not None:
        cred.source_snippet = payload.source_snippet.strip() or None
        cred.evidence_purged = False
    if payload.consent_recorded is not None:
        cred.consent_recorded = payload.consent_recorded
        cred.consent_recorded_at = datetime.now(UTC) if payload.consent_recorded else None

    prev = cred.status
    if cred.status == "pending":
        cred.status = "evidence_received"
    cred.flags_json = _compute_credential_flags(
        issuer=cred.issuer,
        credential_identifier=cred.credential_identifier,
        parsed_issue=cred.parsed_issue_date,
        parsed_expiry=cred.parsed_expiry_date,
        confidence=cred.confidence,
    )
    cred.review_version += 1

    db.add(
        CredentialVerificationEvent(
            credential_id=cred.id,
            actor_id=user_id,
            actor_role=actor_role,
            action="EVIDENCE_ATTACHED",
            previous_status=prev,
            new_status=cred.status,
            verification_method=cred.verification_method,
            issuer_reference=cred.issuer_reference,
            rationale=payload.note.strip(),
            metadata_json={"consent_recorded": cred.consent_recorded},
        )
    )
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="CREDENTIAL_EVIDENCE_ATTACHED",
        entity_type="candidate_credential",
        entity_id=cred.id,
        metadata={"candidate_id": str(cred.candidate_id), "new_status": cred.status},
    )
    db.commit()
    db.refresh(cred)
    return CandidateCredentialOut.model_validate(cred)


def decide_credential_verification(
    db: Session,
    *,
    credential_id: uuid.UUID,
    payload: CredentialDecisionIn,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> CandidateCredentialOut:
    if not (roles & _PRIVILEGED_ROLES):
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only authorized reviewers, recruiters, or admins can record verification decisions.",
        )

    cred = db.scalar(
        select(CandidateCredential).where(CandidateCredential.id == credential_id).with_for_update()
    )
    if cred is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CREDENTIAL_NOT_FOUND", "Credential not found.")

    if cred.review_version != payload.expected_review_version:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "STALE_REVIEW_VERSION",
            "Credential record was modified concurrently; refresh and retry.",
        )

    if payload.new_status == "verified":
        if not cred.consent_recorded:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "CONSENT_REQUIRED",
                "Candidate verification consent must be recorded before marking verified.",
            )
        if (
            cred.parsed_expiry_date is not None
            and cred.parsed_expiry_date < datetime.now(UTC).date()
        ):
            raise AppError(
                status.HTTP_409_CONFLICT,
                "CREDENTIAL_EXPIRED",
                "An expired credential cannot be marked verified; record status as expired.",
            )
        has_supporting = bool(
            cred.evidence_block_id or (cred.source_snippet and not cred.evidence_purged)
        )
        effective_ref = (
            payload.issuer_reference.strip() if payload.issuer_reference else cred.issuer_reference
        )
        if not has_supporting and not effective_ref:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "VERIFICATION_EVIDENCE_REQUIRED",
                "Verification requires supporting document evidence or an issuer reference.",
            )
        if payload.verification_method == "issuer_registry" and not effective_ref:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "ISSUER_REFERENCE_REQUIRED",
                "Issuer reference is required for issuer_registry verification.",
            )

    prev = cred.status
    cred.status = payload.new_status
    cred.verification_method = payload.verification_method
    if payload.issuer_reference is not None:
        cred.issuer_reference = payload.issuer_reference.strip() or None
    cred.reviewer_id = user_id
    cred.reviewed_at = datetime.now(UTC)
    cred.decision_rationale = payload.rationale.strip()
    cred.review_version += 1

    action_map = {
        "under_review": "SUBMITTED_FOR_REVIEW",
        "verified": "VERIFIED",
        "rejected": "REJECTED",
        "expired": "MARKED_EXPIRED",
        "unable_to_verify": "MARKED_UNABLE_TO_VERIFY",
    }

    if cred.profile_entry_id is not None:
        entry = db.get(CandidateProfileEntry, cred.profile_entry_id)
        if entry is not None:
            if payload.new_status == "verified":
                entry.review_status = "CONFIRMED"
            elif payload.new_status in ("rejected", "expired", "unable_to_verify"):
                entry.review_status = "UNCERTAIN"

    db.add(
        CredentialVerificationEvent(
            credential_id=cred.id,
            actor_id=user_id,
            actor_role=actor_role,
            action=action_map[payload.new_status],
            previous_status=prev,
            new_status=payload.new_status,
            verification_method=payload.verification_method,
            issuer_reference=cred.issuer_reference,
            rationale=payload.rationale.strip(),
            metadata_json={"review_version": cred.review_version},
        )
    )
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action=f"CREDENTIAL_{action_map[payload.new_status]}",
        entity_type="candidate_credential",
        entity_id=cred.id,
        metadata={
            "candidate_id": str(cred.candidate_id),
            "previous_status": prev,
            "new_status": payload.new_status,
            "verification_method": payload.verification_method,
        },
    )
    db.flush()
    _sync_downstream(db, candidate_id=cred.candidate_id)
    db.commit()
    db.refresh(cred)
    return CandidateCredentialOut.model_validate(cred)


def dispute_or_correct_credential(
    db: Session,
    *,
    credential_id: uuid.UUID,
    payload: CredentialDisputeIn,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> CandidateCredentialOut:
    cred = db.scalar(
        select(CandidateCredential).where(CandidateCredential.id == credential_id).with_for_update()
    )
    if cred is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CREDENTIAL_NOT_FOUND", "Credential not found.")
    _authorize_candidate_scope(db, candidate_id=cred.candidate_id, user_id=user_id, roles=roles)

    if cred.review_version != payload.expected_review_version:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "STALE_REVIEW_VERSION",
            "Credential record was modified concurrently; refresh and retry.",
        )

    prev = cred.status
    if payload.title is not None and payload.title.strip():
        cred.title = payload.title.strip()
    if payload.issuer is not None:
        cred.issuer = payload.issuer.strip() or None
    if payload.credential_identifier is not None:
        cred.credential_identifier = payload.credential_identifier.strip() or None
    if payload.issue_date_text is not None:
        cred.issue_date_text = payload.issue_date_text.strip() or None
        cred.parsed_issue_date = _parse_date_hint(cred.issue_date_text)
    if payload.expiry_date_text is not None:
        cred.expiry_date_text = payload.expiry_date_text.strip() or None
        cred.parsed_expiry_date = _parse_date_hint(cred.expiry_date_text)
    if payload.issuer_reference is not None:
        cred.issuer_reference = payload.issuer_reference.strip() or None
    if payload.consent_recorded is not None:
        cred.consent_recorded = payload.consent_recorded
        cred.consent_recorded_at = datetime.now(UTC) if payload.consent_recorded else None

    # Corrections/disputes invalidate prior verification and require re-verification
    cred.status = "under_review" if payload.action == "REVERIFICATION_REQUESTED" else "pending"
    cred.verification_method = "candidate_attestation"
    cred.reviewer_id = None
    cred.reviewed_at = None
    cred.flags_json = _compute_credential_flags(
        issuer=cred.issuer,
        credential_identifier=cred.credential_identifier,
        parsed_issue=cred.parsed_issue_date,
        parsed_expiry=cred.parsed_expiry_date,
        confidence=cred.confidence,
    )
    cred.review_version += 1

    if cred.profile_entry_id is not None:
        entry = db.get(CandidateProfileEntry, cred.profile_entry_id)
        if entry is not None:
            entry.review_status = "CORRECTED" if payload.action == "CORRECTED" else "UNCERTAIN"

    db.add(
        CredentialVerificationEvent(
            credential_id=cred.id,
            actor_id=user_id,
            actor_role=actor_role,
            action=payload.action,
            previous_status=prev,
            new_status=cred.status,
            verification_method=cred.verification_method,
            issuer_reference=cred.issuer_reference,
            rationale=payload.rationale.strip(),
            metadata_json={"review_version": cred.review_version},
        )
    )
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action=f"CREDENTIAL_{payload.action}",
        entity_type="candidate_credential",
        entity_id=cred.id,
        metadata={"candidate_id": str(cred.candidate_id), "previous_status": prev},
    )
    db.flush()
    _sync_downstream(db, candidate_id=cred.candidate_id)
    db.commit()
    db.refresh(cred)
    return CandidateCredentialOut.model_validate(cred)


def check_external_issuer(
    db: Session,
    *,
    credential_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
) -> ExternalVerificationCheckOut:
    if not (roles & _PRIVILEGED_ROLES):
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only authorized reviewers, recruiters, or admins may query external "
            "verification providers.",
        )
    cred = db.get(CandidateCredential, credential_id)
    if cred is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CREDENTIAL_NOT_FOUND", "Credential not found.")

    provider = get_credential_verification_provider()
    result = provider.verify_credential(
        credential_type=cred.credential_type,
        title=cred.title,
        issuer=cred.issuer,
        credential_identifier=cred.credential_identifier,
    )
    return ExternalVerificationCheckOut(
        provider_name=result.provider_name,
        available=result.available,
        status=result.status,
        detail=result.detail,
    )


def redact_credentials_for_resume(
    db: Session,
    *,
    resume_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
) -> int:
    """Redact document snippets on credentials linked to a deleted resume."""
    creds = db.scalars(
        select(CandidateCredential).where(CandidateCredential.resume_id == resume_id)
    ).all()
    for cred in creds:
        cred.source_snippet = None
        cred.evidence_purged = True
        cred.resume_id = None
        cred.evidence_block_id = None
        db.add(
            CredentialVerificationEvent(
                credential_id=cred.id,
                actor_id=actor_id,
                actor_role=actor_role,
                action="EVIDENCE_PURGED",
                previous_status=cred.status,
                new_status=cred.status,
                verification_method=cred.verification_method,
                rationale="Source resume deleted; document snippet redacted for privacy.",
                metadata_json={"redacted_resume_id": str(resume_id)},
            )
        )
    return len(creds)
