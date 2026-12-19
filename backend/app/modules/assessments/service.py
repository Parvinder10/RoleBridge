import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.models.assessments import (
    AssessmentCriterionResult,
    AssessmentReview,
    CandidateAssessment,
)
from app.models.extraction import ResumeEvidenceBlock, ResumeExtraction
from app.models.identity import Candidate, RoleName
from app.models.jobs import JobVersion, SkillTaxonomy
from app.models.profiles import CandidateProfileEntry, CandidateSkill, ProfileExtraction
from app.models.resumes import Resume
from app.modules.assessments.rule_engine import (
    RULE_ENGINE_VERSION,
    CriterionEvalOutput,
    evaluate_requirements,
)
from app.modules.audit.service import record_audit_event
from app.schemas.assessments import (
    AssessmentEvaluateRequest,
    AssessmentReviewRequest,
    CandidateAssessmentOut,
    CandidateAssessmentPublicOut,
)

REDACTED_SNIPPET_MARKER = "[REDACTED_ON_RESUME_DELETION]"

_VALID_REVIEW_TRANSITIONS: dict[str, set[str]] = {
    "PENDING_REVIEW": {"APPROVED", "HOLD", "OVERRIDDEN"},
    "HOLD": {"APPROVED", "OVERRIDDEN", "HOLD"},
    "APPROVED": {"OVERRIDDEN", "HOLD"},
    "OVERRIDDEN": {"APPROVED", "HOLD", "OVERRIDDEN"},
}


def _select_authoritative_resume(db: Session, candidate_id: uuid.UUID) -> Resume:
    active = db.scalar(
        select(Resume)
        .where(
            Resume.candidate_id == candidate_id,
            Resume.is_active.is_(True),
            Resume.status == "VALIDATED",
            Resume.deleted_at.is_(None),
        )
        .order_by(Resume.created_at.desc())
    )
    if active is not None:
        return active

    latest = db.scalar(
        select(Resume)
        .where(
            Resume.candidate_id == candidate_id,
            Resume.status == "VALIDATED",
            Resume.deleted_at.is_(None),
        )
        .order_by(Resume.created_at.desc())
    )
    if latest is None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "RESUME_REQUIRED",
            "Candidate has no validated, non-deleted resume to assess.",
        )
    return latest


def evaluate_candidate_for_job(
    db: Session,
    *,
    payload: AssessmentEvaluateRequest,
    actor_id: uuid.UUID,
    actor_role: str,
    eval_now: datetime | None = None,
) -> tuple[CandidateAssessmentOut, bool]:
    """Deterministically evaluate a candidate against a published job version."""
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"

    candidate = db.scalar(
        select(Candidate).where(Candidate.id == payload.candidate_id).with_for_update()
        if is_pg
        else select(Candidate).where(Candidate.id == payload.candidate_id)
    )
    if candidate is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CANDIDATE_NOT_FOUND", "Candidate not found.")

    job_version = db.scalar(
        select(JobVersion)
        .options(selectinload(JobVersion.requirements))
        .where(JobVersion.id == payload.job_version_id)
    )
    if job_version is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_VERSION_NOT_FOUND", "Job version not found.")
    if not job_version.is_published:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "JOB_VERSION_NOT_PUBLISHED",
            "Only published job versions can be used for candidate assessment.",
        )

    selected_resume = _select_authoritative_resume(db, candidate.id)
    latest_text_ext = db.scalar(
        select(ResumeExtraction)
        .where(ResumeExtraction.resume_id == selected_resume.id)
        .order_by(ResumeExtraction.extraction_version.desc())
    )

    profile_ext: ProfileExtraction | None = None
    unextractable_resume = False
    if latest_text_ext is None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "PROFILE_EXTRACTION_REQUIRED",
            "Active resume has no text extraction; extract text and structured profile first.",
        )
    if latest_text_ext.status in ("OCR_REQUIRED", "NO_EXTRACTABLE_TEXT"):
        unextractable_resume = True
    elif latest_text_ext.status != "COMPLETED":
        raise AppError(
            status.HTTP_409_CONFLICT,
            "PROFILE_EXTRACTION_REQUIRED",
            "Active resume text extraction is not completed.",
        )
    else:
        profile_ext = db.scalar(
            select(ProfileExtraction)
            .where(
                ProfileExtraction.resume_id == selected_resume.id,
                ProfileExtraction.resume_extraction_id == latest_text_ext.id,
                ProfileExtraction.status == "COMPLETED",
            )
            .order_by(ProfileExtraction.profile_version.desc())
        )
        if profile_ext is None:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "PROFILE_EXTRACTION_REQUIRED",
                "Active resume has no completed structured profile extraction.",
            )

    profile_ext_id = profile_ext.id if profile_ext is not None else None

    if not payload.force:
        reuse_stmt = (
            select(CandidateAssessment)
            .options(
                selectinload(CandidateAssessment.criterion_results),
                selectinload(CandidateAssessment.reviews),
            )
            .where(
                CandidateAssessment.candidate_id == candidate.id,
                CandidateAssessment.job_version_id == job_version.id,
                CandidateAssessment.rule_engine_version == RULE_ENGINE_VERSION,
                CandidateAssessment.resume_id == selected_resume.id,
            )
            .order_by(CandidateAssessment.assessment_version.desc())
        )
        if profile_ext_id is None:
            reuse_stmt = reuse_stmt.where(CandidateAssessment.profile_extraction_id.is_(None))
        else:
            reuse_stmt = reuse_stmt.where(
                CandidateAssessment.profile_extraction_id == profile_ext_id
            )
        existing = db.scalar(reuse_stmt)
        if existing is not None:
            out = CandidateAssessmentOut.model_validate(existing)
            out.idempotent_reused = True
            return out, True

    skills: list[CandidateSkill] = []
    entries: list[CandidateProfileEntry] = []
    block_pages: dict[str, int | None] = {}

    if profile_ext is not None:
        skills = list(
            db.scalars(
                select(CandidateSkill).where(CandidateSkill.profile_extraction_id == profile_ext.id)
            ).all()
        )
        entries = list(
            db.scalars(
                select(CandidateProfileEntry).where(
                    CandidateProfileEntry.profile_extraction_id == profile_ext.id
                )
            ).all()
        )
        block_ids = {sk.evidence_block_id for sk in skills} | {
            ent.evidence_block_id for ent in entries
        }
        if block_ids:
            blocks = db.scalars(
                select(ResumeEvidenceBlock).where(ResumeEvidenceBlock.id.in_(block_ids))
            ).all()
            for blk in blocks:
                if blk.candidate_id != candidate.id or blk.resume_id != selected_resume.id:
                    raise AppError(
                        status.HTTP_409_CONFLICT,
                        "EVIDENCE_OWNERSHIP_MISMATCH",
                        "Profile evidence does not match the selected candidate resume.",
                    )
                block_pages[str(blk.id)] = blk.page_number

    tax_ids = {r.skill_id for r in job_version.requirements if r.skill_id is not None}
    taxonomy_by_id = {}
    if tax_ids:
        for tx in db.scalars(select(SkillTaxonomy).where(SkillTaxonomy.id.in_(tax_ids))).all():
            taxonomy_by_id[str(tx.id)] = tx

    eval_out = evaluate_requirements(
        requirements=list(job_version.requirements),
        skills=skills,
        entries=entries,
        taxonomy_by_id=taxonomy_by_id,
        block_pages=block_pages,
        eval_now=eval_now,
    )

    if unextractable_resume:
        for crit in eval_out.criteria:
            crit.missing_information = list(
                dict.fromkeys([*crit.missing_information, "resume_text_unextractable"])
            )
            crit.candidate_explanation = (
                "Resume text could not be extracted automatically (scanned or empty document); "
                + crit.candidate_explanation
            )
            crit.internal_explanation = (
                f"Source resume text extraction status is {latest_text_ext.status}; "
                + crit.internal_explanation
            )

    # Validate every evidence reference belongs to this candidate & selected resume
    for crit in eval_out.criteria:
        for ref in crit.evidence_refs:
            if ref["resume_id"] != str(selected_resume.id) or ref["evidence_block_id"] not in (
                block_pages
            ):
                raise AppError(
                    status.HTTP_409_CONFLICT,
                    "EVIDENCE_OWNERSHIP_MISMATCH",
                    "Assessment evidence reference validation failed.",
                )

    max_ver = (
        db.scalar(
            select(func.max(CandidateAssessment.assessment_version)).where(
                CandidateAssessment.candidate_id == candidate.id,
                CandidateAssessment.job_version_id == job_version.id,
            )
        )
        or 0
    )

    assessment = CandidateAssessment(
        candidate_id=candidate.id,
        job_id=job_version.job_id,
        job_version_id=job_version.id,
        profile_extraction_id=profile_ext_id,
        resume_id=selected_resume.id,
        assessment_version=max_ver + 1,
        rule_engine_version=RULE_ENGINE_VERSION,
        overall_status=eval_out.overall_status,
        required_met_count=eval_out.required_met_count,
        required_missing_count=eval_out.required_missing_count,
        required_unmet_count=eval_out.required_unmet_count,
        preferred_met_count=eval_out.preferred_met_count,
        human_review_status="PENDING_REVIEW",
        reviewed_decision=None,
        review_version=1,
        evaluated_by=actor_id,
        created_at=datetime.now(UTC),
    )
    db.add(assessment)
    db.flush()

    for crit in eval_out.criteria:
        _persist_criterion(db, assessment.id, crit)

    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="CANDIDATE_ASSESSMENT_EVALUATED",
        entity_type="candidate_assessment",
        entity_id=assessment.id,
        metadata={
            "candidate_id": str(candidate.id),
            "job_version_id": str(job_version.id),
            "assessment_version": assessment.assessment_version,
            "overall_status": assessment.overall_status,
            "rule_engine_version": RULE_ENGINE_VERSION,
        },
    )
    db.commit()

    loaded = _load_assessment(db, assessment.id)
    out = CandidateAssessmentOut.model_validate(loaded)
    out.idempotent_reused = False
    return out, False


def _persist_criterion(db: Session, assessment_id: uuid.UUID, crit: CriterionEvalOutput) -> None:
    db.add(
        AssessmentCriterionResult(
            assessment_id=assessment_id,
            job_requirement_id=uuid.UUID(crit.job_requirement_id),
            requirement_snapshot=crit.requirement_snapshot,
            status=crit.status,
            evidence_refs=crit.evidence_refs,
            missing_information=crit.missing_information,
            candidate_explanation=crit.candidate_explanation,
            internal_explanation=crit.internal_explanation,
        )
    )


def _load_assessment(db: Session, assessment_id: uuid.UUID) -> CandidateAssessment:
    row = db.scalar(
        select(CandidateAssessment)
        .options(
            selectinload(CandidateAssessment.criterion_results),
            selectinload(CandidateAssessment.reviews),
        )
        .where(CandidateAssessment.id == assessment_id)
    )
    if row is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "ASSESSMENT_NOT_FOUND", "Assessment not found.")
    return row


def list_assessments(
    db: Session,
    *,
    job_version_id: uuid.UUID | None = None,
    candidate_id: uuid.UUID | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[CandidateAssessmentOut]:
    stmt = (
        select(CandidateAssessment)
        .options(
            selectinload(CandidateAssessment.criterion_results),
            selectinload(CandidateAssessment.reviews),
        )
        .order_by(
            CandidateAssessment.created_at.desc(), CandidateAssessment.assessment_version.desc()
        )
        .limit(limit)
        .offset(offset)
    )
    if job_version_id is not None:
        stmt = stmt.where(CandidateAssessment.job_version_id == job_version_id)
    if candidate_id is not None:
        stmt = stmt.where(CandidateAssessment.candidate_id == candidate_id)
    rows = db.scalars(stmt).all()
    return [CandidateAssessmentOut.model_validate(r) for r in rows]


def list_my_assessments(
    db: Session,
    *,
    user_id: uuid.UUID,
    limit: int = 20,
    offset: int = 0,
) -> list[CandidateAssessmentPublicOut]:
    candidate = db.scalar(select(Candidate).where(Candidate.user_id == user_id))
    if candidate is None:
        return []
    stmt = (
        select(CandidateAssessment)
        .options(selectinload(CandidateAssessment.criterion_results))
        .where(CandidateAssessment.candidate_id == candidate.id)
        .order_by(
            CandidateAssessment.created_at.desc(), CandidateAssessment.assessment_version.desc()
        )
        .limit(limit)
        .offset(offset)
    )
    rows = db.scalars(stmt).all()
    return [CandidateAssessmentPublicOut.model_validate(r) for r in rows]


def get_assessment_for_actor(
    db: Session,
    *,
    assessment_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
) -> CandidateAssessmentOut | CandidateAssessmentPublicOut:
    assessment = _load_assessment(db, assessment_id)
    if roles & {RoleName.RECRUITER.value, RoleName.REVIEWER.value, RoleName.ADMIN.value}:
        return CandidateAssessmentOut.model_validate(assessment)

    candidate = db.scalar(select(Candidate).where(Candidate.user_id == user_id))
    if candidate is None or assessment.candidate_id != candidate.id:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "You do not have permission to view this assessment.",
        )
    return CandidateAssessmentPublicOut.model_validate(assessment)


def submit_assessment_review(
    db: Session,
    *,
    assessment_id: uuid.UUID,
    payload: AssessmentReviewRequest,
    reviewer_id: uuid.UUID,
    reviewer_role: str,
) -> CandidateAssessmentOut:
    assessment = _load_assessment(db, assessment_id)

    allowed_next = _VALID_REVIEW_TRANSITIONS.get(assessment.human_review_status, set())
    if payload.action not in allowed_next:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "INVALID_REVIEW_TRANSITION",
            f"Cannot transition from {assessment.human_review_status} to {payload.action}.",
        )

    reason_code = payload.reason_code.strip()
    rationale = payload.rationale.strip()
    if len(reason_code) < 2 or len(rationale) < 10:
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            "Review requires a reason_code and rationale of at least 10 characters.",
        )

    prev_status = assessment.human_review_status
    prev_decision = assessment.reviewed_decision

    if payload.action == "APPROVED":
        new_decision = (
            assessment.reviewed_decision
            if assessment.reviewed_decision is not None
            else assessment.overall_status
        )
    elif payload.action == "OVERRIDDEN":
        if payload.new_decision is None:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "OVERRIDE_DECISION_REQUIRED",
                "OVERRIDDEN requires an explicit new_decision.",
            )
        if payload.new_decision == assessment.overall_status:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "OVERRIDE_MUST_DIFFER",
                "Override new_decision must differ from the engine overall_status.",
            )
        new_decision = payload.new_decision
    else:
        # HOLD does not manufacture a new decision
        new_decision = assessment.reviewed_decision

    upd = db.execute(
        update(CandidateAssessment)
        .where(
            CandidateAssessment.id == assessment.id,
            CandidateAssessment.review_version == payload.expected_review_version,
        )
        .values(
            human_review_status=payload.action,
            reviewed_decision=new_decision,
            review_version=payload.expected_review_version + 1,
        )
    )
    if upd.rowcount == 0:
        db.rollback()
        raise AppError(
            status.HTTP_409_CONFLICT,
            "REVIEW_CONFLICT",
            "Assessment was modified concurrently by another reviewer; refresh and retry.",
        )

    review = AssessmentReview(
        assessment_id=assessment.id,
        reviewer_id=reviewer_id,
        reviewer_role=reviewer_role,
        action=payload.action,
        previous_review_status=prev_status,
        new_review_status=payload.action,
        previous_decision=prev_decision,
        new_decision=new_decision,
        reason_code=reason_code,
        rationale=rationale,
        created_at=datetime.now(UTC),
    )
    db.add(review)

    record_audit_event(
        db,
        actor_id=reviewer_id,
        actor_role=reviewer_role,
        action=f"CANDIDATE_ASSESSMENT_{payload.action}",
        entity_type="candidate_assessment",
        entity_id=assessment.id,
        metadata={
            "candidate_id": str(assessment.candidate_id),
            "previous_review_status": prev_status,
            "new_review_status": payload.action,
            "new_decision": new_decision,
            "reason_code": reason_code,
        },
    )
    db.commit()
    db.expire_all()

    return CandidateAssessmentOut.model_validate(_load_assessment(db, assessment.id))


def redact_assessment_evidence_for_resume(db: Session, *, resume_id: uuid.UUID) -> int:
    """Redact resume-derived source snippets inside historical assessment snapshots."""
    db.execute(
        update(CandidateAssessment)
        .where(CandidateAssessment.resume_id == resume_id)
        .values(profile_extraction_id=None)
    )
    target_resume_str = str(resume_id)
    rows = db.scalars(
        select(AssessmentCriterionResult)
        .join(
            CandidateAssessment,
            CandidateAssessment.id == AssessmentCriterionResult.assessment_id,
        )
        .where(CandidateAssessment.resume_id == resume_id)
    ).all()

    updated_count = 0
    for row in rows:
        refs = list(row.evidence_refs or [])
        changed = False
        new_refs: list[dict] = []
        for ref in refs:
            item = dict(ref)
            if item.get("resume_id") == target_resume_str and not item.get("evidence_purged"):
                item["source_snippet"] = REDACTED_SNIPPET_MARKER
                item["evidence_purged"] = True
                changed = True
            new_refs.append(item)
        if changed:
            row.evidence_refs = new_refs
            updated_count += 1
    return updated_count
