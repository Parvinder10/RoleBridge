import time
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.models.credentials import CandidateCredential
from app.models.identity import RoleName
from app.models.jobs import Job, JobVersion
from app.models.profiles import CandidateProfileEntry, CandidateSkill
from app.models.workflows import (
    McpToolInvocation,
    TalentWorkflow,
    WorkflowApproval,
    WorkflowStep,
)
from app.modules.assessments.service import evaluate_candidate_for_job
from app.modules.audit.service import record_audit_event
from app.modules.background_jobs.service import enqueue_job
from app.modules.search.service import search_candidates
from app.modules.workflows.governance import (
    DeterministicWorkflowReasoner,
    StructuredReasoner,
    map_credential_provenance,
    map_skill_or_entry_provenance,
    sanitize_untrusted_text,
    validate_reasoner_output,
)
from app.schemas.assessments import AssessmentEvaluateRequest
from app.schemas.search import CandidateSearchRequest
from app.schemas.workflows import (
    McpToolInvocationOut,
    TalentWorkflowDetailOut,
    TalentWorkflowOut,
    WorkflowApprovalDecisionIn,
    WorkflowApprovalOut,
    WorkflowCreateIn,
    WorkflowStepOut,
)

WORKFLOW_STEPS = [
    "job_intake",
    "candidate_discovery",
    "evidence_retrieval",
    "candidate_assessment",
    "candidate_comparison",
    "shortlist_recommendation",
    "interview_planning",
    "final_review",
]

_PRIVILEGED_ROLES = {RoleName.ADMIN.value, RoleName.RECRUITER.value, RoleName.REVIEWER.value}


def _require_privileged(roles: set[str]) -> None:
    if not (roles & _PRIVILEGED_ROLES):
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only authorized recruiters, reviewers, or admins may access recruitment workflows.",
        )


def _get_step(wf: TalentWorkflow, name: str) -> WorkflowStep:
    for st in wf.steps:
        if st.step_name == name:
            return st
    raise AppError(status.HTTP_500_INTERNAL_SERVER_ERROR, "STEP_MISSING", f"Step {name} missing.")


def create_workflow(
    db: Session,
    *,
    payload: WorkflowCreateIn,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    correlation_id: str | None = None,
) -> TalentWorkflowOut:
    _require_privileged(roles)

    if payload.idempotency_key:
        existing = db.scalar(
            select(TalentWorkflow).where(TalentWorkflow.idempotency_key == payload.idempotency_key)
        )
        if existing is not None:
            return TalentWorkflowOut.model_validate(existing)

    job = db.scalar(select(Job).where(Job.id == payload.job_id).options(selectinload(Job.versions)))
    if job is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_NOT_FOUND", "Job not found.")

    if payload.job_version_id is not None:
        jv = db.get(JobVersion, payload.job_version_id)
        if jv is None or jv.job_id != job.id or not jv.is_published:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "PUBLISHED_JOB_VERSION_REQUIRED",
                "Workflows require a published job version.",
            )
    else:
        published = [v for v in job.versions if v.is_published]
        if not published:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "PUBLISHED_JOB_VERSION_REQUIRED",
                "Job must have a published version before starting a recruitment workflow.",
            )
        jv = max(published, key=lambda v: v.version_number)

    wf = TalentWorkflow(
        id=uuid.uuid4(),
        workflow_type="recruitment_pipeline",
        definition_version="1.0.0",
        job_id=job.id,
        job_version_id=jv.id,
        created_by=actor_id,
        title=(payload.title or f"Workflow: {jv.title} (v{jv.version_number})").strip()[:255],
        status="PENDING",
        current_step=WORKFLOW_STEPS[0],
        step_order_json=list(WORKFLOW_STEPS),
        config_json={
            "search_mode": payload.search_mode,
            "top_k": payload.top_k,
            "require_human_approval": payload.require_human_approval,
        },
        idempotency_key=payload.idempotency_key,
        correlation_id=correlation_id or str(uuid.uuid4()),
    )
    db.add(wf)
    db.flush()

    for idx, sname in enumerate(WORKFLOW_STEPS):
        db.add(
            WorkflowStep(
                id=uuid.uuid4(),
                workflow_id=wf.id,
                step_name=sname,
                step_index=idx,
                status="PENDING",
            )
        )

    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="WORKFLOW_CREATED",
        entity_type="talent_workflow",
        entity_id=wf.id,
        metadata={
            "job_id": str(job.id),
            "job_version_id": str(jv.id),
            "correlation_id": wf.correlation_id,
        },
    )
    db.commit()
    db.refresh(wf)

    if payload.auto_enqueue:
        enqueue_workflow_run(
            db,
            workflow_id=wf.id,
            actor_id=actor_id,
            actor_role=actor_role,
            roles=roles,
        )
    elif payload.auto_run:
        return advance_workflow(
            db,
            workflow_id=wf.id,
            actor_id=actor_id,
            actor_role=actor_role,
            roles=roles,
        )

    return TalentWorkflowOut.model_validate(wf)


def list_workflows(
    db: Session,
    *,
    roles: set[str],
    limit: int = 50,
    offset: int = 0,
) -> list[TalentWorkflowOut]:
    _require_privileged(roles)
    rows = db.scalars(
        select(TalentWorkflow)
        .order_by(TalentWorkflow.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return [TalentWorkflowOut.model_validate(r) for r in rows]


def get_workflow_detail(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    roles: set[str],
) -> TalentWorkflowDetailOut:
    _require_privileged(roles)
    wf = db.scalar(
        select(TalentWorkflow)
        .where(TalentWorkflow.id == workflow_id)
        .options(selectinload(TalentWorkflow.steps), selectinload(TalentWorkflow.approvals))
    )
    if wf is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")

    invocations = db.scalars(
        select(McpToolInvocation)
        .where(McpToolInvocation.correlation_id == (wf.correlation_id or ""))
        .order_by(McpToolInvocation.created_at.desc())
        .limit(25)
    ).all()

    return TalentWorkflowDetailOut(
        workflow=TalentWorkflowOut.model_validate(wf),
        steps=[WorkflowStepOut.model_validate(s) for s in wf.steps],
        approvals=[WorkflowApprovalOut.model_validate(a) for a in wf.approvals],
        recent_tool_invocations=[McpToolInvocationOut.model_validate(i) for i in invocations],
    )


def _run_step(
    db: Session,
    *,
    wf: TalentWorkflow,
    step: WorkflowStep,
    actor_id: uuid.UUID,
    actor_role: str,
    reasoner: StructuredReasoner,
) -> str:
    """Execute a single workflow step deterministically; returns next workflow status."""
    t0 = time.perf_counter()
    step.status = "RUNNING"
    step.attempt += 1
    step.started_at = datetime.now(UTC)
    step.error_message = None
    db.flush()

    jv = db.scalar(
        select(JobVersion)
        .where(JobVersion.id == wf.job_version_id)
        .options(selectinload(JobVersion.requirements))
    )
    if jv is None:
        raise RuntimeError("Published JobVersion no longer exists.")

    cfg = wf.config_json or {}
    search_mode = str(cfg.get("search_mode") or "reranked")
    top_k = int(cfg.get("top_k") or 5)
    require_approval = bool(cfg.get("require_human_approval", True))

    if step.step_name == "job_intake":
        req_skills = [
            r.label
            for r in jv.requirements
            if r.requirement_type == "skill" and r.priority == "required"
        ]
        pref_skills = [
            r.label
            for r in jv.requirements
            if r.requirement_type == "skill" and r.priority == "preferred"
        ]
        other_reqs = [
            {
                "type": r.requirement_type,
                "priority": r.priority,
                "label": r.label,
                "min_years": r.min_years,
            }
            for r in jv.requirements
            if r.requirement_type != "skill"
        ]
        interp = {
            "job_title": jv.title,
            "version_number": jv.version_number,
            "required_skills": req_skills,
            "preferred_skills": pref_skills,
            "other_requirements": other_reqs,
            "ambiguity_notes": (
                ["No explicit requirements defined on job version; using job description text."]
                if not jv.requirements
                else []
            ),
        }
        wf.requirement_interpretation_json = interp
        step.output_json = interp

    elif step.step_name == "candidate_discovery":
        interp = wf.requirement_interpretation_json or {}
        req_skills = list(interp.get("required_skills") or [])
        pref_skills = list(interp.get("preferred_skills") or [])
        query_text = f"{jv.title}. {jv.description_text or ''}".strip()[:1800]
        res = search_candidates(
            db,
            payload=CandidateSearchRequest(
                query_text=query_text,
                mode=search_mode,  # type: ignore[arg-type]
                required_skills=req_skills,
                preferred_skills=pref_skills,
                limit=top_k,
                offset=0,
            ),
            actor_id=actor_id,
        )
        discovered = [
            {
                "candidate_id": str(r.candidate_id),
                "rank": r.rank,
                "rrf_score": r.rrf_score,
                "final_score": r.final_score,
                "provenance_summary": r.provenance_summary,
                "missing_required_skills": r.missing_required_skills,
                "evidence_block_ids": [str(ev.evidence_block_id) for ev in r.evidence_references],
            }
            for r in res.results
        ]
        step.output_json = {
            "search_run_id": str(res.search_run_id),
            "mode": res.mode,
            "total_found": res.total_count,
            "candidates": discovered,
        }
        step.evidence_refs_json = [
            {
                "candidate_id": d["candidate_id"],
                "evidence_block_ids": d["evidence_block_ids"],
            }
            for d in discovered
        ]

    elif step.step_name == "evidence_retrieval":
        disc_out = _get_step(wf, "candidate_discovery").output_json or {}
        cids = [uuid.UUID(c["candidate_id"]) for c in disc_out.get("candidates", [])]
        profiles: list[dict[str, Any]] = []
        ev_refs: list[dict[str, Any]] = []
        for cid in cids:
            skills = db.scalars(
                select(CandidateSkill).where(CandidateSkill.candidate_id == cid)
            ).all()
            entries = db.scalars(
                select(CandidateProfileEntry).where(CandidateProfileEntry.candidate_id == cid)
            ).all()
            creds = db.scalars(
                select(CandidateCredential).where(CandidateCredential.candidate_id == cid)
            ).all()

            injection_warnings: list[str] = []
            skill_items = []
            evidence_ids: list[str] = []
            for sk in skills:
                snip, flags = sanitize_untrusted_text(sk.source_snippet)
                injection_warnings.extend(flags)
                prov = map_skill_or_entry_provenance(
                    review_status=sk.review_status, evidence_type=sk.evidence_type
                )
                evidence_ids.append(str(sk.evidence_block_id))
                skill_items.append(
                    {
                        "id": str(sk.id),
                        "name": sk.normalized_name,
                        "provenance": prov,
                        "evidence_block_id": str(sk.evidence_block_id),
                        "snippet": snip,
                    }
                )
            cred_items = []
            for cr in creds:
                cred_items.append(
                    {
                        "id": str(cr.id),
                        "type": cr.credential_type,
                        "title": cr.title,
                        "status": cr.status,
                        "provenance": map_credential_provenance(cr.status),
                    }
                )
            profiles.append(
                {
                    "candidate_id": str(cid),
                    "skills": skill_items,
                    "entry_count": len(entries),
                    "credentials": cred_items,
                    "evidence_ids": list(dict.fromkeys(evidence_ids)),
                    "injection_warnings": list(dict.fromkeys(injection_warnings)),
                }
            )
            ev_refs.append({"candidate_id": str(cid), "evidence_ids": evidence_ids[:10]})

        step.output_json = {"candidate_profiles": profiles}
        step.evidence_refs_json = ev_refs

    elif step.step_name == "candidate_assessment":
        disc_out = _get_step(wf, "candidate_discovery").output_json or {}
        cids = [uuid.UUID(c["candidate_id"]) for c in disc_out.get("candidates", [])]
        assessments: list[dict[str, Any]] = []
        for cid in cids:
            try:
                res, _ = evaluate_candidate_for_job(
                    db,
                    payload=AssessmentEvaluateRequest(
                        candidate_id=cid,
                        job_id=wf.job_id,
                        job_version_id=wf.job_version_id,
                        force=False,
                    ),
                    actor_id=actor_id,
                    actor_role=actor_role,
                )
                assessments.append(
                    {
                        "candidate_id": str(cid),
                        "assessment_id": str(res.id),
                        "overall_status": res.overall_status,
                        "required_met": res.required_met_count,
                        "required_missing": res.required_missing_count,
                        "required_unmet": res.required_unmet_count,
                        "preferred_met": res.preferred_met_count,
                        "missing_items": [
                            m for c in res.criterion_results for m in c.missing_information
                        ],
                    }
                )
            except AppError as exc:
                assessments.append(
                    {
                        "candidate_id": str(cid),
                        "assessment_id": None,
                        "overall_status": "INSUFFICIENT_EVIDENCE",
                        "error_code": exc.code,
                        "missing_items": [exc.message],
                    }
                )
        step.output_json = {"assessments": assessments}

    elif step.step_name == "candidate_comparison":
        ev_out = _get_step(wf, "evidence_retrieval").output_json or {}
        ass_out = _get_step(wf, "candidate_assessment").output_json or {}
        ass_by_cid = {a["candidate_id"]: a for a in ass_out.get("assessments", [])}

        payload_for_reasoner: list[dict[str, Any]] = []
        allowed_ev: dict[str, set[str]] = {}
        for prof in ev_out.get("candidate_profiles", []):
            cid_s = prof["candidate_id"]
            a = ass_by_cid.get(cid_s, {})
            ev_ids = list(prof.get("evidence_ids", []))
            allowed_ev[cid_s] = set(ev_ids)
            verified_cnt = sum(1 for s in prof.get("skills", []) if s["provenance"] == "VERIFIED")
            inferred_cnt = sum(1 for s in prof.get("skills", []) if s["provenance"] == "INFERRED")
            payload_for_reasoner.append(
                {
                    "candidate_id": cid_s,
                    "eligibility_status": a.get("overall_status", "INSUFFICIENT_EVIDENCE"),
                    "missing_requirements": a.get("missing_items", []),
                    "verified_count": verified_cnt,
                    "inferred_count": inferred_cnt,
                    "evidence_ids": ev_ids,
                }
            )

        warnings: list[str] = []
        try:
            raw_reasoner = reasoner.summarize_comparison(
                job_title=jv.title, candidates_payload=payload_for_reasoner
            )
            validated, w_list = validate_reasoner_output(
                raw_reasoner, allowed_evidence_ids_by_candidate=allowed_ev
            )
            warnings.extend(w_list)
        except Exception as exc:
            fallback = DeterministicWorkflowReasoner()
            raw_reasoner = fallback.summarize_comparison(
                job_title=jv.title, candidates_payload=payload_for_reasoner
            )
            validated, w_list = validate_reasoner_output(
                raw_reasoner, allowed_evidence_ids_by_candidate=allowed_ev
            )
            warnings.append(
                f"Primary reasoner failed ({type(exc).__name__}); used deterministic fallback."
            )
            warnings.extend(w_list)

        step.output_json = {
            "comparison": validated.model_dump(),
            "governance_warnings": warnings,
        }

    elif step.step_name == "shortlist_recommendation":
        disc_out = _get_step(wf, "candidate_discovery").output_json or {}
        ass_out = _get_step(wf, "candidate_assessment").output_json or {}
        comp_out = _get_step(wf, "candidate_comparison").output_json or {}
        ass_by_cid = {a["candidate_id"]: a for a in ass_out.get("assessments", [])}
        notes_by_cid = {
            n["candidate_id"]: n
            for n in (comp_out.get("comparison", {}) or {}).get("candidate_notes", [])
        }

        shortlist_items = []
        for cand in disc_out.get("candidates", []):
            cid_s = cand["candidate_id"]
            a = ass_by_cid.get(cid_s, {})
            note = notes_by_cid.get(cid_s, {})
            shortlist_items.append(
                {
                    "candidate_id": cid_s,
                    "search_rank": cand["rank"],
                    "eligibility_status": a.get("overall_status", "INSUFFICIENT_EVIDENCE"),
                    "assessment_id": a.get("assessment_id"),
                    "missing_requirements": a.get(
                        "missing_items", cand.get("missing_required_skills", [])
                    ),
                    "cited_evidence_ids": note.get(
                        "cited_evidence_ids", cand.get("evidence_block_ids", [])
                    ),
                    "summary": note.get("summary", ""),
                }
            )

        wf.shortlist_json = {
            "items": shortlist_items,
            "generated_at": datetime.now(UTC).isoformat(),
        }
        step.output_json = wf.shortlist_json

        if require_approval:
            existing_pending = db.scalar(
                select(WorkflowApproval).where(
                    WorkflowApproval.workflow_id == wf.id,
                    WorkflowApproval.action_type == "SHORTLIST_APPROVAL",
                    WorkflowApproval.status == "PENDING",
                )
            )
            if existing_pending is None:
                db.add(
                    WorkflowApproval(
                        id=uuid.uuid4(),
                        workflow_id=wf.id,
                        action_type="SHORTLIST_APPROVAL",
                        status="PENDING",
                        requested_by=actor_id,
                        requested_payload_json={"shortlist_count": len(shortlist_items)},
                    )
                )
            step.status = "AWAITING_APPROVAL"
            step.latency_ms = int((time.perf_counter() - t0) * 1000)
            step.completed_at = datetime.now(UTC)
            return "AWAITING_APPROVAL"

    elif step.step_name == "interview_planning":
        # Guard: if require_approval, confirm approval exists
        if require_approval:
            approved = db.scalar(
                select(WorkflowApproval).where(
                    WorkflowApproval.workflow_id == wf.id,
                    WorkflowApproval.action_type == "SHORTLIST_APPROVAL",
                    WorkflowApproval.status == "APPROVED",
                )
            )
            if approved is None:
                step.status = "AWAITING_APPROVAL"
                return "AWAITING_APPROVAL"

        shortlist_items = (wf.shortlist_json or {}).get("items", [])
        interp = wf.requirement_interpretation_json or {}
        req_skills = list(interp.get("required_skills") or [])
        plan = {
            "job_title": jv.title,
            "rubric_principle": (
                "Job-related competency & evidence-gap verification only; "
                "no personality, emotion, or protected-attribute inference."
            ),
            "candidate_plans": [
                {
                    "candidate_id": item["candidate_id"],
                    "focus_skills": req_skills[:5],
                    "evidence_gap_questions": [
                        f"Verify practical experience with missing/unconfirmed criterion: {m}"
                        for m in (item.get("missing_requirements") or [])[:3]
                    ]
                    or [
                        "Walk through a production architecture decision tied to core requirements."
                    ],
                }
                for item in shortlist_items
            ],
        }
        wf.interview_plan_json = plan
        step.output_json = plan

    elif step.step_name == "final_review":
        step.output_json = {
            "status": "COMPLETED",
            "shortlist_count": len((wf.shortlist_json or {}).get("items", [])),
            "interview_plan_count": len((wf.interview_plan_json or {}).get("candidate_plans", [])),
        }
        step.status = "COMPLETED"
        step.latency_ms = int((time.perf_counter() - t0) * 1000)
        step.completed_at = datetime.now(UTC)
        return "COMPLETED"

    step.status = "COMPLETED"
    step.latency_ms = int((time.perf_counter() - t0) * 1000)
    step.completed_at = datetime.now(UTC)
    return "RUNNING"


def advance_workflow(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    reasoner: StructuredReasoner | None = None,
) -> TalentWorkflowOut:
    _require_privileged(roles)
    wf = db.scalar(
        select(TalentWorkflow)
        .where(TalentWorkflow.id == workflow_id)
        .options(selectinload(TalentWorkflow.steps), selectinload(TalentWorkflow.approvals))
        .with_for_update()
    )
    if wf is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")

    if wf.status in ("CANCELLED", "COMPLETED", "REJECTED"):
        return TalentWorkflowOut.model_validate(wf)
    if wf.status == "PAUSED":
        raise AppError(
            status.HTTP_409_CONFLICT,
            "WORKFLOW_PAUSED",
            "Workflow is paused; resume it before advancing.",
        )
    if wf.status == "AWAITING_APPROVAL":
        return TalentWorkflowOut.model_validate(wf)

    active_reasoner = reasoner or DeterministicWorkflowReasoner()
    if wf.started_at is None:
        wf.started_at = datetime.now(UTC)
    wf.status = "RUNNING"
    wf.last_error = None

    ordered = sorted(wf.steps, key=lambda s: s.step_index)
    for st in ordered:
        if st.status in ("COMPLETED", "SKIPPED"):
            continue
        wf.current_step = st.step_name
        try:
            next_status = _run_step(
                db,
                wf=wf,
                step=st,
                actor_id=actor_id,
                actor_role=actor_role,
                reasoner=active_reasoner,
            )
        except Exception as exc:
            st.status = "FAILED"
            st.error_message = f"{type(exc).__name__}: {exc}"
            wf.status = "FAILED"
            wf.last_error = st.error_message
            wf.retry_count += 1
            wf.version += 1
            db.commit()
            db.refresh(wf)
            return TalentWorkflowOut.model_validate(wf)

        if next_status == "AWAITING_APPROVAL":
            wf.status = "AWAITING_APPROVAL"
            wf.version += 1
            db.commit()
            db.refresh(wf)
            return TalentWorkflowOut.model_validate(wf)
        if next_status == "COMPLETED":
            wf.status = "COMPLETED"
            wf.completed_at = datetime.now(UTC)
            wf.version += 1
            record_audit_event(
                db,
                actor_id=actor_id,
                actor_role=actor_role,
                action="WORKFLOW_COMPLETED",
                entity_type="talent_workflow",
                entity_id=wf.id,
                metadata={"correlation_id": wf.correlation_id},
            )
            db.commit()
            db.refresh(wf)
            return TalentWorkflowOut.model_validate(wf)

    wf.version += 1
    db.commit()
    db.refresh(wf)
    return TalentWorkflowOut.model_validate(wf)


def pause_workflow(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> TalentWorkflowOut:
    _require_privileged(roles)
    wf = db.scalar(select(TalentWorkflow).where(TalentWorkflow.id == workflow_id).with_for_update())
    if wf is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")
    if wf.status in ("COMPLETED", "CANCELLED"):
        raise AppError(
            status.HTTP_409_CONFLICT, "INVALID_TRANSITION", "Cannot pause terminal workflow."
        )
    wf.status = "PAUSED"
    wf.paused_at = datetime.now(UTC)
    wf.version += 1
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="WORKFLOW_PAUSED",
        entity_type="talent_workflow",
        entity_id=wf.id,
    )
    db.commit()
    db.refresh(wf)
    return TalentWorkflowOut.model_validate(wf)


def resume_workflow(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> TalentWorkflowOut:
    _require_privileged(roles)
    wf = db.scalar(select(TalentWorkflow).where(TalentWorkflow.id == workflow_id).with_for_update())
    if wf is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")
    if wf.status != "PAUSED":
        raise AppError(status.HTTP_409_CONFLICT, "INVALID_TRANSITION", "Workflow is not paused.")
    wf.status = "RUNNING"
    wf.paused_at = None
    wf.version += 1
    db.commit()
    return advance_workflow(
        db, workflow_id=wf.id, actor_id=actor_id, actor_role=actor_role, roles=roles
    )


def cancel_workflow(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> TalentWorkflowOut:
    _require_privileged(roles)
    wf = db.scalar(select(TalentWorkflow).where(TalentWorkflow.id == workflow_id).with_for_update())
    if wf is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")
    if wf.status == "COMPLETED":
        raise AppError(
            status.HTTP_409_CONFLICT, "INVALID_TRANSITION", "Cannot cancel completed workflow."
        )
    wf.status = "CANCELLED"
    wf.version += 1
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="WORKFLOW_CANCELLED",
        entity_type="talent_workflow",
        entity_id=wf.id,
    )
    db.commit()
    db.refresh(wf)
    return TalentWorkflowOut.model_validate(wf)


def retry_workflow(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> TalentWorkflowOut:
    _require_privileged(roles)
    wf = db.scalar(
        select(TalentWorkflow)
        .where(TalentWorkflow.id == workflow_id)
        .options(selectinload(TalentWorkflow.steps))
        .with_for_update()
    )
    if wf is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")
    if wf.retry_count >= wf.max_retries:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "RETRY_LIMIT_EXCEEDED",
            "Maximum workflow retry limit reached.",
        )
    for st in wf.steps:
        if st.status == "FAILED":
            st.status = "PENDING"
            st.error_message = None
    wf.status = "RUNNING"
    wf.last_error = None
    wf.version += 1
    db.commit()
    return advance_workflow(
        db, workflow_id=wf.id, actor_id=actor_id, actor_role=actor_role, roles=roles
    )


def decide_approval(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    approval_id: uuid.UUID,
    payload: WorkflowApprovalDecisionIn,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> TalentWorkflowOut:
    _require_privileged(roles)
    wf = db.scalar(
        select(TalentWorkflow)
        .where(TalentWorkflow.id == workflow_id)
        .options(selectinload(TalentWorkflow.steps), selectinload(TalentWorkflow.approvals))
        .with_for_update()
    )
    if wf is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")
    if wf.version != payload.expected_version:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "STALE_WORKFLOW_VERSION",
            "Workflow modified concurrently; refresh and retry.",
        )

    approval = next((a for a in wf.approvals if a.id == approval_id), None)
    if approval is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND, "APPROVAL_NOT_FOUND", "Approval record not found."
        )
    if approval.status != "PENDING":
        raise AppError(
            status.HTTP_409_CONFLICT,
            "APPROVAL_ALREADY_DECIDED",
            "Approval has already been decided.",
        )

    now = datetime.now(UTC)
    approval.status = payload.decision
    approval.reviewer_id = actor_id
    approval.reviewer_role = actor_role
    approval.rationale = payload.rationale.strip()
    approval.decided_at = now

    shortlist_step = _get_step(wf, "shortlist_recommendation")
    if payload.decision == "APPROVED":
        shortlist_step.status = "COMPLETED"
        wf.status = "APPROVED"
        wf.version += 1
        record_audit_event(
            db,
            actor_id=actor_id,
            actor_role=actor_role,
            action="WORKFLOW_APPROVAL_APPROVED",
            entity_type="talent_workflow",
            entity_id=wf.id,
            metadata={"approval_id": str(approval.id)},
        )
        db.commit()
        return advance_workflow(
            db, workflow_id=wf.id, actor_id=actor_id, actor_role=actor_role, roles=roles
        )

    if payload.decision == "EVIDENCE_REQUESTED":
        shortlist_step.status = "PENDING"
        wf.status = "PAUSED"
        wf.paused_at = now
    else:
        wf.status = "REJECTED"
    wf.version += 1
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action=f"WORKFLOW_APPROVAL_{payload.decision}",
        entity_type="talent_workflow",
        entity_id=wf.id,
        metadata={"approval_id": str(approval.id)},
    )
    db.commit()
    db.refresh(wf)
    return TalentWorkflowOut.model_validate(wf)


def enqueue_workflow_run(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> uuid.UUID:
    _require_privileged(roles)
    job = enqueue_job(
        db,
        job_type="workflow.advance",
        payload={
            "workflow_id": str(workflow_id),
            "actor_id": str(actor_id),
            "actor_role": actor_role,
            "roles": sorted(roles),
        },
        idempotency_key=f"workflow_advance:{workflow_id}",
    )
    db.commit()
    return job.id
