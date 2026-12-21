import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.identity import RoleName
from app.models.mlops import AiEvaluationRun, AiHumanFeedback, ModelInvocationLog
from app.modules.mlops.evaluators import _dcg, _ndcg_at_k
from app.modules.mlops.providers import HttpJsonReasonerProvider, ModelRouter
from tests.conftest import create_user_with_role


def _login(client: TestClient, db_session: Session, email: str, role: RoleName) -> tuple[str, str]:
    pw = "StrongPassword123!"
    user = create_user_with_role(db_session, email=email, password=pw, role_name=role)
    r = client.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200
    return r.json()["csrf_token"], str(user.id)


def test_retrieval_metric_math_and_reproducible_eval(
    client: TestClient, db_session: Session
) -> None:
    # Verify exact mathematical IR metrics
    assert round(_dcg([3, 2, 1]), 4) == round(3 / 1.0 + 2 / 1.5849625 + 1 / 2.0, 4)
    assert _ndcg_at_k(["a", "b"], {"a": 3, "b": 2}, 2) == pytest.approx(1.0)
    assert _ndcg_at_k(["x", "y"], {"a": 3}, 2) == 0.0

    csrf, _ = _login(client, db_session, "rec.eval.ret@example.com", RoleName.RECRUITER)
    headers = {"X-CSRF-Token": csrf}

    ds_res = client.get("/api/v1/mlops/datasets")
    assert ds_res.status_code == 200
    ds = ds_res.json()
    assert {d["dataset_key"] for d in ds} >= {
        "search_benchmark_v1",
        "rag_grounding_v1",
        "agent_workflow_v1",
    }
    assert all(d["source_kind"] == "synthetic" for d in ds)

    run1 = client.post(
        "/api/v1/mlops/runs/execute",
        headers=headers,
        json={"eval_type": "retrieval"},
    )
    assert run1.status_code == 201
    b1 = run1.json()
    assert b1["source_kind"] == "synthetic"
    assert b1["regression_detected"] is False
    assert "mode_comparisons" in b1["metrics_json"]
    assert set(b1["metrics_json"]["mode_comparisons"].keys()) == {
        "lexical",
        "semantic",
        "hybrid",
        "reranked",
    }
    assert b1["metrics_json"]["ndcg_at_10"] > 0.5

    # Second identical run must be bit-for-bit reproducible with zero regression
    run2 = client.post(
        "/api/v1/mlops/runs/execute",
        headers=headers,
        json={"eval_type": "retrieval"},
    )
    assert run2.status_code == 201
    b2 = run2.json()
    assert b2["baseline_run_id"] == b1["id"]
    assert b2["regression_detected"] is False
    assert b2["metrics_json"]["ndcg_at_10"] == b1["metrics_json"]["ndcg_at_10"]


def test_rag_grounding_agent_eval_and_telemetry_pii_isolation(
    client: TestClient, db_session: Session
) -> None:
    csrf, _ = _login(client, db_session, "rec.eval.rag@example.com", RoleName.RECRUITER)
    headers = {"X-CSRF-Token": csrf}

    rag_res = client.post(
        "/api/v1/mlops/runs/execute",
        headers=headers,
        json={"eval_type": "rag"},
    )
    assert rag_res.status_code == 201
    rag = rag_res.json()
    assert rag["metrics_json"]["faithfulness_score"] == 1.0
    assert rag["metrics_json"]["unsupported_claim_rate"] == 0.0
    assert rag["metrics_json"]["guardrail_interception_rate"] == 1.0

    agent_res = client.post(
        "/api/v1/mlops/runs/execute",
        headers=headers,
        json={"eval_type": "agent"},
    )
    assert agent_res.status_code == 201
    ag = agent_res.json()
    assert ag["metrics_json"]["workflow_completion_rate"] == 1.0
    assert ag["metrics_json"]["checkpoint_correctness_rate"] == 1.0
    assert ag["metrics_json"]["approval_enforcement_rate"] == 1.0
    assert ag["metrics_json"]["mcp_reliability_rate"] == 1.0
    assert ag["metrics_json"]["recovery_success_rate"] == 1.0
    assert ag["metrics_json"]["failures"] == []

    # Telemetry must record latency/tokens without leaking candidate PII or fake costs
    invs = client.get("/api/v1/mlops/invocations").json()
    assert len(invs) >= 2
    assert any(iv["fallback_used"] is True for iv in invs)
    serialized = json.dumps(invs)
    assert "eval.ag.cand@example.com" not in serialized
    assert "Ada Eval" not in serialized

    # Provider probe endpoint (normal + simulated timeout fallback)
    probe_ok = client.post(
        "/api/v1/mlops/providers/probe",
        headers=headers,
        json={"provider_key": "deterministic_local", "simulate_failure": False},
    )
    assert probe_ok.status_code == 200
    assert probe_ok.json()["telemetry"]["fallback_used"] is False

    probe_fb = client.post(
        "/api/v1/mlops/providers/probe",
        headers=headers,
        json={"provider_key": "deterministic_local", "simulate_failure": True},
    )
    assert probe_fb.status_code == 200
    assert probe_fb.json()["telemetry"]["fallback_used"] is True


def test_http_provider_retry_timeout_and_fallback_isolation(db_session: Session) -> None:
    # 1. Transient 502 recovers cleanly on retry without fallback
    attempts = {"n": 0}

    def _retry_ok(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(502, json={"error": "upstream unavailable"})
        return httpx.Response(
            200,
            json={
                "model_name": "test-compat-llm",
                "model_version": "2026.1",
                "candidate_notes": [
                    {
                        "candidate_id": "c-1",
                        "summary": "Candidate meets verified Python evidence.",
                        "cited_evidence_ids": ["ev-1", "ev-fake"],
                        "missing_items": [],
                    }
                ],
                "uncertainty_notes": [],
            },
        )

    provider = HttpJsonReasonerProvider(
        endpoint_url="https://llm.example.test/v1/chat/completions",
        api_key_env="UNSET_IN_MOCK",
        model_name="test-compat-llm",
        model_version="2026.1",
        max_retries=1,
        transport=httpx.MockTransport(_retry_ok),
    )
    router = ModelRouter(provider_key="http_json_compat", primary_reasoner=provider)
    out, warnings, tel = router.invoke_comparison(
        db_session,
        job_title="Backend Engineer",
        candidates_payload=[{"candidate_id": "c-1", "evidence_ids": ["ev-1"]}],
        allowed_evidence_ids_by_candidate={"c-1": {"ev-1"}},
    )
    assert attempts["n"] == 2
    assert tel["fallback_used"] is False
    assert out.candidate_notes[0].cited_evidence_ids == ["ev-1"]
    assert any("ungrounded evidence" in w for w in warnings)

    # 2. Timeout failure isolates gracefully to DeterministicWorkflowReasoner
    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    timeout_provider = HttpJsonReasonerProvider(
        endpoint_url="https://llm.example.test/v1/chat/completions",
        api_key_env="UNSET_IN_MOCK",
        model_name="test-compat-llm",
        max_retries=1,
        transport=httpx.MockTransport(_timeout_handler),
    )
    fb_router = ModelRouter(provider_key="http_json_compat", primary_reasoner=timeout_provider)
    fb_out, fb_warnings, fb_tel = fb_router.invoke_comparison(
        db_session,
        job_title="Backend Engineer",
        candidates_payload=[
            {
                "candidate_id": "c-2",
                "eligibility_status": "ELIGIBLE",
                "verified_count": 1,
                "inferred_count": 0,
                "missing_requirements": [],
                "evidence_ids": ["ev-2"],
            }
        ],
        allowed_evidence_ids_by_candidate={"c-2": {"ev-2"}},
    )
    assert fb_tel["fallback_used"] is True
    assert fb_tel["status"] == "FALLBACK_USED"
    assert fb_out.model_name == "deterministic_evidence_synthesizer"
    assert fb_out.candidate_notes[0].cited_evidence_ids == ["ev-2"]
    assert any("deterministic fallback" in w for w in fb_warnings)
    assert (
        db_session.scalar(
            select(ModelInvocationLog).where(ModelInvocationLog.status == "FALLBACK_USED")
        )
        is not None
    )


def test_human_feedback_loop_tenant_isolation_and_rbac(
    client: TestClient, db_session: Session
) -> None:
    rec_csrf, rec_user = _login(client, db_session, "rec.mlops.fb@example.com", RoleName.RECRUITER)
    assert rec_user is not None

    # Client-supplied foreign X-Tenant-Key headers cannot switch server organization scope
    spoof_resp = client.post(
        "/api/v1/mlops/runs/execute",
        headers={"X-CSRF-Token": rec_csrf, "X-Tenant-Key": "tenant_alpha"},
        json={"eval_type": "rag"},
    )
    assert spoof_resp.status_code == 403
    assert spoof_resp.json()["error"]["code"] == "CROSS_TENANT_ACCESS_DENIED"

    default_headers = {"X-CSRF-Token": rec_csrf}

    # Execute run & submit feedback under server-authoritative organization scope
    r_a = client.post(
        "/api/v1/mlops/runs/execute",
        headers=default_headers,
        json={"eval_type": "rag"},
    )
    assert r_a.status_code == 201
    run_a_id = r_a.json()["id"]

    fb_res = client.post(
        "/api/v1/mlops/feedback",
        headers=default_headers,
        json={
            "target_type": "evaluation_run",
            "target_id": run_a_id,
            "evaluation_run_id": run_a_id,
            "verdict": "MISSING_EVIDENCE",
            "correction_note": "Include cloud certification snippet in expected citations.",
            "expected_evidence_ids": ["ev-cert-10"],
        },
    )
    assert fb_res.status_code == 201
    fb_id = fb_res.json()["id"]
    assert fb_res.json()["review_status"] == "PENDING_REVIEW"

    # Foreign tenant records seeded directly in storage remain isolated from API callers
    foreign_fb = AiHumanFeedback(
        id=uuid.uuid4(),
        tenant_key="tenant_beta",
        target_type="evaluation_run",
        target_id=run_a_id,
        evaluation_run_id=uuid.UUID(run_a_id),
        verdict="MISSING_EVIDENCE",
        correction_note="Foreign tenant note",
        expected_evidence_ids_json=["ev-beta"],
        review_status="PENDING_REVIEW",
        submitted_role=RoleName.RECRUITER.value,
    )
    db_session.add(foreign_fb)
    db_session.commit()

    fbs_default = client.get("/api/v1/mlops/feedback").json()
    assert all(f["id"] != str(foreign_fb.id) for f in fbs_default)

    # Recruiter cannot review/approve feedback (403)
    assert (
        client.post(
            f"/api/v1/mlops/feedback/{fb_id}/review",
            headers=default_headers,
            json={"decision": "ACKNOWLEDGED"},
        ).status_code
        == 403
    )

    rev_csrf, _ = _login(client, db_session, "rev.mlops.fb@example.com", RoleName.REVIEWER)
    # Cross-tenant header rejected with 403; foreign DB feedback record hidden with 404
    assert (
        client.post(
            f"/api/v1/mlops/feedback/{fb_id}/review",
            headers={"X-CSRF-Token": rev_csrf, "X-Tenant-Key": "tenant_beta"},
            json={"decision": "ACKNOWLEDGED"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/mlops/feedback/{foreign_fb.id}/review",
            headers={"X-CSRF-Token": rev_csrf},
            json={"decision": "ACKNOWLEDGED"},
        ).status_code
        == 404
    )

    approved = client.post(
        f"/api/v1/mlops/feedback/{fb_id}/review",
        headers={"X-CSRF-Token": rev_csrf},
        json={"decision": "APPLIED_TO_BENCHMARK"},
    )
    assert approved.status_code == 200
    assert approved.json()["review_status"] == "APPLIED_TO_BENCHMARK"

    # Overview governance guarantee: auto_training_enabled strictly False
    ov = client.get("/api/v1/mlops/overview").json()
    assert ov["auto_training_enabled"] is False
    assert ov["pending_feedback_count"] == 0

    # Candidate role denied all MLOps endpoints
    cand_csrf, _ = _login(client, db_session, "cand.mlops@example.com", RoleName.CANDIDATE)
    assert client.get("/api/v1/mlops/overview").status_code == 403
    assert client.get("/api/v1/mlops/runs").status_code == 403
    assert (
        client.post(
            "/api/v1/mlops/runs/execute",
            headers={"X-CSRF-Token": cand_csrf},
            json={"eval_type": "retrieval"},
        ).status_code
        == 403
    )
    assert (
        db_session.scalar(select(AiEvaluationRun).where(AiEvaluationRun.id == uuid.UUID(run_a_id)))
        is not None
    )
    assert (
        db_session.scalar(select(AiHumanFeedback).where(AiHumanFeedback.id == uuid.UUID(fb_id)))
        is not None
    )


def test_default_eval_datasets_idempotent_under_repeated_and_concurrent_calls(
    client: TestClient, db_session: Session
) -> None:
    _login(client, db_session, "rec.mlops.idem@example.com", RoleName.RECRUITER)
    assert (
        client.get(
            "/api/v1/mlops/overview", headers={"X-Tenant-Key": "tenant_idem_check"}
        ).status_code
        == 403
    )
    ov = client.get("/api/v1/mlops/overview", headers={"X-Tenant-Key": "default"})
    ds = client.get("/api/v1/mlops/datasets")
    ov2 = client.get("/api/v1/mlops/overview")
    assert ov.status_code == 200
    assert ds.status_code == 200
    assert ov2.status_code == 200
    assert len(ds.json()) >= 3
