import io
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import docx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.assessments import AssessmentCriterionResult, CandidateAssessment
from app.models.identity import RoleName
from app.modules.assessments.rule_engine import (
    evaluate_requirements,
    merge_month_intervals,
    parse_year_month,
)
from app.modules.assessments.service import REDACTED_SNIPPET_MARKER
from tests.conftest import create_user_with_role

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _make_docx(lines: list[str]) -> bytes:
    doc = docx.Document()
    for ln in lines:
        doc.add_paragraph(ln)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _login_user(client: TestClient, db_session: Session, email: str, role: RoleName) -> str:
    password = "StrongPassword123!"
    create_user_with_role(db_session, email=email, password=password, role_name=role)
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


def _register_and_build_profile(
    client: TestClient,
    email: str,
    full_name: str,
    lines: list[str],
) -> tuple[str, str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": full_name},
    )
    assert reg.status_code == 201
    data = reg.json()
    csrf = data["csrf_token"]
    candidate_id = data["user"]["candidate_id"]

    up = client.post(
        "/api/v1/resumes",
        files={
            "file": (f"{full_name.lower().replace(' ', '_')}.docx", _make_docx(lines), DOCX_MIME)
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert up.status_code == 201
    resume_id = up.json()["id"]

    assert (
        client.post(
            f"/api/v1/resumes/{resume_id}/extract", headers={"X-CSRF-Token": csrf}
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/resumes/{resume_id}/profile/extract", headers={"X-CSRF-Token": csrf}
        ).status_code
        == 200
    )
    return csrf, candidate_id, resume_id


def test_rule_engine_dates_intervals_related_skills_and_contradictions() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    assert parse_year_month("Jan 2021", eval_now=now) == 2021 * 12
    assert parse_year_month("06/2022", eval_now=now) == 2022 * 12 + 5
    assert parse_year_month("2020", eval_now=now) == 2020 * 12
    assert parse_year_month("Present", eval_now=now) == 2026 * 12 + 11

    # Overlapping intervals [2020-01, 2022-01] and [2021-01, 2023-01] merge to 36 months
    merged = merge_month_intervals([(2020 * 12, 2022 * 12), (2021 * 12, 2023 * 12)])
    assert merged == [(2020 * 12, 2023 * 12)]

    py_id = uuid.uuid4()
    pg_id = uuid.uuid4()
    mysql_id = uuid.uuid4()
    tax_by_id = {
        str(pg_id): SimpleNamespace(
            id=pg_id, canonical_name="PostgreSQL", related_skill_ids=[str(mysql_id)]
        ),
        str(py_id): SimpleNamespace(id=py_id, canonical_name="Python", related_skill_ids=[]),
    }

    blk_id = uuid.uuid4()
    res_id = uuid.uuid4()
    skills = [
        SimpleNamespace(
            id=uuid.uuid4(),
            skill_taxonomy_id=mysql_id,
            normalized_name="MySQL",
            evidence_block_id=blk_id,
            resume_id=res_id,
            source_snippet="Skills: MySQL",
            review_status="EXTRACTED",
            evidence_type="DIRECT",
        )
    ]
    # Contradictory dates for same role/org
    entries = [
        SimpleNamespace(
            id=uuid.uuid4(),
            entry_type="experience",
            title="Backend Engineer",
            organization="Acme Corp",
            start_date_text="2020",
            end_date_text="2023",
            description="Built APIs",
            evidence_block_id=blk_id,
            resume_id=res_id,
            source_snippet="Backend Engineer | Acme Corp | 2020 - 2023",
            review_status="EXTRACTED",
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            entry_type="experience",
            title="Backend Engineer",
            organization="Acme Corp",
            start_date_text="2021",
            end_date_text="2022",
            description="Built APIs",
            evidence_block_id=blk_id,
            resume_id=res_id,
            source_snippet="Backend Engineer | Acme Corp | 2021 - 2022",
            review_status="EXTRACTED",
        ),
    ]
    reqs = [
        SimpleNamespace(
            id=uuid.uuid4(),
            requirement_type="skill",
            priority="required",
            label="PostgreSQL",
            skill_id=pg_id,
            min_years=None,
            specification={},
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            requirement_type="experience",
            priority="required",
            label="Backend Engineer",
            skill_id=None,
            min_years=2.0,
            specification={},
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            requirement_type="work_auth",
            priority="required",
            label="US Work Authorization",
            skill_id=None,
            min_years=None,
            specification={},
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            requirement_type="skill",
            priority="preferred",
            label="Python",
            skill_id=py_id,
            min_years=None,
            specification={},
        ),
    ]

    out = evaluate_requirements(
        requirements=reqs,
        skills=skills,
        entries=entries,
        taxonomy_by_id=tax_by_id,
        block_pages={str(blk_id): 1},
        eval_now=now,
    )
    assert out.overall_status == "INSUFFICIENT_EVIDENCE"
    assert out.criteria[0].status == "INSUFFICIENT_EVIDENCE"  # MySQL != PostgreSQL
    assert any("related_skill_only" in m for m in out.criteria[0].missing_information)
    assert out.criteria[1].status == "INSUFFICIENT_EVIDENCE"  # contradictory dates
    assert out.criteria[2].status == "INSUFFICIENT_EVIDENCE"  # work_auth not collected
    assert out.criteria[3].status == "INSUFFICIENT_EVIDENCE"  # preferred missing


def test_assessment_lifecycle_idempotency_review_privacy_and_deletion_redaction(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "assess_store"))
    get_settings.cache_clear()

    tag = uuid.uuid4().hex[:6]
    cand_csrf, cid, rid = _register_and_build_profile(
        client,
        f"cand.assess.{tag}@example.com",
        "Assess Candidate",
        [
            "Skills",
            "Python, postgres, FastAPI",
            "Work Experience",
            "Backend Engineer | Cloud Corp | Jan 2021 - Jan 2024",
            "Education",
            "B.S. Computer Science | Metro University | 2016 - 2020",
        ],
    )

    # Create a draft job with requirements, test published guard, then publish
    rec_csrf = _login_user(client, db_session, f"rec.assess.{tag}@example.com", RoleName.RECRUITER)

    job_res = client.post(
        "/api/v1/jobs",
        json={
            "title": f"Backend Engineer {tag}",
            "location": "Remote",
            "description_text": "Python backend engineering role with FastAPI and PostgreSQL.",
            "requirements": [
                {
                    "requirement_type": "skill",
                    "priority": "required",
                    "label": "Python",
                },
                {
                    "requirement_type": "experience",
                    "priority": "required",
                    "label": "Backend Engineer",
                    "min_years": 2.0,
                },
                {
                    "requirement_type": "skill",
                    "priority": "preferred",
                    "label": "Kubernetes",
                },
            ],
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert job_res.status_code == 201
    job_id = job_res.json()["id"]
    ver_id = job_res.json()["latest_version"]["id"]

    # Draft job version cannot be evaluated
    draft_eval = client.post(
        "/api/v1/assessments/evaluate",
        json={"job_version_id": ver_id, "candidate_id": cid},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert draft_eval.status_code == 409
    assert draft_eval.json()["error"]["code"] == "JOB_VERSION_NOT_PUBLISHED"

    # Publish job version
    pub_res = client.post(
        f"/api/v1/jobs/{job_id}/versions/{ver_id}/publish",
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert pub_res.status_code == 200

    # Evaluate (creates v1, 201)
    ev1 = client.post(
        "/api/v1/assessments/evaluate",
        json={"job_version_id": ver_id, "candidate_id": cid, "force": False},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ev1.status_code == 201
    a1 = ev1.json()
    assert a1["assessment_version"] == 1
    assert a1["overall_status"] == "ELIGIBLE"
    assert a1["human_review_status"] == "PENDING_REVIEW"
    assert a1["idempotent_reused"] is False
    aid1 = a1["id"]

    # Idempotent re-evaluation with force=false returns 200 & same ID
    ev1_again = client.post(
        "/api/v1/assessments/evaluate",
        json={"job_version_id": ver_id, "candidate_id": cid, "force": False},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ev1_again.status_code == 200
    assert ev1_again.json()["id"] == aid1
    assert ev1_again.json()["idempotent_reused"] is True

    # force=true creates v2 without erasing v1
    ev2 = client.post(
        "/api/v1/assessments/evaluate",
        json={"job_version_id": ver_id, "candidate_id": cid, "force": True},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ev2.status_code == 201
    assert ev2.json()["assessment_version"] == 2

    # Human review: HOLD -> OVERRIDDEN -> stale optimistic lock 409
    hold_res = client.post(
        f"/api/v1/assessments/{aid1}/review",
        json={
            "expected_review_version": 1,
            "action": "HOLD",
            "reason_code": "VERIFY_DATES",
            "rationale": "Checking employment dates with candidate during intake.",
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert hold_res.status_code == 200
    assert hold_res.json()["human_review_status"] == "HOLD"
    assert hold_res.json()["reviewed_decision"] is None
    assert hold_res.json()["overall_status"] == "ELIGIBLE"
    assert hold_res.json()["review_version"] == 2

    stale_res = client.post(
        f"/api/v1/assessments/{aid1}/review",
        json={
            "expected_review_version": 1,
            "action": "APPROVED",
            "reason_code": "STALE_CHECK",
            "rationale": "Attempting stale update with outdated version.",
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert stale_res.status_code == 409
    assert stale_res.json()["error"]["code"] == "REVIEW_CONFLICT"

    ov_res = client.post(
        f"/api/v1/assessments/{aid1}/review",
        json={
            "expected_review_version": 2,
            "action": "OVERRIDDEN",
            "new_decision": "INSUFFICIENT_EVIDENCE",
            "reason_code": "CLARIFICATION_NEEDED",
            "rationale": "Need verification of backend scope before final shortlist.",
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ov_res.status_code == 200
    assert ov_res.json()["human_review_status"] == "OVERRIDDEN"
    assert ov_res.json()["reviewed_decision"] == "INSUFFICIENT_EVIDENCE"
    assert ov_res.json()["overall_status"] == "ELIGIBLE"  # Engine outcome immutable!
    assert len(ov_res.json()["reviews"]) == 2

    # Candidate privacy & RBAC checks
    cand_login = client.post(
        "/api/v1/auth/login",
        json={"email": f"cand.assess.{tag}@example.com", "password": "StrongPassword123!"},
    )
    assert cand_login.status_code == 200
    cand_csrf2 = cand_login.json()["csrf_token"]

    # Candidate denied evaluate, review, and recruiter list
    assert (
        client.post(
            "/api/v1/assessments/evaluate",
            json={"job_version_id": ver_id, "candidate_id": cid},
            headers={"X-CSRF-Token": cand_csrf2},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/assessments/{aid1}/review",
            json={
                "expected_review_version": 3,
                "action": "APPROVED",
                "reason_code": "SELF_APPROVE",
                "rationale": "Candidate should not be able to review own assessment.",
            },
            headers={"X-CSRF-Token": cand_csrf2},
        ).status_code
        == 403
    )
    assert client.get("/api/v1/assessments").status_code == 403

    # Candidate /assessments/me and /assessments/{id} exclude internal_explanation and reviews
    me_res = client.get("/api/v1/assessments/me")
    assert me_res.status_code == 200
    assert len(me_res.json()) == 2
    detail_res = client.get(f"/api/v1/assessments/{aid1}")
    assert detail_res.status_code == 200
    detail_body = detail_res.json()
    assert "reviews" not in detail_body
    assert "internal_explanation" not in detail_body["criterion_results"][0]

    # Another candidate cannot read aid1 (403 IDOR)
    _register_and_build_profile(
        client,
        f"other.cand.{tag}@example.com",
        "Other Candidate",
        ["Skills", "Python"],
    )
    assert client.get(f"/api/v1/assessments/{aid1}").status_code == 403

    # Log back in as owner candidate and delete resume -> redacts snippets, preserves assessment
    cand_login2 = client.post(
        "/api/v1/auth/login",
        json={"email": f"cand.assess.{tag}@example.com", "password": "StrongPassword123!"},
    )
    cand_csrf3 = cand_login2.json()["csrf_token"]
    assert (
        client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": cand_csrf3}).status_code
        == 204
    )

    db_session.expire_all()
    preserved = db_session.get(CandidateAssessment, uuid.UUID(aid1))
    assert preserved is not None
    assert preserved.resume_id == uuid.UUID(rid)
    assert preserved.profile_extraction_id is None
    crits = db_session.scalars(
        select(AssessmentCriterionResult).where(
            AssessmentCriterionResult.assessment_id == uuid.UUID(aid1)
        )
    ).all()
    redacted_refs = [
        ref for c in crits for ref in c.evidence_refs if ref.get("evidence_purged") is True
    ]
    assert len(redacted_refs) > 0
    assert all(ref["source_snippet"] == REDACTED_SNIPPET_MARKER for ref in redacted_refs)


def test_multiple_resumes_do_not_fall_back_to_stale_extraction(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "multi_res_store"))
    get_settings.cache_clear()

    tag = uuid.uuid4().hex[:6]
    cand_csrf, cid, _ = _register_and_build_profile(
        client,
        f"multi.{tag}@example.com",
        "Multi Resume Candidate",
        ["Skills", "Python"],
    )

    # Upload a second resume (becomes active), do NOT extract it
    up2 = client.post(
        "/api/v1/resumes",
        files={"file": ("newer.docx", _make_docx(["Skills", "Go"]), DOCX_MIME)},
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert up2.status_code == 201
    rid2 = up2.json()["id"]
    assert (
        client.post(
            f"/api/v1/resumes/{rid2}/activate", headers={"X-CSRF-Token": cand_csrf}
        ).status_code
        == 200
    )

    rec_csrf = _login_user(client, db_session, f"rec.multi.{tag}@example.com", RoleName.RECRUITER)
    job_res = client.post(
        "/api/v1/jobs",
        json={
            "title": f"Go Role {tag}",
            "description_text": "Backend Go engineering role with distributed services.",
            "requirements": [{"requirement_type": "skill", "priority": "required", "label": "Go"}],
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert job_res.status_code == 201
    job_id = job_res.json()["id"]
    ver_id = job_res.json()["latest_version"]["id"]
    assert (
        client.post(
            f"/api/v1/jobs/{job_id}/versions/{ver_id}/publish",
            headers={"X-CSRF-Token": rec_csrf},
        ).status_code
        == 200
    )

    # Must NOT silently fall back to older resume's extraction
    res = client.post(
        "/api/v1/assessments/evaluate",
        json={"job_version_id": ver_id, "candidate_id": cid},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "PROFILE_EXTRACTION_REQUIRED"


def test_review_override_validation_and_deletion_retry_idempotency(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.storage import StorageError
    from app.modules.resumes.service import get_resume_storage

    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "retry_assess_store"))
    get_settings.cache_clear()

    tag = uuid.uuid4().hex[:6]
    cand_csrf, cid, rid = _register_and_build_profile(
        client,
        f"retry.assess.{tag}@example.com",
        "Retry Candidate",
        ["Skills", "Python"],
    )

    rec_csrf = _login_user(client, db_session, f"rec.retry.{tag}@example.com", RoleName.RECRUITER)
    job_res = client.post(
        "/api/v1/jobs",
        json={
            "title": f"Python Role {tag}",
            "description_text": "Python engineering role with deterministic assessment.",
            "requirements": [
                {"requirement_type": "skill", "priority": "required", "label": "Python"}
            ],
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert job_res.status_code == 201
    job_id = job_res.json()["id"]
    ver_id = job_res.json()["latest_version"]["id"]
    assert (
        client.post(
            f"/api/v1/jobs/{job_id}/versions/{ver_id}/publish",
            headers={"X-CSRF-Token": rec_csrf},
        ).status_code
        == 200
    )

    ev = client.post(
        "/api/v1/assessments/evaluate",
        json={"job_version_id": ver_id, "candidate_id": cid},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ev.status_code == 201
    aid = ev.json()["id"]

    # Override with same decision as engine overall_status -> 422 OVERRIDE_MUST_DIFFER
    bad_ov = client.post(
        f"/api/v1/assessments/{aid}/review",
        json={
            "expected_review_version": 1,
            "action": "OVERRIDDEN",
            "new_decision": "ELIGIBLE",
            "reason_code": "SAME_DECISION",
            "rationale": "Attempting override with identical decision should fail.",
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert bad_ov.status_code == 422
    assert bad_ov.json()["error"]["code"] == "OVERRIDE_MUST_DIFFER"

    # Valid override -> APPROVED preserves overridden decision
    ov = client.post(
        f"/api/v1/assessments/{aid}/review",
        json={
            "expected_review_version": 1,
            "action": "OVERRIDDEN",
            "new_decision": "INSUFFICIENT_EVIDENCE",
            "reason_code": "NEEDS_PORTFOLIO",
            "rationale": "Requesting repository portfolio before confirming eligibility.",
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ov.status_code == 200
    assert ov.json()["reviewed_decision"] == "INSUFFICIENT_EVIDENCE"

    app_after = client.post(
        f"/api/v1/assessments/{aid}/review",
        json={
            "expected_review_version": 2,
            "action": "APPROVED",
            "reason_code": "PORTFOLIO_OK",
            "rationale": "Approving prior override decision after follow-up review.",
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert app_after.status_code == 200
    assert app_after.json()["human_review_status"] == "APPROVED"
    assert app_after.json()["reviewed_decision"] == "INSUFFICIENT_EVIDENCE"
    assert app_after.json()["overall_status"] == "ELIGIBLE"

    # Verify RESTRICT foreign keys on candidate_id and job_id
    fk_ondelete = {
        fk.column.table.name: fk.ondelete for fk in CandidateAssessment.__table__.foreign_keys
    }
    assert fk_ondelete["candidates"] == "RESTRICT"
    assert fk_ondelete["jobs"] == "RESTRICT"
    assert fk_ondelete["job_versions"] == "RESTRICT"

    # Storage failure during resume deletion redacts assessment refs and allows retry
    cand_login = client.post(
        "/api/v1/auth/login",
        json={"email": f"retry.assess.{tag}@example.com", "password": "StrongPassword123!"},
    )
    cand_csrf2 = cand_login.json()["csrf_token"]

    real_storage = get_resume_storage()

    class _FailingDeleteStorage:
        def delete(self, key: str) -> None:
            raise StorageError("Simulated storage outage")

    client.app.dependency_overrides[get_resume_storage] = lambda: _FailingDeleteStorage()
    try:
        fail_del = client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": cand_csrf2})
        assert fail_del.status_code == 500
    finally:
        client.app.dependency_overrides.pop(get_resume_storage, None)

    # Retry succeeds idempotently (204)
    client.app.dependency_overrides[get_resume_storage] = lambda: real_storage
    try:
        retry_del = client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": cand_csrf2})
        assert retry_del.status_code == 204
    finally:
        client.app.dependency_overrides.pop(get_resume_storage, None)
