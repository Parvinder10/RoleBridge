import uuid

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.models.extraction import ResumeEvidenceBlock, ResumeExtraction
from app.models.identity import Candidate, RoleName
from app.models.jobs import SkillTaxonomy
from app.models.profiles import (
    CandidateProfileEntry,
    CandidateSkill,
    ProfileExtraction,
    ProfileFieldCorrection,
)
from app.models.resumes import Resume
from app.modules.audit.service import record_audit_event
from app.modules.profiles.extractor import (
    EXTRACTOR_NAME,
    EXTRACTOR_VERSION,
    TAXONOMY_ALIAS_VERSION,
    extract_structured_profile,
)
from app.modules.resumes.service import get_candidate_for_user
from app.modules.search.indexer import sync_candidate_search_document
from app.schemas.profiles import (
    CandidateProfileEntryOut,
    CandidateSkillOut,
    EntryCorrectionIn,
    ProfileExtractionOut,
    ProfileFieldCorrectionOut,
    ProfileItemEvidenceOut,
    SkillCorrectionIn,
    StructuredProfileOut,
)


def _authorize_candidate_access(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
    require_owner: bool = False,
) -> Candidate:
    candidate = db.get(Candidate, candidate_id)
    if candidate is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CANDIDATE_NOT_FOUND", "Candidate not found.")

    is_privileged = bool(
        roles & {RoleName.ADMIN.value, RoleName.RECRUITER.value, RoleName.REVIEWER.value}
    )
    if require_owner or not is_privileged:
        own = get_candidate_for_user(db, user_id)
        if own.id != candidate.id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "You do not have permission to access this candidate profile.",
            )
    return candidate


def extract_profile_from_resume(
    db: Session,
    *,
    resume_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    force: bool = False,
) -> ProfileExtractionOut:
    can_trigger_privileged = bool(roles & {RoleName.ADMIN.value, RoleName.RECRUITER.value})
    resume = db.scalar(
        select(Resume)
        .where(Resume.id == resume_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if resume is None or resume.deleted_at is not None or resume.status == "DELETED":
        raise AppError(status.HTTP_404_NOT_FOUND, "RESUME_NOT_FOUND", "Resume not found.")

    if not can_trigger_privileged:
        own = get_candidate_for_user(db, user_id)
        if resume.candidate_id != own.id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "You do not have permission to extract this profile.",
            )

    if resume.status != "VALIDATED":
        raise AppError(
            status.HTTP_409_CONFLICT,
            "RESUME_NOT_VALIDATED",
            "Only validated resumes can be used for profile extraction.",
        )

    latest_text_ext = db.scalar(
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
    if latest_text_ext is None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "TEXT_EXTRACTION_REQUIRED",
            "Resume text must be extracted before building a structured profile.",
        )

    existing_profile_ext = db.scalar(
        select(ProfileExtraction)
        .where(
            ProfileExtraction.resume_extraction_id == latest_text_ext.id,
            ProfileExtraction.status == "COMPLETED",
        )
        .order_by(ProfileExtraction.profile_version.desc())
    )
    if existing_profile_ext is not None and not force:
        return ProfileExtractionOut.model_validate(existing_profile_ext)

    max_ver = db.scalar(
        select(func.coalesce(func.max(ProfileExtraction.profile_version), 0)).where(
            ProfileExtraction.resume_extraction_id == latest_text_ext.id
        )
    )
    next_ver = int(max_ver or 0) + 1

    # Load controlled skill taxonomy from DB
    taxonomy_rows = db.scalars(select(SkillTaxonomy)).all()
    taxonomy_by_lower = {t.canonical_name.lower(): t for t in taxonomy_rows}
    taxonomy_names = [t.canonical_name for t in taxonomy_rows]
    taxonomy_aliases = {t.canonical_name: list(t.aliases or []) for t in taxonomy_rows}

    effective_blocks: list[tuple[str, str]] = []
    for blk in latest_text_ext.blocks:
        eff_text = blk.corrections[0].corrected_text if blk.corrections else blk.raw_text
        effective_blocks.append((str(blk.id), eff_text))

    extracted = extract_structured_profile(
        effective_blocks,
        taxonomy_names=taxonomy_names,
        taxonomy_aliases=taxonomy_aliases,
    )
    total_items = len(extracted.skills) + len(extracted.entries)

    profile_ext = ProfileExtraction(
        candidate_id=resume.candidate_id,
        resume_id=resume.id,
        resume_extraction_id=latest_text_ext.id,
        profile_version=next_ver,
        status="COMPLETED",
        extractor_name=EXTRACTOR_NAME,
        extractor_version=EXTRACTOR_VERSION,
        taxonomy_version=TAXONOMY_ALIAS_VERSION,
        items_extracted=total_items,
        quality_flags_json=extracted.quality_flags,
        diagnostics_json=extracted.diagnostics,
    )
    db.add(profile_ext)
    db.flush()

    for sk in extracted.skills:
        tax = taxonomy_by_lower.get(sk.normalized_name.lower())
        db.add(
            CandidateSkill(
                candidate_id=resume.candidate_id,
                profile_extraction_id=profile_ext.id,
                resume_id=resume.id,
                evidence_block_id=uuid.UUID(sk.evidence_block_id),
                skill_taxonomy_id=tax.id if tax else None,
                original_text=sk.original_text,
                normalized_name=sk.normalized_name,
                source_snippet=sk.source_snippet,
                evidence_type=sk.evidence_type,
                review_status=sk.review_status,
                confidence=sk.confidence,
                dedup_key=sk.dedup_key,
            )
        )

    for ent in extracted.entries:
        db.add(
            CandidateProfileEntry(
                candidate_id=resume.candidate_id,
                profile_extraction_id=profile_ext.id,
                resume_id=resume.id,
                evidence_block_id=uuid.UUID(ent.evidence_block_id),
                entry_type=ent.entry_type,
                title=ent.title,
                organization=ent.organization,
                start_date_text=ent.start_date_text,
                end_date_text=ent.end_date_text,
                description=ent.description,
                source_snippet=ent.source_snippet,
                evidence_type=ent.evidence_type,
                review_status=ent.review_status,
                confidence=ent.confidence,
                quality_flags_json=ent.quality_flags,
                dedup_key=ent.dedup_key,
            )
        )

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="PROFILE_EXTRACTION_COMPLETED",
        entity_type="profile_extraction",
        entity_id=profile_ext.id,
        metadata={
            "candidate_id": str(resume.candidate_id),
            "resume_id": str(resume.id),
            "profile_version": next_ver,
            "items_extracted": total_items,
        },
    )
    db.flush()
    from app.modules.credentials.service import sync_credentials_from_profile_extraction
    from app.modules.talent_graph.service import sync_candidate_profile_to_graph

    sync_credentials_from_profile_extraction(
        db,
        candidate_id=resume.candidate_id,
        resume_id=resume.id,
        profile_extraction_id=profile_ext.id,
        actor_id=user_id,
        actor_role=actor_role,
    )
    sync_candidate_search_document(db, candidate_id=resume.candidate_id)
    sync_candidate_profile_to_graph(db, candidate_id=resume.candidate_id)
    db.commit()
    db.refresh(profile_ext)
    return ProfileExtractionOut.model_validate(profile_ext)


def get_structured_profile(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
    resume_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
) -> StructuredProfileOut:
    candidate = _authorize_candidate_access(
        db, candidate_id=candidate_id, user_id=user_id, roles=roles
    )

    stmt = (
        select(ProfileExtraction)
        .join(Resume, Resume.id == ProfileExtraction.resume_id)
        .where(
            ProfileExtraction.candidate_id == candidate.id,
            ProfileExtraction.status == "COMPLETED",
            Resume.deleted_at.is_(None),
            Resume.status == "VALIDATED",
        )
        .order_by(ProfileExtraction.created_at.desc())
    )
    if resume_id is not None:
        stmt = stmt.where(ProfileExtraction.resume_id == resume_id)

    latest = db.scalar(stmt)
    if latest is None:
        return StructuredProfileOut(candidate_id=candidate.id)

    skills = db.scalars(
        select(CandidateSkill)
        .where(CandidateSkill.profile_extraction_id == latest.id)
        .order_by(CandidateSkill.normalized_name.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    entries = db.scalars(
        select(CandidateProfileEntry)
        .where(CandidateProfileEntry.profile_extraction_id == latest.id)
        .order_by(CandidateProfileEntry.created_at.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    return StructuredProfileOut(
        candidate_id=candidate.id,
        latest_extraction=ProfileExtractionOut.model_validate(latest),
        skills=[CandidateSkillOut.model_validate(s) for s in skills],
        education=[
            CandidateProfileEntryOut.model_validate(e)
            for e in entries
            if e.entry_type == "education"
        ],
        experience=[
            CandidateProfileEntryOut.model_validate(e)
            for e in entries
            if e.entry_type == "experience"
        ],
        projects=[
            CandidateProfileEntryOut.model_validate(e) for e in entries if e.entry_type == "project"
        ],
        certifications=[
            CandidateProfileEntryOut.model_validate(e)
            for e in entries
            if e.entry_type == "certification"
        ],
    )


def list_profile_extractions(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
    limit: int = 50,
    offset: int = 0,
) -> list[ProfileExtractionOut]:
    candidate = _authorize_candidate_access(
        db, candidate_id=candidate_id, user_id=user_id, roles=roles
    )
    stmt = (
        select(ProfileExtraction)
        .where(ProfileExtraction.candidate_id == candidate.id)
        .order_by(ProfileExtraction.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return [ProfileExtractionOut.model_validate(p) for p in db.scalars(stmt).all()]


def get_profile_item_evidence(
    db: Session,
    *,
    target_type: str,
    target_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
) -> ProfileItemEvidenceOut:
    if target_type == "skill":
        item = db.get(CandidateSkill, target_id)
    elif target_type == "entry":
        item = db.get(CandidateProfileEntry, target_id)
    else:
        raise AppError(status.HTTP_400_BAD_REQUEST, "INVALID_TARGET_TYPE", "Invalid target type.")

    if item is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "PROFILE_ITEM_NOT_FOUND", "Item not found.")

    _authorize_candidate_access(db, candidate_id=item.candidate_id, user_id=user_id, roles=roles)

    block = db.get(ResumeEvidenceBlock, item.evidence_block_id)
    if block is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND, "EVIDENCE_BLOCK_NOT_FOUND", "Evidence block not found."
        )

    history = db.scalars(
        select(ProfileFieldCorrection)
        .where(
            ProfileFieldCorrection.target_type == target_type,
            ProfileFieldCorrection.target_id == target_id,
        )
        .order_by(ProfileFieldCorrection.created_at.desc())
    ).all()

    return ProfileItemEvidenceOut(
        target_type=target_type,  # type: ignore[arg-type]
        target_id=target_id,
        source_snippet=item.source_snippet,
        evidence_block_id=block.id,
        resume_id=item.resume_id,
        block_type=block.block_type,
        page_number=block.page_number,
        block_raw_text=block.raw_text,
        correction_history=[ProfileFieldCorrectionOut.model_validate(h) for h in history],
    )


def correct_candidate_skill(
    db: Session,
    *,
    skill_id: uuid.UUID,
    payload: SkillCorrectionIn,
    user_id: uuid.UUID,
    actor_role: str,
) -> CandidateSkillOut:
    skill = db.get(CandidateSkill, skill_id)
    if skill is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "SKILL_NOT_FOUND", "Candidate skill not found.")

    _authorize_candidate_access(
        db,
        candidate_id=skill.candidate_id,
        user_id=user_id,
        roles={RoleName.CANDIDATE.value},
        require_owner=True,
    )

    prev = {"normalized_name": skill.normalized_name, "review_status": skill.review_status}
    if payload.action == "CORRECTED" and payload.normalized_name:
        skill.normalized_name = payload.normalized_name.strip()
        tax = db.scalar(
            select(SkillTaxonomy).where(
                func.lower(SkillTaxonomy.canonical_name) == skill.normalized_name.lower()
            )
        )
        skill.skill_taxonomy_id = tax.id if tax else None
    skill.review_status = payload.action

    new_vals = {"normalized_name": skill.normalized_name, "review_status": skill.review_status}
    db.add(
        ProfileFieldCorrection(
            candidate_id=skill.candidate_id,
            target_type="skill",
            target_id=skill.id,
            corrected_by=user_id,
            action=payload.action,
            previous_values=prev,
            corrected_values=new_vals,
            reason=payload.reason.strip() if payload.reason else None,
        )
    )
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action=f"PROFILE_SKILL_{payload.action}",
        entity_type="candidate_skill",
        entity_id=skill.id,
        metadata={"candidate_id": str(skill.candidate_id)},
    )
    db.flush()
    sync_candidate_search_document(db, candidate_id=skill.candidate_id)
    db.commit()
    db.refresh(skill)
    return CandidateSkillOut.model_validate(skill)


def correct_candidate_entry(
    db: Session,
    *,
    entry_id: uuid.UUID,
    payload: EntryCorrectionIn,
    user_id: uuid.UUID,
    actor_role: str,
) -> CandidateProfileEntryOut:
    entry = db.get(CandidateProfileEntry, entry_id)
    if entry is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "ENTRY_NOT_FOUND", "Profile entry not found.")

    _authorize_candidate_access(
        db,
        candidate_id=entry.candidate_id,
        user_id=user_id,
        roles={RoleName.CANDIDATE.value},
        require_owner=True,
    )

    prev = {
        "title": entry.title,
        "organization": entry.organization,
        "start_date_text": entry.start_date_text,
        "end_date_text": entry.end_date_text,
        "description": entry.description,
        "review_status": entry.review_status,
    }

    if payload.action == "CORRECTED":
        if payload.title is not None:
            entry.title = payload.title.strip() or None
        if payload.organization is not None:
            entry.organization = payload.organization.strip() or None
        if payload.start_date_text is not None:
            entry.start_date_text = payload.start_date_text.strip() or None
        if payload.end_date_text is not None:
            entry.end_date_text = payload.end_date_text.strip() or None
        if payload.description is not None:
            entry.description = payload.description.strip() or None

    entry.review_status = payload.action
    new_vals = {
        "title": entry.title,
        "organization": entry.organization,
        "start_date_text": entry.start_date_text,
        "end_date_text": entry.end_date_text,
        "description": entry.description,
        "review_status": entry.review_status,
    }

    db.add(
        ProfileFieldCorrection(
            candidate_id=entry.candidate_id,
            target_type="entry",
            target_id=entry.id,
            corrected_by=user_id,
            action=payload.action,
            previous_values=prev,
            corrected_values=new_vals,
            reason=payload.reason.strip() if payload.reason else None,
        )
    )
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action=f"PROFILE_ENTRY_{payload.action}",
        entity_type="candidate_profile_entry",
        entity_id=entry.id,
        metadata={"candidate_id": str(entry.candidate_id), "entry_type": entry.entry_type},
    )
    db.flush()
    sync_candidate_search_document(db, candidate_id=entry.candidate_id)
    db.commit()
    db.refresh(entry)
    return CandidateProfileEntryOut.model_validate(entry)
