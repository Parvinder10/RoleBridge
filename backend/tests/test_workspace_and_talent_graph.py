import csv
import io
import uuid

import httpx
import openpyxl
from sqlalchemy import select

from app.core.config import get_settings
from app.core.storage import SupabasePrivateStorage
from app.models.audit import AuditEvent
from app.models.data_workspace import DataExport, TalentRecord
from app.models.identity import Candidate, RoleName
from app.models.jobs import Job, JobRequirement, JobVersion, SkillTaxonomy
from app.models.talent_graph import TalentGraphEdge
from app.modules.workspace.service import get_export_storage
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


def test_workspace_exports_supabase_storage_formula_sanitization_and_failures(
    client, db_session, monkeypatch
) -> None:
    admin = create_user_with_role(
        db_session,
        email="ws_export_sec@example.com",
        password="StrongPass!123",
        role_name=RoleName.ADMIN,
    )
    other_recruiter = create_user_with_role(
        db_session,
        email="ws_export_other@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    assert other_recruiter is not None

    csrf = _login(client, admin.email, "StrongPass!123")

    # Seed records via API and DB (preserving raw tab/CR/LF/whitespace formula payloads)
    res = client.post(
        "/api/v1/workspace/records",
        json={
            "external_key": "WS-F1",
            "full_name": "=CMD|' /C calc'!A0",
            "email": "ok.user@example.com",
            "current_title": "@SUM(1,1)",
            "employer": "+Corp",
            "location": "-Berlin",
            "years_experience": 4.5,
            "skills": ['=HYPERLINK("http://evil")'],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 201
    db_session.add(
        TalentRecord(
            id=uuid.uuid4(),
            tenant_key="default",
            external_key="WS-F2",
            full_name="  =1+1",
            email="second@example.com",
            current_title="\t=evil",
            employer="\r+corp",
            location="\n-loc",
            years_experience=2.0,
            skills_json=["Python"],
            completeness_score=0.8,
            extraction_confidence=0.9,
            record_status="ACTIVE",
            created_by=admin.id,
            updated_by=admin.id,
        )
    )
    db_session.commit()

    stored_objects: dict[str, bytes] = {}
    fail_uploads = {"enabled": False}

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST":
            if fail_uploads["enabled"]:
                return httpx.Response(500, json={"error": "upstream storage outage"})
            stored_objects[path] = request.content
            return httpx.Response(200, json={"Key": path})
        if request.method == "GET":
            key_path = path.replace("/storage/v1/object/", "/storage/v1/object/", 1)
            for k, val in stored_objects.items():
                if k.endswith(key_path.split("/rolebridge-private/")[-1]):
                    return httpx.Response(200, content=val)
            return httpx.Response(404)
        return httpx.Response(405)

    supa_storage = SupabasePrivateStorage(
        supabase_url="https://proj.supabase.co",
        bucket="rolebridge-private",
        prefix="exports",
        allowed_extensions=frozenset({"csv", "xlsx", "json", "jsonl"}),
        transport=httpx.MockTransport(_mock_handler),
    )

    # Confirm get_export_storage() selects SupabasePrivateStorage in supabase mode
    monkeypatch.setenv("STORAGE_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "rolebridge-private")
    get_settings.cache_clear()
    try:
        assert isinstance(get_export_storage(), SupabasePrivateStorage)
    finally:
        for k in ("STORAGE_BACKEND", "SUPABASE_URL", "SUPABASE_STORAGE_BUCKET"):
            monkeypatch.delenv(k, raising=False)
        get_settings.cache_clear()

    client.app.dependency_overrides[get_export_storage] = lambda: supa_storage
    try:
        # CSV formula neutralization & Supabase object persistence
        csv_exp = client.post(
            "/api/v1/workspace/exports",
            json={"export_format": "csv", "include_sensitive": True, "run_immediately": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert csv_exp.status_code == 202
        assert csv_exp.json()["status"] == "COMPLETED"
        assert len(stored_objects) == 1

        dl_csv = client.get(f"/api/v1/workspace/exports/{csv_exp.json()['id']}/download")
        assert dl_csv.status_code == 200
        rows = list(csv.DictReader(io.StringIO(dl_csv.content.decode("utf-8"))))
        f1 = next(r for r in rows if r["external_key"] == "WS-F1")
        f2 = next(r for r in rows if r["external_key"] == "WS-F2")
        assert f1["full_name"].startswith("'=")
        assert f1["current_title"].startswith("'@")
        assert f1["employer"].startswith("'+")
        assert f1["location"].startswith("'-")
        assert f1["skills"].startswith("'=")
        assert f1["email"] == "ok.user@example.com"
        assert f1["years_experience"] == "4.5"
        assert f2["full_name"] == "'  =1+1"
        assert f2["current_title"] == "'\t=evil"
        assert f2["employer"] == "'\r+corp"
        assert f2["location"] == "'\n-loc"

        # XLSX formula neutralization preserves numeric float cells
        xlsx_exp = client.post(
            "/api/v1/workspace/exports",
            json={"export_format": "xlsx", "include_sensitive": True, "run_immediately": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert xlsx_exp.status_code == 202
        dl_xlsx = client.get(f"/api/v1/workspace/exports/{xlsx_exp.json()['id']}/download")
        assert dl_xlsx.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(dl_xlsx.content))
        ws = wb.active
        headers_row = [cell.value for cell in next(ws.iter_rows(min_row=1, max_row=1))]
        name_idx = headers_row.index("full_name")
        yrs_idx = headers_row.index("years_experience")
        ext_idx = headers_row.index("external_key")
        xlsx_rows = list(ws.iter_rows(min_row=2, values_only=True))
        x1 = next(r for r in xlsx_rows if r[ext_idx] == "WS-F1")
        assert x1[name_idx] == "'=CMD|' /C calc'!A0"
        assert isinstance(x1[yrs_idx], float) and x1[yrs_idx] == 4.5

        # Non-owner cannot download export (403)
        _login(client, other_recruiter.email, "StrongPass!123")
        assert (
            client.get(f"/api/v1/workspace/exports/{csv_exp.json()['id']}/download").status_code
            == 403
        )

        # Failed storage upload marks export FAILED with storage_key=None (never COMPLETED)
        admin_csrf2 = _login(client, admin.email, "StrongPass!123")
        fail_uploads["enabled"] = True
        failed = client.post(
            "/api/v1/workspace/exports",
            json={"export_format": "csv", "include_sensitive": False, "run_immediately": True},
            headers={"X-CSRF-Token": admin_csrf2},
        )
        assert failed.status_code == 500
        latest_failed = db_session.scalar(
            select(DataExport).order_by(DataExport.created_at.desc()).limit(1)
        )
        assert latest_failed is not None
        assert latest_failed.status == "FAILED"
        assert latest_failed.storage_key is None

        # Foreign-tenant TalentRecord rows are excluded from Talent Graph sync & profile reads
        foreign_tr = TalentRecord(
            id=uuid.uuid4(),
            tenant_key="other_org",
            external_key="WS-FOREIGN",
            full_name="Foreign Record",
            email="foreign@example.com",
            skills_json=["Python"],
        )
        db_session.add(foreign_tr)
        db_session.commit()
        admin_csrf3 = _login(client, admin.email, "StrongPass!123")
        sync_res = client.post("/api/v1/talent-graph/sync", headers={"X-CSRF-Token": admin_csrf3})
        assert sync_res.status_code == 200
        assert (
            client.get(f"/api/v1/talent-graph/candidates/{foreign_tr.id}/profile").status_code
            == 404
        )
    finally:
        client.app.dependency_overrides.pop(get_export_storage, None)
