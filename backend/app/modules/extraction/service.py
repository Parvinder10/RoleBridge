import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.core.storage import StorageBackend, StorageError
from app.models.extraction import (
    ResumeEvidenceBlock,
    ResumeEvidenceCorrection,
    ResumeExtraction,
)
from app.models.identity import RoleName
from app.models.resumes import Resume
from app.modules.audit.service import record_audit_event
from app.modules.extraction.extractor import ExtractionFailure, extract_resume_bytes
from app.modules.resumes.service import get_candidate_for_user
from app.schemas.extraction import (
    EvidenceBlockOut,
    EvidenceCorrectionIn,
    EvidenceCorrectionOut,
    ResumeEvidenceOut,
    ResumeExtractionOut,
)


def _authorize_resume_access(
    db: Session,
    *,
    resume_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
    require_owner: bool = False,
) -> Resume:
    resume = db.get(Resume, resume_id)
    if resume is None or resume.deleted_at is not None or resume.status == "DELETED":
        raise AppError(status.HTTP_404_NOT_FOUND, "RESUME_NOT_FOUND", "Resume not found.")

    is_privileged = bool(
        roles & {RoleName.ADMIN.value, RoleName.RECRUITER.value, RoleName.REVIEWER.value}
    )
    if require_owner or not is_privileged:
        candidate = get_candidate_for_user(db, user_id)
        if resume.candidate_id != candidate.id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "You do not have permission to access this resume.",
            )
    return resume


def run_resume_extraction(
    db: Session,
    *,
    resume_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    storage: StorageBackend,
    force: bool = False,
) -> ResumeExtractionOut:
    # Only candidate owner, recruiter, or admin may trigger extraction.
    can_trigger_privileged = bool(roles & {RoleName.ADMIN.value, RoleName.RECRUITER.value})
    resume = _authorize_resume_access(
        db,
        resume_id=resume_id,
        user_id=user_id,
        roles=roles if can_trigger_privileged else {RoleName.CANDIDATE.value},
        require_owner=not can_trigger_privileged,
    )

    # Lock resume row first and re-verify it was not concurrently deleted.
    locked_resume = db.scalar(
        select(Resume)
        .where(Resume.id == resume.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        locked_resume is None
        or locked_resume.deleted_at is not None
        or locked_resume.status != "VALIDATED"
        or not locked_resume.storage_key
    ):
        raise AppError(
            status.HTTP_409_CONFLICT,
            "RESUME_NOT_VALIDATED",
            "Only validated, non-deleted resumes can be extracted.",
        )
    resume = locked_resume

    latest = db.scalar(
        select(ResumeExtraction)
        .where(ResumeExtraction.resume_id == resume.id)
        .order_by(ResumeExtraction.extraction_version.desc())
    )
    if latest is not None and latest.status == "COMPLETED" and not force:
        return ResumeExtractionOut.model_validate(latest)

    max_ver = db.scalar(
        select(func.coalesce(func.max(ResumeExtraction.extraction_version), 0)).where(
            ResumeExtraction.resume_id == resume.id
        )
    )
    next_ver = int(max_ver or 0) + 1

    try:
        raw_bytes = storage.read_bytes(resume.storage_key)
    except StorageError as exc:
        raise AppError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "STORAGE_READ_FAILED",
            "Failed to read resume from private storage.",
        ) from exc

    now = datetime.now(UTC)
    default_extractor = "pypdf" if resume.detected_file_type == "pdf" else "python-docx"

    try:
        output = extract_resume_bytes(raw_bytes, resume.detected_file_type)
    except ExtractionFailure as exc:
        failed = ResumeExtraction(
            resume_id=resume.id,
            candidate_id=resume.candidate_id,
            extraction_version=next_ver,
            status="FAILED",
            extractor_name=default_extractor,
            extractor_version="unknown",
            extraction_method=f"{resume.detected_file_type}_text",
            confidence=0.0,
            quality_flags_json=exc.quality_flags,
            diagnostics_json=exc.diagnostics,
            page_count=None,
            block_count=0,
            error_code=exc.error_code,
            completed_at=now,
        )
        db.add(failed)
        db.flush()
        record_audit_event(
            db,
            actor_id=user_id,
            actor_role=actor_role,
            action="RESUME_EXTRACTION_FAILED",
            entity_type="resume_extraction",
            entity_id=failed.id,
            metadata={
                "resume_id": str(resume.id),
                "extraction_version": next_ver,
                "error_code": exc.error_code,
            },
        )
        db.commit()
        db.refresh(failed)
        return ResumeExtractionOut.model_validate(failed)

    extraction = ResumeExtraction(
        resume_id=resume.id,
        candidate_id=resume.candidate_id,
        extraction_version=next_ver,
        status="COMPLETED",
        extractor_name=output.extractor_name,
        extractor_version=output.extractor_version,
        extraction_method=output.extraction_method,
        confidence=output.confidence,
        quality_flags_json=output.quality_flags,
        diagnostics_json=output.diagnostics,
        page_count=output.page_count,
        block_count=len(output.blocks),
        error_code=None,
        completed_at=now,
    )
    db.add(extraction)
    db.flush()

    for blk in output.blocks:
        db.add(
            ResumeEvidenceBlock(
                extraction_id=extraction.id,
                resume_id=resume.id,
                candidate_id=resume.candidate_id,
                block_index=blk.block_index,
                block_type=blk.block_type,
                page_number=blk.page_number,
                extraction_method=blk.extraction_method,
                confidence=blk.confidence,
                section_hint=blk.section_hint,
                raw_text=blk.raw_text,
                char_start=blk.char_start,
                char_end=blk.char_end,
            )
        )

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="RESUME_EXTRACTION_COMPLETED",
        entity_type="resume_extraction",
        entity_id=extraction.id,
        metadata={
            "resume_id": str(resume.id),
            "extraction_version": next_ver,
            "block_count": len(output.blocks),
            "page_count": output.page_count,
        },
    )
    db.commit()
    db.refresh(extraction)
    return ResumeExtractionOut.model_validate(extraction)


def list_resume_extractions(
    db: Session,
    *,
    resume_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
) -> list[ResumeExtractionOut]:
    resume = _authorize_resume_access(db, resume_id=resume_id, user_id=user_id, roles=roles)
    stmt = (
        select(ResumeExtraction)
        .where(ResumeExtraction.resume_id == resume.id)
        .order_by(ResumeExtraction.extraction_version.desc())
    )
    return [ResumeExtractionOut.model_validate(e) for e in db.scalars(stmt).all()]


def get_resume_evidence(
    db: Session,
    *,
    resume_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
) -> ResumeEvidenceOut:
    resume = _authorize_resume_access(db, resume_id=resume_id, user_id=user_id, roles=roles)

    latest_completed = db.scalar(
        select(ResumeExtraction)
        .where(
            ResumeExtraction.resume_id == resume.id,
            ResumeExtraction.status == "COMPLETED",
        )
        .options(
            selectinload(ResumeExtraction.blocks).selectinload(ResumeEvidenceBlock.corrections)
        )
        .order_by(ResumeExtraction.extraction_version.desc())
    )
    if latest_completed is None:
        return ResumeEvidenceOut(resume_id=resume.id, extraction=None, blocks=[])

    blocks_out: list[EvidenceBlockOut] = []
    for blk in latest_completed.blocks:
        latest_corr = blk.corrections[0] if blk.corrections else None
        blocks_out.append(
            EvidenceBlockOut(
                id=blk.id,
                extraction_id=blk.extraction_id,
                block_index=blk.block_index,
                block_type=blk.block_type,
                page_number=blk.page_number,
                extraction_method=blk.extraction_method,
                confidence=blk.confidence,
                section_hint=blk.section_hint,
                raw_text=blk.raw_text,
                char_start=blk.char_start,
                char_end=blk.char_end,
                created_at=blk.created_at,
                latest_correction=(
                    EvidenceCorrectionOut.model_validate(latest_corr) if latest_corr else None
                ),
            )
        )

    return ResumeEvidenceOut(
        resume_id=resume.id,
        extraction=ResumeExtractionOut.model_validate(latest_completed),
        blocks=blocks_out,
    )


def submit_evidence_correction(
    db: Session,
    *,
    resume_id: uuid.UUID,
    block_id: uuid.UUID,
    payload: EvidenceCorrectionIn,
    user_id: uuid.UUID,
    actor_role: str,
) -> EvidenceCorrectionOut:
    resume = _authorize_resume_access(
        db,
        resume_id=resume_id,
        user_id=user_id,
        roles={RoleName.CANDIDATE.value},
        require_owner=True,
    )
    block = db.scalar(
        select(ResumeEvidenceBlock).where(
            ResumeEvidenceBlock.id == block_id,
            ResumeEvidenceBlock.resume_id == resume.id,
        )
    )
    if block is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND, "EVIDENCE_BLOCK_NOT_FOUND", "Evidence block not found."
        )

    correction = ResumeEvidenceCorrection(
        evidence_block_id=block.id,
        candidate_id=resume.candidate_id,
        corrected_by=user_id,
        corrected_text=payload.corrected_text.strip(),
        reason=payload.reason.strip() if payload.reason else None,
    )
    db.add(correction)
    db.flush()

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="RESUME_EVIDENCE_CORRECTED",
        entity_type="resume_evidence_block",
        entity_id=block.id,
        metadata={"resume_id": str(resume.id), "correction_id": str(correction.id)},
    )
    db.commit()
    db.refresh(correction)
    return EvidenceCorrectionOut.model_validate(correction)
