import uuid
from datetime import UTC, datetime

from fastapi import UploadFile, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.storage import StorageBackend, StorageError, create_private_storage
from app.models.extraction import (
    ResumeEvidenceBlock,
    ResumeEvidenceCorrection,
    ResumeExtraction,
)
from app.models.identity import Candidate, RoleName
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
from app.modules.resumes.validator import (
    UploadValidationError,
    sanitize_display_filename,
    stream_and_validate_upload,
)
from app.schemas.resumes import ResumeOut


def get_resume_storage() -> StorageBackend:
    return create_private_storage(
        kind="resumes",
        local_root=get_settings().resume_storage_root,
    )


def get_candidate_for_user(db: Session, user_id: uuid.UUID) -> Candidate:
    candidate = db.scalar(select(Candidate).where(Candidate.user_id == user_id))
    if candidate is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "CANDIDATE_PROFILE_NOT_FOUND",
            "No candidate profile linked to this user.",
        )
    return candidate


async def upload_candidate_resume(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    upload: UploadFile,
    storage: StorageBackend,
) -> ResumeOut:
    settings = get_settings()
    candidate = get_candidate_for_user(db, user_id)

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="RESUME_UPLOAD_ATTEMPTED",
        entity_type="candidate",
        entity_id=candidate.id,
        metadata={"filename": sanitize_display_filename(upload.filename)},
    )
    db.commit()

    active_count = db.scalar(
        select(func.count(Resume.id)).where(
            Resume.candidate_id == candidate.id,
            Resume.status == "VALIDATED",
            Resume.deleted_at.is_(None),
        )
    )
    if (active_count or 0) >= settings.resume_max_active_per_candidate:
        record_audit_event(
            db,
            actor_id=user_id,
            actor_role=actor_role,
            action="RESUME_UPLOAD_REJECTED",
            entity_type="candidate",
            entity_id=candidate.id,
            metadata={"reason": "MAX_RESUMES_EXCEEDED"},
        )
        db.commit()
        raise AppError(
            status.HTTP_409_CONFLICT,
            "MAX_RESUMES_EXCEEDED",
            f"Maximum of {settings.resume_max_active_per_candidate} active resumes reached.",
        )

    try:
        validated = await stream_and_validate_upload(upload, max_bytes=settings.resume_max_bytes)
    except UploadValidationError as exc:
        rejected = Resume(
            candidate_id=candidate.id,
            original_filename=sanitize_display_filename(upload.filename),
            detected_file_type="unknown",
            declared_mime_type=(upload.content_type or "unknown")[:128],
            file_size_bytes=0,
            sha256_checksum="0" * 64,
            storage_key=None,
            status="REJECTED",
            is_active=False,
            failure_reason_code=exc.code,
        )
        db.add(rejected)
        db.flush()
        record_audit_event(
            db,
            actor_id=user_id,
            actor_role=actor_role,
            action="RESUME_UPLOAD_REJECTED",
            entity_type="resume",
            entity_id=rejected.id,
            metadata={"reason": exc.code},
        )
        db.commit()
        raise

    try:
        duplicate = db.scalar(
            select(Resume).where(
                Resume.candidate_id == candidate.id,
                Resume.sha256_checksum == validated.sha256_checksum,
                Resume.status == "VALIDATED",
                Resume.deleted_at.is_(None),
            )
        )
        if duplicate is not None:
            record_audit_event(
                db,
                actor_id=user_id,
                actor_role=actor_role,
                action="RESUME_UPLOAD_REJECTED",
                entity_type="candidate",
                entity_id=candidate.id,
                metadata={"reason": "DUPLICATE_RESUME", "existing_resume_id": str(duplicate.id)},
            )
            db.commit()
            raise AppError(
                status.HTTP_409_CONFLICT,
                "DUPLICATE_RESUME",
                "This exact resume file has already been uploaded.",
                {"existing_resume_id": str(duplicate.id)},
            )

        storage_key = f"{uuid.uuid4()}.{validated.detected_file_type}"
        has_active = (
            db.scalar(
                select(Resume.id).where(
                    Resume.candidate_id == candidate.id,
                    Resume.is_active.is_(True),
                    Resume.deleted_at.is_(None),
                )
            )
            is not None
        )

        resume = Resume(
            candidate_id=candidate.id,
            original_filename=validated.sanitized_filename,
            detected_file_type=validated.detected_file_type,
            declared_mime_type=validated.declared_mime_type,
            file_size_bytes=validated.file_size_bytes,
            sha256_checksum=validated.sha256_checksum,
            storage_key=storage_key,
            status="UPLOADED",
            is_active=not has_active,
        )
        db.add(resume)
        db.flush()

        try:
            storage.save_from_temp(validated.temp_path, storage_key)
        except StorageError as exc:
            db.rollback()
            raise AppError(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "STORAGE_ERROR",
                "Failed to store validated resume safely.",
            ) from exc

        resume.status = "VALIDATED"
        record_audit_event(
            db,
            actor_id=user_id,
            actor_role=actor_role,
            action="RESUME_UPLOAD_ACCEPTED",
            entity_type="resume",
            entity_id=resume.id,
            metadata={
                "candidate_id": str(candidate.id),
                "file_type": resume.detected_file_type,
                "file_size_bytes": resume.file_size_bytes,
                "is_active": resume.is_active,
            },
        )
        db.commit()
        db.refresh(resume)
        return ResumeOut.model_validate(resume)
    finally:
        validated.temp_path.unlink(missing_ok=True)


def list_candidate_resumes(db: Session, *, user_id: uuid.UUID) -> list[ResumeOut]:
    candidate = get_candidate_for_user(db, user_id)
    stmt = (
        select(Resume)
        .where(
            Resume.candidate_id == candidate.id,
            Resume.status == "VALIDATED",
            Resume.deleted_at.is_(None),
        )
        .order_by(Resume.created_at.desc())
    )
    return [ResumeOut.model_validate(r) for r in db.scalars(stmt).all()]


def get_resume_metadata(
    db: Session,
    *,
    resume_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
) -> ResumeOut:
    resume = db.get(Resume, resume_id)
    if resume is None or resume.deleted_at is not None:
        raise AppError(status.HTTP_404_NOT_FOUND, "RESUME_NOT_FOUND", "Resume not found.")

    is_privileged = bool(
        roles & {RoleName.ADMIN.value, RoleName.RECRUITER.value, RoleName.REVIEWER.value}
    )
    if not is_privileged:
        candidate = get_candidate_for_user(db, user_id)
        if resume.candidate_id != candidate.id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "You do not have permission to access this resume.",
            )

    return ResumeOut.model_validate(resume)


def activate_candidate_resume(
    db: Session,
    *,
    resume_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
) -> ResumeOut:
    candidate = get_candidate_for_user(db, user_id)
    resume = db.get(Resume, resume_id)
    if resume is None or resume.deleted_at is not None:
        raise AppError(status.HTTP_404_NOT_FOUND, "RESUME_NOT_FOUND", "Resume not found.")
    if resume.candidate_id != candidate.id:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "You do not have permission to modify this resume.",
        )
    if resume.status != "VALIDATED":
        raise AppError(
            status.HTTP_409_CONFLICT,
            "RESUME_NOT_VALIDATED",
            "Only validated resumes can be marked as active.",
        )

    # Serialize concurrent activations for the same candidate.
    db.scalar(select(Candidate).where(Candidate.id == candidate.id).with_for_update())

    previous_active = db.scalar(
        select(Resume).where(
            Resume.candidate_id == candidate.id,
            Resume.is_active.is_(True),
            Resume.deleted_at.is_(None),
            Resume.id != resume.id,
        )
    )
    if previous_active is not None:
        previous_active.is_active = False
        db.flush()

    resume.is_active = True
    resume.updated_at = datetime.now(UTC)

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="ACTIVE_RESUME_CHANGED",
        entity_type="resume",
        entity_id=resume.id,
        metadata={
            "candidate_id": str(candidate.id),
            "previous_resume_id": str(previous_active.id) if previous_active else None,
        },
    )
    db.commit()
    db.refresh(resume)
    return ResumeOut.model_validate(resume)


def delete_candidate_resume(
    db: Session,
    *,
    resume_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    storage: StorageBackend,
) -> None:
    candidate = get_candidate_for_user(db, user_id)
    resume = db.scalar(
        select(Resume)
        .where(Resume.id == resume_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if resume is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "RESUME_NOT_FOUND", "Resume not found.")
    if resume.candidate_id != candidate.id:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "You do not have permission to delete this resume.",
        )

    if resume.status == "DELETED" or resume.deleted_at is not None:
        # Retry orphaned storage cleanup if a previous storage deletion failed.
        if resume.storage_key:
            try:
                storage.delete(resume.storage_key)
            except StorageError as exc:
                raise AppError(
                    status.HTTP_500_INTERNAL_SERVER_ERROR,
                    "STORAGE_DELETE_FAILED",
                    "Failed to delete resume file from private storage.",
                ) from exc
            resume.storage_key = None
            db.commit()
        return

    key_to_delete = resume.storage_key
    resume.status = "DELETED"
    resume.is_active = False
    resume.deleted_at = datetime.now(UTC)

    # Purge extracted text, structured profile items, and corrections on resume deletion.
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
    db.execute(delete(CandidateProfileEntry).where(CandidateProfileEntry.resume_id == resume.id))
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

    from app.modules.credentials.service import redact_credentials_for_resume
    from app.modules.talent_graph.service import sync_candidate_profile_to_graph

    redacted_count = redact_assessment_evidence_for_resume(db, resume_id=resume.id)
    redacted_creds = redact_credentials_for_resume(
        db, resume_id=resume.id, actor_id=user_id, actor_role=actor_role
    )
    sync_candidate_profile_to_graph(db, candidate_id=candidate.id)

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="RESUME_DELETED",
        entity_type="resume",
        entity_id=resume.id,
        metadata={
            "candidate_id": str(candidate.id),
            "redacted_assessment_criteria": redacted_count,
            "redacted_credentials": redacted_creds,
        },
    )
    db.commit()

    if key_to_delete:
        try:
            storage.delete(key_to_delete)
        except StorageError as exc:
            enqueue_job(
                db,
                job_type="storage.delete_blob",
                idempotency_key=f"storage_delete:resume:{resume.id}",
                payload={
                    "kind": "resume",
                    "entity_id": str(resume.id),
                    "storage_key": key_to_delete,
                },
            )
            db.commit()
            raise AppError(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "STORAGE_DELETE_FAILED",
                "Failed to delete resume file from private storage.",
            ) from exc
        resume.storage_key = None
        db.commit()
