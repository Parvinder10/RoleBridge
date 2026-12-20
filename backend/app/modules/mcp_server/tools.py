import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.models.assessments import CandidateAssessment
from app.models.identity import Candidate, RoleName
from app.models.jobs import JobVersion
from app.models.resumes import Resume
from app.models.workflows import McpToolInvocation, TalentWorkflow, WorkflowApproval
from app.modules.assessments.service import evaluate_candidate_for_job
from app.modules.audit.service import record_audit_event
from app.modules.credentials.service import list_candidate_credentials
from app.modules.extraction.service import get_resume_evidence
from app.modules.profiles.service import get_structured_profile
from app.modules.search.service import search_candidates as run_search_candidates
from app.modules.workflows.governance import (
    DeterministicWorkflowReasoner,
    map_credential_provenance,
    map_skill_or_entry_provenance,
    redact_sensitive_args,
    sanitize_untrusted_text,
    validate_reasoner_output,
)
from app.modules.workflows.orchestrator import get_workflow_detail
from app.schemas.assessments import AssessmentEvaluateRequest
from app.schemas.search import CandidateSearchRequest

_PRIVILEGED_ROLES = {RoleName.ADMIN.value, RoleName.RECRUITER.value, RoleName.REVIEWER.value}
MCP_RATE_LIMIT_PER_MINUTE = 120


class SearchCandidatesToolIn(BaseModel):
    query_text: str = Field(min_length=1, max_length=2000)
    mode: str = Field(default="reranked")
    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    limit: int = Field(default=10, ge=1, le=25)


class CandidateIdToolIn(BaseModel):
    candidate_id: uuid.UUID


class CandidateEvidenceToolIn(BaseModel):
    candidate_id: uuid.UUID
    resume_id: uuid.UUID | None = None


class CompareCandidatesToolIn(BaseModel):
    job_version_id: uuid.UUID
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)


class AssessCandidateToolIn(BaseModel):
    candidate_id: uuid.UUID
    job_id: uuid.UUID
    job_version_id: uuid.UUID | None = None
    force: bool = False
    idempotency_key: str | None = Field(default=None, max_length=128)


class CreateShortlistToolIn(BaseModel):
    workflow_id: uuid.UUID
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    idempotency_key: str | None = Field(default=None, max_length=128)


class CreateInterviewPlanToolIn(BaseModel):
    workflow_id: uuid.UUID
    idempotency_key: str | None = Field(default=None, max_length=128)


class WorkflowIdToolIn(BaseModel):
    workflow_id: uuid.UUID


class RequestApprovalToolIn(BaseModel):
    workflow_id: uuid.UUID
    action_type: str = Field(default="SHORTLIST_APPROVAL")
    note: str = Field(min_length=5, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)


TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "search_candidates": {
        "description": "Search candidate profiles via calibrated hybrid/reranked search.",
        "schema": SearchCandidatesToolIn,
        "is_write_tool": False,
        "requires_human_approval": False,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "get_candidate_profile": {
        "description": "Retrieve structured candidate skills, experience, and provenance.",
        "schema": CandidateIdToolIn,
        "is_write_tool": False,
        "requires_human_approval": False,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "get_candidate_evidence": {
        "description": "Retrieve sanitized resume evidence blocks and human corrections.",
        "schema": CandidateEvidenceToolIn,
        "is_write_tool": False,
        "requires_human_approval": False,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "get_credential_status": {
        "description": "Retrieve credential verification statuses, consent flags, and issuer refs.",
        "schema": CandidateIdToolIn,
        "is_write_tool": False,
        "requires_human_approval": False,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "compare_candidates": {
        "description": "Compare candidates against a published job version with evidence.",
        "schema": CompareCandidatesToolIn,
        "is_write_tool": False,
        "requires_human_approval": False,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "get_workflow_status": {
        "description": "Get persistent workflow state, step checkpoints, and approvals.",
        "schema": WorkflowIdToolIn,
        "is_write_tool": False,
        "requires_human_approval": False,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "assess_candidate": {
        "description": "Run deterministic eligibility assessment for a candidate & job.",
        "schema": AssessCandidateToolIn,
        "is_write_tool": True,
        "requires_human_approval": False,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "create_shortlist": {
        "description": "Persist a candidate shortlist and open a human approval gate.",
        "schema": CreateShortlistToolIn,
        "is_write_tool": True,
        "requires_human_approval": True,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "create_interview_plan": {
        "description": "Create interview plan after shortlist human approval is granted.",
        "schema": CreateInterviewPlanToolIn,
        "is_write_tool": True,
        "requires_human_approval": True,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
    "request_workflow_approval": {
        "description": "Create or refresh a pending human approval request on a talent workflow.",
        "schema": RequestApprovalToolIn,
        "is_write_tool": True,
        "requires_human_approval": True,
        "allowed_roles": sorted(_PRIVILEGED_ROLES),
    },
}


def list_tool_descriptors() -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "description": meta["description"],
            "is_write_tool": meta["is_write_tool"],
            "requires_human_approval": meta["requires_human_approval"],
            "allowed_roles": meta["allowed_roles"],
            "input_schema": meta["schema"].model_json_schema(),
        }
        for name, meta in TOOL_REGISTRY.items()
    ]


def execute_mcp_tool(
    db: Session,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    correlation_id: str | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    corr_id = correlation_id or str(uuid.uuid4())
    meta = TOOL_REGISTRY.get(tool_name)
    if meta is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND, "MCP_TOOL_NOT_FOUND", f"Unknown tool: {tool_name}"
        )

    is_write = bool(meta["is_write_tool"])
    redacted = redact_sensitive_args(arguments)

    if not (roles & set(meta["allowed_roles"])):
        db.add(
            McpToolInvocation(
                correlation_id=corr_id,
                actor_id=actor_id,
                actor_role=actor_role,
                tool_name=tool_name,
                is_write_tool=is_write,
                redacted_args_json=redacted,
                status="DENIED",
                error_code="FORBIDDEN",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        )
        db.commit()
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            f"Role '{actor_role}' is not permitted to invoke MCP tool '{tool_name}'.",
        )

    # Rate limit per actor per minute
    cutoff = datetime.now(UTC) - timedelta(seconds=60)
    recent_count = db.scalar(
        select(func.count(McpToolInvocation.id)).where(
            McpToolInvocation.actor_id == actor_id,
            McpToolInvocation.created_at >= cutoff,
        )
    )
    if int(recent_count or 0) >= MCP_RATE_LIMIT_PER_MINUTE:
        db.add(
            McpToolInvocation(
                correlation_id=corr_id,
                actor_id=actor_id,
                actor_role=actor_role,
                tool_name=tool_name,
                is_write_tool=is_write,
                redacted_args_json=redacted,
                status="RATE_LIMITED",
                error_code="RATE_LIMITED",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        )
        db.commit()
        raise AppError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "MCP_RATE_LIMITED",
            "MCP tool invocation rate limit exceeded.",
        )

    try:
        parsed = meta["schema"].model_validate(arguments)
    except ValidationError as exc:
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "MCP_INVALID_ARGUMENTS",
            f"Invalid arguments for {tool_name}: {exc.errors()[0]['msg']}",
        ) from exc

    idem_key = getattr(parsed, "idempotency_key", None)

    try:
        result = _dispatch_tool(
            db,
            tool_name=tool_name,
            parsed=parsed,
            actor_id=actor_id,
            actor_role=actor_role,
            roles=roles,
        )
    except AppError as exc:
        db.add(
            McpToolInvocation(
                correlation_id=corr_id,
                actor_id=actor_id,
                actor_role=actor_role,
                tool_name=tool_name,
                is_write_tool=is_write,
                idempotency_key=idem_key,
                redacted_args_json=redacted,
                status="FAILED",
                error_code=exc.code,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        )
        db.commit()
        raise

    latency_ms = int((time.perf_counter() - t0) * 1000)
    db.add(
        McpToolInvocation(
            correlation_id=corr_id,
            actor_id=actor_id,
            actor_role=actor_role,
            tool_name=tool_name,
            is_write_tool=is_write,
            idempotency_key=idem_key,
            redacted_args_json=redacted,
            status="SUCCEEDED",
            latency_ms=latency_ms,
        )
    )
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action=f"MCP_TOOL_{tool_name.upper()}",
        entity_type="mcp_tool",
        entity_id=actor_id,
        metadata={
            "correlation_id": corr_id,
            "is_write_tool": is_write,
            "args": redacted,
            "latency_ms": latency_ms,
        },
    )
    db.commit()
    return {"correlation_id": corr_id, "tool": tool_name, "result": result}


def _dispatch_tool(
    db: Session,
    *,
    tool_name: str,
    parsed: BaseModel,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> dict[str, Any]:
    if tool_name == "search_candidates":
        assert isinstance(parsed, SearchCandidatesToolIn)
        res = run_search_candidates(
            db,
            payload=CandidateSearchRequest(
                query_text=parsed.query_text,
                mode=parsed.mode,  # type: ignore[arg-type]
                required_skills=parsed.required_skills,
                preferred_skills=parsed.preferred_skills,
                limit=parsed.limit,
            ),
            actor_id=actor_id,
        )
        return {
            "search_run_id": str(res.search_run_id),
            "mode": res.mode,
            "total_count": res.total_count,
            "results": [
                {
                    "rank": r.rank,
                    "candidate_id": str(r.candidate_id),
                    "rrf_score": r.rrf_score,
                    "final_score": r.final_score,
                    "provenance_summary": r.provenance_summary,
                    "missing_required_skills": r.missing_required_skills,
                    "evidence_block_ids": [str(e.evidence_block_id) for e in r.evidence_references],
                }
                for r in res.results
            ],
        }

    if tool_name == "get_candidate_profile":
        assert isinstance(parsed, CandidateIdToolIn)
        prof = get_structured_profile(
            db, candidate_id=parsed.candidate_id, user_id=actor_id, roles=roles
        )
        return {
            "candidate_id": str(prof.candidate_id),
            "skills": [
                {
                    "id": str(s.id),
                    "name": s.normalized_name,
                    "provenance": map_skill_or_entry_provenance(
                        review_status=s.review_status, evidence_type=s.evidence_type
                    ),
                    "evidence_block_id": str(s.evidence_block_id),
                }
                for s in prof.skills
            ],
            "experience_count": len(prof.experience),
            "education_count": len(prof.education),
            "certification_count": len(prof.certifications),
        }

    if tool_name == "get_candidate_evidence":
        assert isinstance(parsed, CandidateEvidenceToolIn)
        cand = db.get(Candidate, parsed.candidate_id)
        if cand is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "CANDIDATE_NOT_FOUND", "Candidate not found.")
        rid = parsed.resume_id
        if rid is None:
            res = db.scalar(
                select(Resume)
                .where(
                    Resume.candidate_id == cand.id,
                    Resume.deleted_at.is_(None),
                    Resume.status == "VALIDATED",
                )
                .order_by(Resume.is_active.desc(), Resume.created_at.desc())
            )
            if res is None:
                return {"candidate_id": str(cand.id), "blocks": []}
            rid = res.id
        ev = get_resume_evidence(db, resume_id=rid, user_id=actor_id, roles=roles)
        blocks_safe = []
        for b in ev.blocks:
            safe_txt, flags = sanitize_untrusted_text(b.raw_text, max_len=600)
            blocks_safe.append(
                {
                    "block_id": str(b.id),
                    "page_number": b.page_number,
                    "block_type": b.block_type,
                    "section_hint": b.section_hint,
                    "sanitized_text": safe_txt,
                    "injection_flags": flags,
                }
            )
        return {"candidate_id": str(cand.id), "resume_id": str(rid), "blocks": blocks_safe}

    if tool_name == "get_credential_status":
        assert isinstance(parsed, CandidateIdToolIn)
        creds = list_candidate_credentials(
            db, candidate_id=parsed.candidate_id, user_id=actor_id, roles=roles
        )
        return {
            "candidate_id": str(parsed.candidate_id),
            "credentials": [
                {
                    "id": str(c.id),
                    "type": c.credential_type,
                    "title": c.title,
                    "issuer": c.issuer,
                    "status": c.status,
                    "provenance": map_credential_provenance(c.status),
                    "consent_recorded": c.consent_recorded,
                }
                for c in creds
            ],
        }

    if tool_name == "compare_candidates":
        assert isinstance(parsed, CompareCandidatesToolIn)
        jv = db.get(JobVersion, parsed.job_version_id)
        if jv is None:
            raise AppError(
                status.HTTP_404_NOT_FOUND, "JOB_VERSION_NOT_FOUND", "Job version not found."
            )
        payload_list: list[dict[str, Any]] = []
        allowed: dict[str, set[str]] = {}
        for cid in parsed.candidate_ids:
            prof = get_structured_profile(db, candidate_id=cid, user_id=actor_id, roles=roles)
            latest_ass = db.scalar(
                select(CandidateAssessment)
                .where(
                    CandidateAssessment.candidate_id == cid,
                    CandidateAssessment.job_version_id == jv.id,
                )
                .order_by(CandidateAssessment.assessment_version.desc())
            )
            ev_ids = [str(s.evidence_block_id) for s in prof.skills]
            allowed[str(cid)] = set(ev_ids)
            payload_list.append(
                {
                    "candidate_id": str(cid),
                    "eligibility_status": (
                        latest_ass.overall_status if latest_ass else "INSUFFICIENT_EVIDENCE"
                    ),
                    "missing_requirements": [],
                    "verified_count": sum(
                        1 for s in prof.skills if s.review_status in ("CONFIRMED", "CORRECTED")
                    ),
                    "inferred_count": sum(1 for s in prof.skills if s.evidence_type == "INFERRED"),
                    "evidence_ids": ev_ids,
                }
            )
        reasoner = DeterministicWorkflowReasoner()
        raw = reasoner.summarize_comparison(job_title=jv.title, candidates_payload=payload_list)
        validated, warnings = validate_reasoner_output(
            raw, allowed_evidence_ids_by_candidate=allowed
        )
        return {"comparison": validated.model_dump(), "warnings": warnings}

    if tool_name == "get_workflow_status":
        assert isinstance(parsed, WorkflowIdToolIn)
        detail = get_workflow_detail(db, workflow_id=parsed.workflow_id, roles=roles)
        return detail.model_dump(mode="json")

    if tool_name == "assess_candidate":
        assert isinstance(parsed, AssessCandidateToolIn)
        ass, _ = evaluate_candidate_for_job(
            db,
            payload=AssessmentEvaluateRequest(
                candidate_id=parsed.candidate_id,
                job_id=parsed.job_id,
                job_version_id=parsed.job_version_id,
                force=parsed.force,
            ),
            actor_id=actor_id,
            actor_role=actor_role,
        )
        return {
            "assessment_id": str(ass.id),
            "overall_status": ass.overall_status,
            "human_review_status": ass.human_review_status,
            "required_met": ass.required_met_count,
            "required_missing": ass.required_missing_count,
            "required_unmet": ass.required_unmet_count,
        }

    if tool_name == "create_shortlist":
        assert isinstance(parsed, CreateShortlistToolIn)
        wf = db.scalar(
            select(TalentWorkflow)
            .where(TalentWorkflow.id == parsed.workflow_id)
            .options(selectinload(TalentWorkflow.approvals))
            .with_for_update()
        )
        if wf is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")
        items = [
            {"candidate_id": str(cid), "source": "mcp_create_shortlist"}
            for cid in parsed.candidate_ids
        ]
        wf.shortlist_json = {"items": items, "updated_at": datetime.now(UTC).isoformat()}
        wf.status = "AWAITING_APPROVAL"
        wf.version += 1
        existing_pending = next(
            (
                a
                for a in wf.approvals
                if a.action_type == "SHORTLIST_APPROVAL" and a.status == "PENDING"
            ),
            None,
        )
        if existing_pending is None:
            db.add(
                WorkflowApproval(
                    id=uuid.uuid4(),
                    workflow_id=wf.id,
                    action_type="SHORTLIST_APPROVAL",
                    status="PENDING",
                    requested_by=actor_id,
                    requested_payload_json={
                        "candidate_ids": [str(c) for c in parsed.candidate_ids]
                    },
                )
            )
        db.flush()
        return {"workflow_id": str(wf.id), "status": wf.status, "shortlist_count": len(items)}

    if tool_name == "create_interview_plan":
        assert isinstance(parsed, CreateInterviewPlanToolIn)
        wf = db.scalar(
            select(TalentWorkflow)
            .where(TalentWorkflow.id == parsed.workflow_id)
            .options(selectinload(TalentWorkflow.approvals))
            .with_for_update()
        )
        if wf is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")
        approved = any(
            a.action_type == "SHORTLIST_APPROVAL" and a.status == "APPROVED" for a in wf.approvals
        )
        if not approved:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "HUMAN_APPROVAL_REQUIRED",
                "Shortlist human approval is required before creating an interview plan.",
            )
        items = (wf.shortlist_json or {}).get("items", [])
        wf.interview_plan_json = {
            "candidate_plans": [
                {
                    "candidate_id": it["candidate_id"],
                    "questions": [
                        "Walk through verified experience aligned with role requirements."
                    ],
                }
                for it in items
            ],
            "created_via": "mcp_create_interview_plan",
        }
        wf.version += 1
        db.flush()
        return {"workflow_id": str(wf.id), "interview_plan": wf.interview_plan_json}

    if tool_name == "request_workflow_approval":
        assert isinstance(parsed, RequestApprovalToolIn)
        wf = db.get(TalentWorkflow, parsed.workflow_id)
        if wf is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "WORKFLOW_NOT_FOUND", "Workflow not found.")
        if parsed.action_type not in {
            "SHORTLIST_APPROVAL",
            "INTERVIEW_PLAN_APPROVAL",
            "REQUEST_EVIDENCE",
        }:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "INVALID_ACTION_TYPE",
                "Invalid approval action_type.",
            )
        appr = WorkflowApproval(
            id=uuid.uuid4(),
            workflow_id=wf.id,
            action_type=parsed.action_type,
            status="PENDING",
            requested_by=actor_id,
            requested_payload_json={"note": parsed.note},
        )
        db.add(appr)
        wf.status = "AWAITING_APPROVAL"
        wf.version += 1
        db.flush()
        return {"approval_id": str(appr.id), "workflow_id": str(wf.id), "status": "PENDING"}

    raise AppError(status.HTTP_404_NOT_FOUND, "MCP_TOOL_NOT_FOUND", f"Unknown tool: {tool_name}")
