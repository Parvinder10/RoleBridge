import time
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.identity import RoleName
from app.models.mlops import (
    AiEvaluationDataset,
    AiEvaluationRun,
    AiHumanFeedback,
    ModelInvocationLog,
)
from app.modules.audit.service import record_audit_event
from app.modules.mlops.datasets import ensure_default_eval_datasets
from app.modules.mlops.evaluators import (
    evaluate_agent_dataset,
    evaluate_rag_dataset,
    evaluate_retrieval_dataset,
)
from app.modules.mlops.providers import ModelRouter, list_provider_specs
from app.modules.workflows.governance import sanitize_untrusted_text
from app.schemas.mlops import (
    AiEvaluationRunOut,
    AiHumanFeedbackCreateIn,
    AiHumanFeedbackOut,
    ExecuteEvalRunIn,
    MLOpsOverviewOut,
    ModelInvocationLogOut,
    ProviderHealthOut,
    ProviderProbeIn,
)

_REGRESSION_HIGHER_BETTER = (
    "ndcg_at_10",
    "mrr",
    "recall_at_5",
    "faithfulness_score",
    "citation_correctness_rate",
    "workflow_completion_rate",
    "approval_enforcement_rate",
    "mcp_reliability_rate",
    "recovery_success_rate",
)
_REGRESSION_LOWER_BETTER = ("unsupported_claim_rate",)


def _compute_regression(
    current: dict[str, Any], baseline: dict[str, Any] | None
) -> tuple[bool, dict[str, Any]]:
    if not baseline:
        return False, {}
    deltas: dict[str, Any] = {}
    regressed = False
    for key in _REGRESSION_HIGHER_BETTER:
        if key in current and key in baseline:
            diff = round(float(current[key]) - float(baseline[key]), 4)
            deltas[key] = diff
            if diff < -0.02:
                regressed = True
    for key in _REGRESSION_LOWER_BETTER:
        if key in current and key in baseline:
            diff = round(float(current[key]) - float(baseline[key]), 4)
            deltas[key] = diff
            if diff > 0.02:
                regressed = True
    return regressed, deltas


def execute_evaluation_run(
    db: Session,
    *,
    payload: ExecuteEvalRunIn,
    actor_id: uuid.UUID,
    actor_role: str,
    tenant_key: str = "default",
) -> AiEvaluationRunOut:
    ensure_default_eval_datasets(db, tenant_key=tenant_key)

    stmt = select(AiEvaluationDataset).where(
        AiEvaluationDataset.tenant_key == tenant_key,
        AiEvaluationDataset.eval_type == payload.eval_type,
        AiEvaluationDataset.is_active.is_(True),
    )
    if payload.dataset_key:
        stmt = stmt.where(AiEvaluationDataset.dataset_key == payload.dataset_key)
    if payload.dataset_version:
        stmt = stmt.where(AiEvaluationDataset.version == payload.dataset_version)
    stmt = stmt.order_by(AiEvaluationDataset.created_at.desc())

    dataset = db.scalar(stmt)
    if dataset is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "EVAL_DATASET_NOT_FOUND",
            f"No active {payload.eval_type} dataset found.",
        )

    baseline_run: AiEvaluationRun | None = None
    if payload.baseline_run_id is not None:
        baseline_run = db.scalar(
            select(AiEvaluationRun).where(
                AiEvaluationRun.id == payload.baseline_run_id,
                AiEvaluationRun.tenant_key == tenant_key,
            )
        )
    else:
        baseline_run = db.scalar(
            select(AiEvaluationRun)
            .where(
                AiEvaluationRun.tenant_key == tenant_key,
                AiEvaluationRun.eval_type == payload.eval_type,
                AiEvaluationRun.dataset_key == dataset.dataset_key,
                AiEvaluationRun.status == "COMPLETED",
            )
            .order_by(AiEvaluationRun.created_at.desc())
        )

    router = (
        ModelRouter(provider_key=payload.provider_key)
        if payload.provider_key
        else ModelRouter.from_settings()
    )

    t0 = time.perf_counter()
    if payload.eval_type == "retrieval":
        metrics, case_results = evaluate_retrieval_dataset(dataset)
        p_key, m_name, m_ver = "hashing_384", "rolebridge-hash-384", "1.0.0"
    elif payload.eval_type == "rag":
        metrics, case_results = evaluate_rag_dataset(
            db, dataset=dataset, router=router, tenant_key=tenant_key
        )
        p_key = router.provider_key
        m_name = router.primary_reasoner.model_name
        m_ver = router.primary_reasoner.model_version
    else:
        metrics, case_results = evaluate_agent_dataset(
            db, dataset=dataset, router=router, tenant_key=tenant_key
        )
        p_key = router.provider_key
        m_name = router.primary_reasoner.model_name
        m_ver = router.primary_reasoner.model_version

    duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
    regressed, deltas = _compute_regression(
        metrics, baseline_run.metrics_json if baseline_run else None
    )

    run = AiEvaluationRun(
        id=uuid.uuid4(),
        tenant_key=tenant_key,
        dataset_id=dataset.id,
        eval_type=payload.eval_type,
        dataset_key=dataset.dataset_key,
        dataset_version=dataset.version,
        source_kind=dataset.source_kind,
        model_provider=p_key,
        model_name=m_name,
        model_version=m_ver,
        status="COMPLETED",
        regression_detected=regressed,
        baseline_run_id=baseline_run.id if baseline_run else None,
        metrics_json=metrics,
        regression_deltas_json=deltas,
        case_results_json=case_results,
        duration_ms=duration_ms,
        executed_by=actor_id,
    )
    db.add(run)
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="AI_EVALUATION_RUN_COMPLETED",
        entity_type="ai_evaluation_run",
        entity_id=run.id,
        metadata={
            "eval_type": run.eval_type,
            "dataset_key": run.dataset_key,
            "dataset_version": run.dataset_version,
            "source_kind": run.source_kind,
            "regression_detected": regressed,
        },
    )
    db.commit()
    db.refresh(run)
    return AiEvaluationRunOut.model_validate(run)


def list_evaluation_runs(
    db: Session,
    *,
    tenant_key: str = "default",
    eval_type: str | None = None,
    limit: int = 30,
) -> list[AiEvaluationRunOut]:
    stmt = select(AiEvaluationRun).where(AiEvaluationRun.tenant_key == tenant_key)
    if eval_type:
        stmt = stmt.where(AiEvaluationRun.eval_type == eval_type)
    rows = db.scalars(stmt.order_by(AiEvaluationRun.created_at.desc()).limit(limit)).all()
    return [AiEvaluationRunOut.model_validate(r) for r in rows]


def list_invocation_logs(
    db: Session, *, tenant_key: str = "default", limit: int = 50
) -> list[ModelInvocationLogOut]:
    rows = db.scalars(
        select(ModelInvocationLog)
        .where(ModelInvocationLog.tenant_key == tenant_key)
        .order_by(ModelInvocationLog.created_at.desc())
        .limit(limit)
    ).all()
    return [ModelInvocationLogOut.model_validate(r) for r in rows]


def probe_model_provider(
    db: Session,
    *,
    payload: ProviderProbeIn,
    actor_id: uuid.UUID,
    actor_role: str,
    tenant_key: str = "default",
) -> dict[str, Any]:
    class _FailProbeReasoner:
        model_name = "simulated_failing_provider"
        model_version = "0.0.1"

        def summarize_comparison(self, *, job_title: str, candidates_payload: list[dict[str, Any]]):
            raise TimeoutError("Simulated provider timeout probe.")

    if payload.simulate_failure:
        router = ModelRouter(
            provider_key=payload.provider_key,
            primary_reasoner=_FailProbeReasoner(),
        )
    else:
        try:
            router = ModelRouter(provider_key=payload.provider_key)
        except ValueError as exc:
            raise AppError(status.HTTP_400_BAD_REQUEST, "UNKNOWN_PROVIDER", str(exc)) from exc

    out, warnings, tel = router.invoke_comparison(
        db,
        tenant_key=tenant_key,
        operation_type="provider_health_probe",
        job_title="Provider Probe Benchmark",
        candidates_payload=[
            {
                "candidate_id": "probe-cand-1",
                "eligibility_status": "ELIGIBLE",
                "verified_count": 1,
                "inferred_count": 0,
                "missing_requirements": [],
                "evidence_ids": ["probe-ev-1"],
            }
        ],
        allowed_evidence_ids_by_candidate={"probe-cand-1": {"probe-ev-1"}},
    )
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="MLOPS_PROVIDER_PROBED",
        entity_type="model_provider",
        entity_id=payload.provider_key,
        metadata={
            "provider_key": payload.provider_key,
            "simulate_failure": payload.simulate_failure,
            "fallback_used": tel["fallback_used"],
        },
    )
    db.commit()
    return {
        "model_name": out.model_name,
        "model_version": out.model_version,
        "warnings": warnings,
        "telemetry": tel,
    }


def submit_human_feedback(
    db: Session,
    *,
    payload: AiHumanFeedbackCreateIn,
    actor_id: uuid.UUID,
    actor_role: str,
    tenant_key: str = "default",
) -> AiHumanFeedbackOut:
    clean_note, _ = sanitize_untrusted_text(payload.correction_note, max_len=1000)
    if len(clean_note) < 3:
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_FEEDBACK_NOTE",
            "Feedback note must remain meaningful after sanitization.",
        )

    if payload.evaluation_run_id is not None:
        run = db.scalar(
            select(AiEvaluationRun).where(
                AiEvaluationRun.id == payload.evaluation_run_id,
                AiEvaluationRun.tenant_key == tenant_key,
            )
        )
        if run is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "EVAL_RUN_NOT_FOUND", "Run not found.")

    row = AiHumanFeedback(
        id=uuid.uuid4(),
        tenant_key=tenant_key,
        target_type=payload.target_type,
        target_id=payload.target_id.strip(),
        evaluation_run_id=payload.evaluation_run_id,
        verdict=payload.verdict,
        correction_note=clean_note,
        expected_evidence_ids_json=list(payload.expected_evidence_ids),
        review_status="PENDING_REVIEW",
        submitted_by=actor_id,
        submitted_role=actor_role,
    )
    db.add(row)
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="AI_HUMAN_FEEDBACK_SUBMITTED",
        entity_type="ai_human_feedback",
        entity_id=row.id,
        metadata={"target_type": row.target_type, "verdict": row.verdict},
    )
    db.commit()
    db.refresh(row)
    return AiHumanFeedbackOut.model_validate(row)


def review_human_feedback(
    db: Session,
    *,
    feedback_id: uuid.UUID,
    decision: str,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    tenant_key: str = "default",
) -> AiHumanFeedbackOut:
    if not (roles & {RoleName.REVIEWER.value, RoleName.ADMIN.value}):
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only REVIEWER or ADMIN may review AI feedback records.",
        )

    row = db.scalar(
        select(AiHumanFeedback).where(
            AiHumanFeedback.id == feedback_id,
            AiHumanFeedback.tenant_key == tenant_key,
        )
    )
    if row is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "FEEDBACK_NOT_FOUND", "Feedback not found.")

    row.review_status = decision
    row.reviewed_by = actor_id
    row.reviewed_at = datetime.now(UTC)
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="AI_HUMAN_FEEDBACK_REVIEWED",
        entity_type="ai_human_feedback",
        entity_id=row.id,
        metadata={"decision": decision, "auto_training_triggered": False},
    )
    db.commit()
    db.refresh(row)
    return AiHumanFeedbackOut.model_validate(row)


def get_mlops_overview(db: Session, *, tenant_key: str = "default") -> MLOpsOverviewOut:
    ensure_default_eval_datasets(db, tenant_key=tenant_key)

    latest_runs: dict[str, AiEvaluationRunOut] = {}
    for etype in ("retrieval", "rag", "agent"):
        r = db.scalar(
            select(AiEvaluationRun)
            .where(
                AiEvaluationRun.tenant_key == tenant_key,
                AiEvaluationRun.eval_type == etype,
            )
            .order_by(AiEvaluationRun.created_at.desc())
        )
        if r is not None:
            latest_runs[etype] = AiEvaluationRunOut.model_validate(r)

    inv_rows = db.scalars(
        select(ModelInvocationLog)
        .where(ModelInvocationLog.tenant_key == tenant_key)
        .order_by(ModelInvocationLog.created_at.desc())
        .limit(200)
    ).all()

    providers_out: list[ProviderHealthOut] = []
    for spec in list_provider_specs():
        p_invs = [iv for iv in inv_rows if iv.provider_key == spec.provider_key]
        cnt = len(p_invs)
        fb_cnt = sum(1 for iv in p_invs if iv.fallback_used)
        avg_lat = round(sum(iv.latency_ms for iv in p_invs) / cnt, 2) if cnt else 0.0
        providers_out.append(
            ProviderHealthOut(
                provider_key=spec.provider_key,
                model_name=spec.model_name,
                model_version=spec.model_version,
                configured=spec.configured,
                pricing_configured=(
                    spec.input_cost_per_1k_usd is not None
                    and spec.output_cost_per_1k_usd is not None
                ),
                timeout_seconds=spec.timeout_seconds,
                max_retries=spec.max_retries,
                fallback_provider="deterministic_local",
                recent_invocations=cnt,
                recent_fallback_rate=round(fb_cnt / cnt, 4) if cnt else 0.0,
                recent_avg_latency_ms=avg_lat,
            )
        )

    total_inv = len(inv_rows)
    total_prompt = sum(iv.prompt_tokens for iv in inv_rows)
    total_comp = sum(iv.completion_tokens for iv in inv_rows)
    costs = [iv.estimated_cost_usd for iv in inv_rows if iv.estimated_cost_usd is not None]
    valid_cnt = sum(1 for iv in inv_rows if iv.structured_output_valid)
    fb_total = sum(1 for iv in inv_rows if iv.fallback_used)

    pending_fb = db.scalar(
        select(func.count(AiHumanFeedback.id)).where(
            AiHumanFeedback.tenant_key == tenant_key,
            AiHumanFeedback.review_status == "PENDING_REVIEW",
        )
    )

    return MLOpsOverviewOut(
        tenant_key=tenant_key,
        latest_runs=latest_runs,
        providers=providers_out,
        telemetry_summary={
            "total_invocations": total_inv,
            "avg_latency_ms": (
                round(sum(iv.latency_ms for iv in inv_rows) / total_inv, 2) if total_inv else 0.0
            ),
            "fallback_rate": round(fb_total / total_inv, 4) if total_inv else 0.0,
            "structured_output_valid_rate": round(valid_cnt / total_inv, 4) if total_inv else 1.0,
            "total_prompt_tokens": total_prompt,
            "total_completion_tokens": total_comp,
            "total_estimated_cost_usd": round(sum(costs), 6) if costs else None,
        },
        pending_feedback_count=int(pending_fb or 0),
        auto_training_enabled=False,
        governance_note=(
            "Human feedback is audit-logged and requires explicit reviewer curation; "
            "unreviewed feedback never auto-trains or mutates production models."
        ),
    )
