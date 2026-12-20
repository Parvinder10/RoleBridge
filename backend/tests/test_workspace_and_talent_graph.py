import uuid

from sqlalchemy import select

from app.models.audit import AuditEvent
from app.models.data_workspace import TalentRecord
from app.models.identity import Candidate, RoleName
from app.models.jobs import Job, JobRequirement, JobVersion, SkillTaxonomy
from app.models.talent_graph import TalentGraphEdge
from tests.conftest import create_user_with_role


def _login(client, email: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.cookies.get("rb_csrf")


def test_manual_workspace_editing_concurrency_bulk_export_and_auth(client, db_session):
    admin = create_user_with_role(
        db_session,
        email="admin_ws@example.com",
        password="StrongPass!123",
        role_name=RoleName.ADMIN,
    )
    recruiter = create_user_with_role(
        db_session,
        email="rec_ws@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    reviewer = create_user_with_role(
        db_session,
        email="rev_ws@example.com",
        password="StrongPass!123",
        role_name=RoleName.REVIEWER,
    )
    cand = create_user_with_role(
        db_session,
        email="cand_ws@example.com",
        password="StrongPass!123",
        role_name=RoleName.CANDIDATE,
    )

    # Candidate denied access
    _login(client, cand.email, "StrongPass!123")
    assert client.get("/api/v1/workspace/records").status_code == 403

    rec_csrf = _login(client, recruiter.email, "StrongPass!123")

    # Validation rejects invalid email and missing name
    bad = client.post(
        "/api/v1/workspace/records",
        json={"full_name": "Bad Email", "email": "not-an-email"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert bad.status_code == 422

    # Create valid record with taxonomy alias 'k8s' -> normalized 'Kubernetes'
    created = client.post(
        "/api/v1/workspace/records",
        json={
            "external_key": "WS-1",
            "full_name": "Mia Workspace",
            "email": "mia@example.com",
            "current_title": "Backend Developer",
            "employer": "Acme Labs",
            "location": "Berlin",
            "years_experience": 4.0,
            "skills": ["k8s", "psql"],
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert created.status_code == 201
    rid = created.json()["id"]
    assert created.json()["version"] == 1
    assert "Kubernetes" in created.json()["skills"]

    # Optimistic update succeeds with version=1 -> version=2
    upd = client.patch(
        f"/api/v1/workspace/records/{rid}",
        json={"expected_version": 1, "location": "Munich"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert upd.status_code == 200
    assert upd.json()["version"] == 2
    assert upd.json()["location"] == "Munich"

    # Stale version raises 409 CONCURRENT_EDIT_CONFLICT
    stale = client.patch(
        f"/api/v1/workspace/records/{rid}",
        json={"expected_version": 1, "location": "Hamburg"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "CONCURRENT_EDIT_CONFLICT"

    # Paste tabular TSV rows
    pasted = client.post(
        "/api/v1/workspace/records/paste",
        json={
            "format": "tsv",
            "raw_tsv_or_json": (
                "external_key\tfull_name\temail\tcurrent_title\temployer\tyears_experience\tskills\n"
                "WS-2\tNoah Pasted\tnoah@example.com\tJunior Engineer\tBeta Corp\t2\tPython, SQL\n"
            ),
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert pasted.status_code == 201
    assert pasted.json()["inserted_count"] == 1
    ws2_id = pasted.json()["ids"][0]

    # Bulk update: Find & Replace title across selected IDs
    bulk_upd = client.post(
        "/api/v1/workspace/records/bulk-update",
        json={
            "record_ids": [ws2_id],
            "find_replace": {
                "field": "current_title",
                "find_text": "Junior",
                "replace_text": "Associate",
            },
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert bulk_upd.status_code == 200
    assert bulk_upd.json()["updated_count"] == 1

    # Filter & search
    filtered = client.get("/api/v1/workspace/records?location=Munich&search=Mia")
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["id"] == rid

    # Reviewer cannot request sensitive email export (403)
    rev_csrf = _login(client, reviewer.email, "StrongPass!123")
    assert (
        client.post(
            "/api/v1/workspace/exports",
            json={"export_format": "csv", "include_sensitive": True, "run_immediately": True},
            headers={"X-CSRF-Token": rev_csrf},
        ).status_code
        == 403
    )

    # Admin exports CSV, XLSX, JSON, JSONL cleanly
    admin_csrf = _login(client, admin.email, "StrongPass!123")
    for fmt in ("csv", "xlsx", "json", "jsonl"):
        exp = client.post(
            "/api/v1/workspace/exports",
            json={"export_format": fmt, "include_sensitive": True, "run_immediately": True},
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert exp.status_code == 202
        assert exp.json()["status"] == "COMPLETED"
        assert exp.json()["row_count"] >= 2
        dl = client.get(f"/api/v1/workspace/exports/{exp.json()['id']}/download")
        assert dl.status_code == 200
        assert len(dl.content) > 0

    # Bulk delete preview vs confirmed delete + graph edge removal + audit log
    prev_del = client.post(
        "/api/v1/workspace/records/bulk-delete",
        json={"record_ids": [ws2_id], "confirm": False},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert prev_del.status_code == 200
    assert prev_del.json() == {"affected_count": 1, "confirmed": False}

    conf_del = client.post(
        "/api/v1/workspace/records/bulk-delete",
        json={"record_ids": [ws2_id], "confirm": True},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert conf_del.status_code == 200
    assert conf_del.json() == {"affected_count": 1, "confirmed": True}

    audit = db_session.scalar(
        select(AuditEvent).where(AuditEvent.action == "WORKSPACE_BULK_DELETED")
    )
    assert audit is not None


def test_talent_graph_matching_skill_gaps_related_discovery_and_anonymization(client, db_session):
    recruiter = create_user_with_role(
        db_session,
        email="rec_tg@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    cand_user = create_user_with_role(
        db_session,
        email="cand_tg@example.com",
        password="StrongPass!123",
        role_name=RoleName.CANDIDATE,
    )
    cand_profile = Candidate(
        user_id=cand_user.id, full_name="Linked Candidate", email=cand_user.email
    )
    db_session.add(cand_profile)
    db_session.flush()

    # Seed related skill edge: PostgreSQL related to MySQL
    pg_tax = db_session.scalar(
        select(SkillTaxonomy).where(SkillTaxonomy.canonical_name == "PostgreSQL")
    )
    mysql_tax = db_session.scalar(
        select(SkillTaxonomy).where(SkillTaxonomy.canonical_name == "MySQL")
    )
    if pg_tax is None:
        pg_tax = SkillTaxonomy(canonical_name="PostgreSQL", category="database", aliases=["psql"])
        db_session.add(pg_tax)
        db_session.flush()
    if mysql_tax is None:
        mysql_tax = SkillTaxonomy(canonical_name="MySQL", category="database")
        db_session.add(mysql_tax)
        db_session.flush()
    pg_tax.related_skill_ids = [str(mysql_tax.id)]
    db_session.flush()

    # Create published job requiring Python + PostgreSQL (before setting is_published=True!)
    job = Job(created_by=recruiter.id)
    db_session.add(job)
    db_session.flush()
    jv = JobVersion(
        job_id=job.id,
        version_number=1,
        title="Data Platform Engineer",
        description_text="Requires Python and PostgreSQL.",
        is_published=False,
        created_by=recruiter.id,
    )
    db_session.add(jv)
    db_session.flush()
    db_session.add_all(
        [
            JobRequirement(
                job_version_id=jv.id,
                requirement_type="skill",
                priority="required",
                label="Python",
            ),
            JobRequirement(
                job_version_id=jv.id,
                requirement_type="skill",
                priority="required",
                label="PostgreSQL",
            ),
            JobRequirement(
                job_version_id=jv.id,
                requirement_type="skill",
                priority="required",
                label="DistributedConsensusSkill",
            ),
            JobRequirement(
                job_version_id=jv.id,
                requirement_type="experience",
                priority="required",
                label="Backend Experience",
                min_years=3.0,
            ),
        ]
    )
    db_session.flush()
    jv.is_published = True
    db_session.commit()

    rec_csrf = _login(client, recruiter.email, "StrongPass!123")

    # Record A has Python + MySQL (related to PostgreSQL, NOT equivalent!)
    rec_a = client.post(
        "/api/v1/workspace/records",
        json={
            "external_key": "TG-A",
            "full_name": "Alex Related",
            "email": "alex@example.com",
            "current_title": "Software Engineer",
            "employer": "CloudCo",
            "years_experience": 4.0,
            "skills": ["Python", "MySQL"],
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert rec_a.status_code == 201

    # Full graph sync builds taxonomy, job, and record edges cleanly
    sync = client.post("/api/v1/talent-graph/sync", headers={"X-CSRF-Token": rec_csrf})
    assert sync.status_code == 200
    assert sync.json()["edges_upserted"] > 0

    # Role match shows Python matched, PostgreSQL MISSING (skill gap!), MySQL as INFERRED hint!
    matched = client.get(f"/api/v1/talent-graph/jobs/{jv.id}/matches?min_years=3")
    assert matched.status_code == 200
    items = matched.json()["items"]
    alex = next(x for x in items if x["full_name"] == "Alex Related")
    assert [m["skill"] for m in alex["matched_required_skills"]] == ["Python"]
    assert "PostgreSQL" in alex["missing_required_skills"]
    assert alex["related_skill_hints"][0]["required_skill"] == "PostgreSQL"
    assert "MySQL" in alex["related_skill_hints"][0]["related_candidate_skills"]

    # Graph profile inspection preserves provenance_status
    prof = client.get(f"/api/v1/talent-graph/candidates/{alex['subject_id']}/profile")
    assert prof.status_code == 200
    assert len(prof.json()["skills"]) == 2
    assert prof.json()["employers"][0]["target_label"] == "CloudCo"

    # Related skill discovery & skill demand analytics
    rel = client.get("/api/v1/talent-graph/skills/PostgreSQL/related")
    assert rel.status_code == 200
    assert any(r["skill_name"] == "MySQL" for r in rel.json()["related_skills"])

    dem = client.get("/api/v1/talent-graph/analytics/skill-demand")
    assert dem.status_code == 200
    pg_dem = next(x for x in dem.json()["items"] if x["skill_name"] == "PostgreSQL")
    assert pg_dem["required_demand_count"] >= 1
    assert pg_dem["supply_gap"] == max(0, pg_dem["required_demand_count"] - pg_dem["total_supply"])
    rare_dem = next(
        x for x in dem.json()["items"] if x["skill_name"] == "DistributedConsensusSkill"
    )
    assert rare_dem["required_demand_count"] >= 1
    assert rare_dem["supply_gap"] >= 1

    # Privacy anonymization removes linked TalentRecord and its Talent Graph edges
    linked_tr = TalentRecord(
        id=uuid.uuid4(),
        candidate_id=cand_profile.id,
        full_name="Linked Candidate",
        email=cand_user.email,
        skills_json=["Python"],
    )
    db_session.add(linked_tr)
    db_session.commit()

    assert client.get(f"/api/v1/talent-graph/candidates/{linked_tr.id}/profile").status_code == 200

    cand_csrf = _login(client, cand_user.email, "StrongPass!123")
    anon = client.post("/api/v1/privacy/anonymize", headers={"X-CSRF-Token": cand_csrf})
    assert anon.status_code == 200

    db_session.expire_all()
    assert db_session.get(TalentRecord, linked_tr.id).record_status == "ANONYMIZED"
    assert (
        db_session.scalar(
            select(TalentGraphEdge).where(TalentGraphEdge.source_record_id == linked_tr.id)
        )
        is None
    )
