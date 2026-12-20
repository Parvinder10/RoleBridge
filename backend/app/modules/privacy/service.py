import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.storage import StorageBackend, StorageError
from app.models.assessments import AssessmentCriterionResult, CandidateAssessment
from app.models.credentials import CandidateCredential
from app.models.data_workspace import TalentRecord
from app.models.extraction import (
    ResumeEvidenceBlock,
    ResumeEvidenceCorrection,
    ResumeExtraction,
)
from app.models.identity import User, UserSession
from app.models.profiles import (
    CandidateProfileEntry,
    CandidateSkill,
    ProfileExtraction,
    ProfileFieldCorrection,
)
from app.models.resumes import Resume
from app.models.search import CandidateSearchDocument
from app.modules.assessments.service import redact_assessment_evidence_for_resume
from app.modules.audit.service import record_audit_event
from app.modules.background_jobs.service import enqueue_job
from app.modules.resumes.service import get_candidate_for_user
from app.modules.talent_graph.service import remove_subject_from_graph


def export_candidate_data(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
) -> dict[str, Any]:
    candidate = get_candidate_for_user(db, user_id)
    resumes = db.scalars(
        select(Resume).where(Resume.candidate_id == candidate.id).order_by(Resume.created_at.desc())
    ).all()
    skills = db.scalars(
        select(CandidateSkill).where(CandidateSkill.candidate_id == candidate.id)
    ).all()
    entries = db.scalars(
        select(CandidateProfileEntry).where(CandidateProfileEntry.candidate_id == candidate.id)
    ).all()
    assessments = db.scalars(
        select(CandidateAssessment)
        .where(CandidateAssessment.candidate_id == candidate.id)
        .order_by(CandidateAssessment.created_at.desc())
    ).all()
    credentials = db.scalars(
        select(CandidateCredential)
        .where(CandidateCredential.candidate_id == candidate.id)
        .order_by(CandidateCredential.created_at.desc())
    ).all()

    assessment_items = []
    for a in assessments:
        criteria = db.scalars(
            select(AssessmentCriterionResult).where(AssessmentCriterionResult.assessment_id == a.id)
        ).all()
        assessment_items.append(
            {
                "id": str(a.id),
                "job_id": str(a.job_id),
                "job_version_id": str(a.job_version_id),
                "assessment_version": a.assessment_version,
                "overall_status": a.overall_status,
                "human_review_status": a.human_review_status,
                "created_at": a.created_at.isoformat(),
                "criteria": [
                    {
                        "status": c.status,
                        "candidate_explanation": c.candidate_explanation,
                        "missing_information": c.missing_information,
                    }
                    for c in criteria
                ],
            }
        )

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="CANDIDATE_DATA_EXPORTED",
        entity_type="candidate",
        entity_id=candidate.id,
        metadata={"resume_count": len(resumes), "assessment_count": len(assessments)},
    )
    db.commit()

    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "candidate": {
            "id": str(candidate.id),
            "full_name": candidate.full_name,
            "email": candidate.email,
        },
        "resumes": [
            {
                "id": str(r.id),
                "original_filename": r.original_filename,
                "detected_file_type": r.detected_file_type,
                "file_size_bytes": r.file_size_bytes,
                "status": r.status,
                "is_active": r.is_active,
                "created_at": r.created_at.isoformat(),
                "deleted_at": r.deleted_at.isoformat() if r.deleted_at else None,
            }
            for r in resumes
        ],
        "skills": [
            {
                "id": str(s.id),
                "normalized_name": s.normalized_name,
                "original_text": s.original_text,
                "evidence_type": s.evidence_type,
                "review_status": s.review_status,
            }
            for s in skills
        ],
        "profile_entries": [
            {
                "id": str(e.id),
                "entry_type": e.entry_type,
                "title": e.title,
                "organization": e.organization,
                "start_date_text": e.start_date_text,
                "end_date_text": e.end_date_text,
                "review_status": e.review_status,
            }
            for e in entries
        ],
        "assessments": assessment_items,
        "credentials": [
            {
                "id": str(c.id),
                "credential_type": c.credential_type,
                "title": c.title,
                "issuer": c.issuer,
                "status": c.status,
                "verification_method": c.verification_method,
                "consent_recorded": c.consent_recorded,
            }
            for c in credentials
        ],
    }


def anonymize_candidate_account(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    storage: StorageBackend,
) -> dict[str, Any]:
    candidate = get_candidate_for_user(db, user_id)
    now = datetime.now(UTC)

    resumes = db.scalars(
        select(Resume).where(Resume.candidate_id == candidate.id, Resume.deleted_at.is_(None))
    ).all()

    keys_to_delete: list[tuple[uuid.UUID, str]] = []
    redacted_criteria_total = 0

    for resume in resumes:
        if resume.storage_key:
            keys_to_delete.append((resume.id, resume.storage_key))
        resume.status = "DELETED"
        resume.is_active = False
        resume.deleted_at = now

        skill_ids_stmt = select(CandidateSkill.id).where(CandidateSkill.resume_id == resume.id)
        entry_ids_stmt = select(CandidateProfileEntry.id).where(
            CandidateProfileEntry.resume_id == resume.id
        )
        db.execute(
            delete(ProfileFieldCorrection).where(
                (ProfileFieldCorrection.target_id.in_(skill_ids_stmt))
                | (ProfileFieldCorrection.target_id.in_(entry_ids_stmt))
            )
        )
        db.execute(delete(CandidateSkill).where(CandidateSkill.resume_id == resume.id))
        db.execute(
            delete(CandidateProfileEntry).where(CandidateProfileEntry.resume_id == resume.id)
        )
        db.execute(delete(ProfileExtraction).where(ProfileExtraction.resume_id == resume.id))
        db.execute(
            delete(CandidateSearchDocument).where(CandidateSearchDocument.resume_id == resume.id)
        )

        block_ids_stmt = select(ResumeEvidenceBlock.id).where(
            ResumeEvidenceBlock.resume_id == resume.id
        )
        db.execute(
            delete(ResumeEvidenceCorrection).where(
                ResumeEvidenceCorrection.evidence_block_id.in_(block_ids_stmt)
            )
        )
        db.execute(delete(ResumeEvidenceBlock).where(ResumeEvidenceBlock.resume_id == resume.id))
        db.execute(delete(ResumeExtraction).where(ResumeExtraction.resume_id == resume.id))

        redacted_criteria_total += redact_assessment_evidence_for_resume(db, resume_id=resume.id)

    candidate.full_name = "[ANONYMIZED]"
    candidate.email = f"anonymized-{candidate.id}@redacted.local"

    user = db.get(User, user_id)
    if user is not None:
        user.is_active = False
        user.email = f"anonymized-{user.id}@redacted.local"

    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )

    remove_subject_from_graph(db, node_type="candidate", entity_id=candidate.id)
    linked_recs = db.scalars(
        select(TalentRecord).where(TalentRecord.candidate_id == candidate.id)
    ).all()
    for tr in linked_recs:
        tr.full_name = "[ANONYMIZED]"
        tr.email = None
        tr.record_status = "ANONYMIZED"
        tr.deleted_at = now
        remove_subject_from_graph(db, node_type="talent_record", entity_id=tr.id)

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="CANDIDATE_ANONYMIZED",
        entity_type="candidate",
        entity_id=candidate.id,
        metadata={
            "resumes_deleted": len(resumes),
            "redacted_assessment_criteria": redacted_criteria_total,
        },
    )
    db.commit()

    for resume_id, storage_key in keys_to_delete:
        try:
            storage.delete(storage_key)
            resume_row = db.get(Resume, resume_id)
            if resume_row is not None:
                resume_row.storage_key = None
                db.commit()
        except StorageError:
            enqueue_job(
                db,
                job_type="storage.delete_blob",
                idempotency_key=f"storage_delete:resume:{resume_id}",
                payload={
                    "kind": "resume",
                    "entity_id": str(resume_id),
                    "storage_key": storage_key,
                },
            )
            db.commit()

    return {
        "status": "ANONYMIZED",
        "candidate_id": str(candidate.id),
        "resumes_deleted": len(resumes),
        "redacted_assessment_criteria": redacted_criteria_total,
    }
