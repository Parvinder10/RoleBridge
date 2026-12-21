import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete

from app.models.assessments import AssessmentCriterionResult, CandidateAssessment
from app.models.background_jobs import BackgroundJob
from app.models.identity import Candidate, RoleName, User, UserSession
from app.models.jobs import Job, JobRequirement, JobVersion
from app.modules.background_jobs.service import (
    claim_next_job,
    enqueue_job,
    mark_job_failed,
    mark_job_succeeded,
)
from app.modules.background_jobs.worker import process_one_job
from tests.conftest import create_user_with_role
from tests.test_extraction import make_text_pdf


def _login(client, email: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.cookies.get("rb_csrf")


def test_background_job_leases_recovery_backoff_and_dlq(db_session):
    db_session.execute(delete(BackgroundJob))
    db_session.commit()
    j1 = enqueue_job(
        db_session,
        job_type="search.reindex_candidate",
        payload={"candidate_id": str(uuid.uuid4())},
        idempotency_key="reindex:c1",
        max_attempts=2,
        priority=10,
    )
    j1_dup = enqueue_job(
        db_session,
        job_type="search.reindex_candidate",
        payload={"candidate_id": str(uuid.uuid4())},
        idempotency_key="reindex:c1",
        max_attempts=2,
        priority=10,
    )
    assert j1.id == j1_dup.id
    db_session.commit()

    claimed = claim_next_job(db_session, worker_id="w1", lease_seconds=30)
    assert claimed is not None
    assert claimed.id == j1.id
    assert claimed.status == "RUNNING"
    assert claimed.attempts == 1
    assert claimed.locked_by == "w1"

    # Simulate worker crash by expiring lease in the past
    claimed.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
    db_session.commit()

    reclaimed = claim_next_job(db_session, worker_id="w2", lease_seconds=30)
    assert reclaimed is not None
    assert reclaimed.id == j1.id
    assert reclaimed.attempts == 2
    assert reclaimed.locked_by == "w2"

    # Failing when attempts == max_attempts moves job to DEAD_LETTER
    failed = mark_job_failed(db_session, job_id=j1.id, worker_id="w2", error_message="boom")
    assert failed.status == "DEAD_LETTER"
    assert failed.last_error == "boom"

    # Once DEAD_LETTER, same idempotency_key can be enqueued again cleanly
    j2 = enqueue_job(
        db_session,
        job_type="search.reindex_candidate",
        payload={"candidate_id": str(uuid.uuid4())},
        idempotency_key="reindex:c1",
        max_attempts=3,
    )
    assert j2.id != j1.id
    db_session.commit()

    c2 = claim_next_job(db_session, worker_id="w1", lease_seconds=30)
    assert c2 is not None
    done = mark_job_succeeded(db_session, job_id=c2.id, worker_id="w1")
    assert done.status == "SUCCEEDED"


def test_admin_background_jobs_api_and_async_resume_extraction(client, db_session):
    db_session.execute(delete(BackgroundJob))
    db_session.commit()
    admin = create_user_with_role(
        db_session,
        email="admin_jobs@example.com",
        password="StrongPass!123",
        role_name=RoleName.ADMIN,
    )
    cand = create_user_with_role(
        db_session,
        email="cand_jobs@example.com",
        password="StrongPass!123",
        role_name=RoleName.CANDIDATE,
    )
    db_session.add(Candidate(user_id=cand.id, full_name="Cand Jobs", email=cand.email))
    db_session.commit()

    cand_csrf = _login(client, cand.email, "StrongPass!123")
    pdf_bytes = make_text_pdf(["Skills: Python, FastAPI, PostgreSQL. 2021 - 2024 Backend Engineer"])
    up = client.post(
        "/api/v1/resumes",
        files={"file": ("resume.pdf", pdf_bytes, "application/pdf")},
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert up.status_code == 201
    resume_id = up.json()["id"]

    # Enqueue async extraction -> 202 Accepted
    queued = client.post(
        f"/api/v1/resumes/{resume_id}/extract-async",
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert queued.status_code == 202
    job_id = uuid.UUID(queued.json()["job_id"])

    # Candidate cannot view admin background-jobs endpoint
    assert client.get("/api/v1/background-jobs").status_code == 403

    # Worker processes queued extraction + profile + search index
    processed = process_one_job(db_session, worker_id="test-worker")
    assert processed is True
    job = db_session.get(BackgroundJob, job_id)
    assert job is not None
    assert job.last_error is None
    assert job.status == "SUCCEEDED"

    # Admin can inspect jobs and retry DEAD_LETTER jobs
    dead_job = enqueue_job(
        db_session,
        job_type="lifecycle.cleanup_expired_sessions",
        payload={"retention_days": 30},
        max_attempts=1,
    )
    dead_job.status = "DEAD_LETTER"
    dead_job.attempts = 1
    dead_job.last_error = "transient failure"
    db_session.commit()

    admin_csrf = _login(client, admin.email, "StrongPass!123")
    listed = client.get("/api/v1/background-jobs")
    assert listed.status_code == 200
    assert listed.json()["counts"].get("SUCCEEDED", 0) >= 1

    retried = client.post(
        f"/api/v1/background-jobs/{dead_job.id}/retry",
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert retried.status_code == 200
    assert retried.json()["status"] == "PENDING"
    assert process_one_job(db_session, worker_id="test-worker") is True


def test_session_cleanup_and_candidate_privacy_export_and_anonymize(client, db_session):
    db_session.execute(delete(BackgroundJob))
    db_session.commit()
    cand = create_user_with_role(
        db_session,
        email="cand_privacy@example.com",
        password="StrongPass!123",
        role_name=RoleName.CANDIDATE,
    )
    cand_profile = Candidate(user_id=cand.id, full_name="Cand Privacy", email=cand.email)
    db_session.add(cand_profile)
    db_session.commit()
    db_session.refresh(cand_profile)

    # Create an old expired session to verify lifecycle cleanup
    old_session = UserSession(
        user_id=cand.id,
        token_hash="expired_hash_" + uuid.uuid4().hex,
        csrf_token="csrf_" + uuid.uuid4().hex,
        expires_at=datetime.now(UTC) - timedelta(days=45),
    )
    db_session.add(old_session)
    db_session.commit()

    enqueue_job(
        db_session,
        job_type="lifecycle.cleanup_expired_sessions",
        payload={"retention_days": 30},
    )
    db_session.commit()
    assert process_one_job(db_session, worker_id="cleanup-worker") is True
    db_session.expire_all()
    assert db_session.get(UserSession, old_session.id) is None

    # Upload resume + create an assessment record to verify history preservation & redaction
    cand_csrf = _login(client, cand.email, "StrongPass!123")
    pdf_bytes = make_text_pdf(["Python Developer with PostgreSQL"])
    up = client.post(
        "/api/v1/resumes",
        files={"file": ("cv.pdf", pdf_bytes, "application/pdf")},
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert up.status_code == 201
    resume_id = uuid.UUID(up.json()["id"])

    recruiter = create_user_with_role(
        db_session,
        email="rec_priv@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    job = Job(created_by=recruiter.id)
    db_session.add(job)
    db_session.flush()
    jv = JobVersion(
        job_id=job.id,
        version_number=1,
        title="Backend Engineer",
        description_text="Python role",
        is_published=False,
        created_by=recruiter.id,
    )
    db_session.add(jv)
    db_session.flush()
    req = JobRequirement(
        job_version_id=jv.id,
        requirement_type="skill",
        priority="required",
        label="Python",
    )
    db_session.add(req)
    db_session.flush()
    jv.is_published = True
    db_session.flush()

    assessment = CandidateAssessment(
        candidate_id=cand_profile.id,
        job_id=job.id,
        job_version_id=jv.id,
        resume_id=resume_id,
        assessment_version=1,
        rule_engine_version="1.0.0",
        overall_status="ELIGIBLE",
        required_met_count=1,
        required_missing_count=0,
        required_unmet_count=0,
        preferred_met_count=0,
        evaluated_by=recruiter.id,
    )
    db_session.add(assessment)
    db_session.flush()
    crit = AssessmentCriterionResult(
        assessment_id=assessment.id,
        job_requirement_id=req.id,
        requirement_snapshot={"label": "Python"},
        status="ELIGIBLE",
        evidence_refs=[
            {
                "source_type": "resume_evidence_block",
                "resume_id": str(resume_id),
                "source_snippet": "Sensitive PII snippet from CV",
                "evidence_purged": False,
            }
        ],
        missing_information=[],
        candidate_explanation="Python requirement satisfied.",
        internal_explanation="Internal recruiter note: matched Python.",
    )
    db_session.add(crit)
    db_session.commit()

    # Export candidate data (must omit internal recruiter_explanation & storage_key)
    exported = client.get("/api/v1/privacy/export")
    assert exported.status_code == 200
    body = exported.json()
    assert body["candidate"]["id"] == str(cand_profile.id)
    assert len(body["resumes"]) == 1
    assert "storage_key" not in body["resumes"][0]
    assert "Internal recruiter note" not in str(body)

    # Anonymize candidate account
    anon = client.post("/api/v1/privacy/anonymize", headers={"X-CSRF-Token": cand_csrf})
    assert anon.status_code == 200
    assert anon.json()["status"] == "ANONYMIZED"
    assert anon.json()["resumes_deleted"] == 1
    assert anon.json()["redacted_assessment_criteria"] == 1

    db_session.expire_all()
    refreshed_cand = db_session.get(Candidate, cand_profile.id)
    assert refreshed_cand is not None
    assert refreshed_cand.full_name == "[ANONYMIZED]"
    refreshed_user = db_session.get(User, cand.id)
    assert refreshed_user is not None
    assert refreshed_user.is_active is False

    # Assessment history is preserved, while resume snippet is redacted
    assert db_session.get(CandidateAssessment, assessment.id) is not None
    refreshed_crit = db_session.get(AssessmentCriterionResult, crit.id)
    assert refreshed_crit is not None
    assert refreshed_crit.evidence_refs[0]["evidence_purged"] is True
    assert "Sensitive PII snippet" not in str(refreshed_crit.evidence_refs)


def test_worker_async_export_and_tenant_graph_isolation(client, db_session, tmp_path, monkeypatch):
    from app.core.config import get_settings
    from app.models.data_workspace import DataExport, TalentRecord
    from app.models.talent_graph import TalentGraphNode
    from app.modules.background_jobs.worker import dispatch_job

    db_session.execute(delete(BackgroundJob))
    db_session.commit()

    monkeypatch.setenv("DATA_EXPORT_STORAGE_ROOT", str(tmp_path / "exports"))
    get_settings.cache_clear()
    try:
        owner_rec = create_user_with_role(
            db_session,
            email="worker_exp_owner@example.com",
            password="StrongPass!123",
            role_name=RoleName.RECRUITER,
        )
        other_rec = create_user_with_role(
            db_session,
            email="worker_exp_other@example.com",
            password="StrongPass!123",
            role_name=RoleName.RECRUITER,
        )
        db_session.add(
            TalentRecord(
                id=uuid.uuid4(),
                tenant_key="default",
                external_key="WORKER-DEF-1",
                full_name="Default Tenant Engineer",
                email="def@example.com",
                skills_json=["Python"],
                created_by=owner_rec.id,
            )
        )
        org_beta_rec_id = uuid.uuid4()
        db_session.add(
            TalentRecord(
                id=org_beta_rec_id,
                tenant_key="org_beta",
                external_key="WORKER-BETA-1",
                full_name="Beta Tenant Engineer",
                email="beta@example.com",
                skills_json=["Rust"],
                created_by=owner_rec.id,
            )
        )
        db_session.commit()

        owner_csrf = _login(client, owner_rec.email, "StrongPass!123")
        queued_exp = client.post(
            "/api/v1/workspace/exports",
            json={"export_format": "csv", "include_sensitive": False, "run_immediately": False},
            headers={"X-CSRF-Token": owner_csrf},
        )
        assert queued_exp.status_code == 202
        exp_id = uuid.UUID(queued_exp.json()["id"])
        assert queued_exp.json()["status"] == "QUEUED"
        assert queued_exp.json()["background_job_id"] is not None

        # Cross-tenant header must be rejected on download attempt and listing
        assert (
            client.get(
                f"/api/v1/workspace/exports/{exp_id}/download",
                headers={"X-Tenant-Key": "org_beta"},
            ).status_code
            == 403
        )

        # Worker processes queued data.export_execute job
        assert process_one_job(db_session, worker_id="export-worker") is True
        db_session.expire_all()
        exp_row = db_session.get(DataExport, exp_id)
        assert exp_row is not None
        assert exp_row.status == "COMPLETED"
        assert exp_row.row_count == 1
        job_row = db_session.get(BackgroundJob, exp_row.background_job_id)
        assert job_row is not None
        assert job_row.status == "SUCCEEDED"

        dl = client.get(f"/api/v1/workspace/exports/{exp_id}/download")
        assert dl.status_code == 200
        assert "WORKER-DEF-1" in dl.text
        assert "WORKER-BETA-1" not in dl.text

        # Other recruiter (non-owner, non-admin) is forbidden from downloading owner's export
        _login(client, other_rec.email, "StrongPass!123")
        assert client.get(f"/api/v1/workspace/exports/{exp_id}/download").status_code == 403

        # Worker talent_graph.sync_full uses payload tenant_key instead of default tenant
        dispatch_job(
            db_session,
            job_type="talent_graph.sync_full",
            payload={"limit_records": 50, "tenant_key": "org_beta"},
        )
        beta_node = db_session.query(TalentGraphNode).filter_by(entity_id=org_beta_rec_id).first()
        assert beta_node is not None
        default_node = (
            db_session.query(TalentGraphNode)
            .filter_by(label="Default Tenant Engineer", node_type="talent_record")
            .first()
        )
        assert default_node is None
    finally:
        get_settings.cache_clear()


def test_inline_execution_sets_running_lease_and_marks_failed_on_error(
    client, db_session, monkeypatch
):
    from app.core.storage import LocalPrivateStorage, StorageError

    db_session.execute(delete(BackgroundJob))
    db_session.commit()

    rec = create_user_with_role(
        db_session,
        email="inline_fail_rec@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    csrf = _login(client, rec.email, "StrongPass!123")

    def _boom(*_args, **_kwargs):
        raise StorageError("disk full")

    monkeypatch.setattr(LocalPrivateStorage, "save_from_temp", _boom)
    res = client.post(
        "/api/v1/workspace/exports",
        json={"export_format": "csv", "include_sensitive": False, "run_immediately": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 500
    jobs = db_session.query(BackgroundJob).all()
    assert len(jobs) == 1
    assert jobs[0].status == "DEAD_LETTER"
    assert jobs[0].attempts == 1
    assert jobs[0].locked_by is None
    assert "Failed to persist export file to private storage" in (jobs[0].last_error or "")
