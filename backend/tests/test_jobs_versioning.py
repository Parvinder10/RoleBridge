from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit import AuditEvent
from app.models.identity import RoleName
from tests.conftest import create_user_with_role


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


def test_job_draft_publish_immutability_and_versioning(
    client: TestClient, db_session: Session
) -> None:
    create_user_with_role(
        db_session,
        email="recruiter.jobs@example.com",
        password="RecruiterPassword123!",
        role_name=RoleName.RECRUITER,
    )
    create_user_with_role(
        db_session,
        email="candidate.jobs@example.com",
        password="CandidatePassword123!",
        role_name=RoleName.CANDIDATE,
    )

    csrf = _login(client, "recruiter.jobs@example.com", "RecruiterPassword123!")

    # 1. Create draft job (v1)
    create_resp = client.post(
        "/api/v1/jobs",
        json={
            "title": "Backend Engineer",
            "department": "Engineering",
            "location": "Remote",
            "description_text": "Build deterministic, evidence-linked backend APIs in Python.",
            "requirements": [
                {
                    "requirement_type": "skill",
                    "priority": "required",
                    "label": "Python",
                    "min_years": 2.0,
                }
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert create_resp.status_code == 201
    job = create_resp.json()
    job_id = job["id"]
    v1_id = job["latest_version"]["id"]
    assert job["latest_version"]["version_number"] == 1
    assert job["latest_version"]["is_published"] is False

    # 2. Edit draft v1
    patch_resp = client.patch(
        f"/api/v1/jobs/{job_id}/versions/{v1_id}",
        json={"location": "Hybrid - Bengaluru"},
        headers={"X-CSRF-Token": csrf},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["location"] == "Hybrid - Bengaluru"

    # 3. Candidate cannot publish or see unpublished draft
    cand_csrf = _login(client, "candidate.jobs@example.com", "CandidatePassword123!")
    unauth_pub = client.post(
        f"/api/v1/jobs/{job_id}/versions/{v1_id}/publish",
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert unauth_pub.status_code == 403
    assert client.get(f"/api/v1/jobs/{job_id}").status_code == 404

    # 4. Recruiter publishes v1
    csrf = _login(client, "recruiter.jobs@example.com", "RecruiterPassword123!")
    pub_resp = client.post(
        f"/api/v1/jobs/{job_id}/versions/{v1_id}/publish",
        headers={"X-CSRF-Token": csrf},
    )
    assert pub_resp.status_code == 200
    assert pub_resp.json()["is_published"] is True

    # Re-publishing same version fails with 409
    re_pub = client.post(
        f"/api/v1/jobs/{job_id}/versions/{v1_id}/publish",
        headers={"X-CSRF-Token": csrf},
    )
    assert re_pub.status_code == 409

    # 5. Published v1 is immutable
    mutate_pub = client.patch(
        f"/api/v1/jobs/{job_id}/versions/{v1_id}",
        json={"title": "Silently Altered Title"},
        headers={"X-CSRF-Token": csrf},
    )
    assert mutate_pub.status_code == 409
    assert mutate_pub.json()["error"]["code"] == "PUBLISHED_VERSION_IMMUTABLE"

    # 6. Create v2 from published job while preserving v1
    v2_resp = client.post(
        f"/api/v1/jobs/{job_id}/versions",
        json={
            "title": "Senior Backend Engineer",
            "department": "Engineering",
            "location": "Hybrid - Bengaluru",
            "description_text": "Lead backend API design and PostgreSQL data modeling.",
            "requirements": [
                {
                    "requirement_type": "skill",
                    "priority": "required",
                    "label": "PostgreSQL",
                    "min_years": 3.0,
                }
            ],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert v2_resp.status_code == 201
    v2 = v2_resp.json()
    assert v2["version_number"] == 2
    assert v2["is_published"] is False

    # 7. Version history preserves both v1 and v2; published endpoint still returns v1
    history = client.get(f"/api/v1/jobs/{job_id}/versions").json()
    assert [v["version_number"] for v in history] == [2, 1]
    assert history[1]["title"] == "Backend Engineer"

    published = client.get(f"/api/v1/jobs/{job_id}/published").json()
    assert published["version_number"] == 1

    # 8. Audit events persisted for all lifecycle steps
    actions = set(
        db_session.scalars(
            select(AuditEvent.action).where(
                AuditEvent.action.in_(
                    [
                        "JOB_CREATED",
                        "JOB_DRAFT_UPDATED",
                        "JOB_VERSION_PUBLISHED",
                        "JOB_VERSION_CREATED",
                    ]
                )
            )
        ).all()
    )
    assert actions == {
        "JOB_CREATED",
        "JOB_DRAFT_UPDATED",
        "JOB_VERSION_PUBLISHED",
        "JOB_VERSION_CREATED",
    }
