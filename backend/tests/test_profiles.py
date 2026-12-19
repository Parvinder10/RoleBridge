import io
import uuid
from pathlib import Path

import docx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.identity import RoleName
from app.models.profiles import (
    CandidateProfileEntry,
    CandidateSkill,
    ProfileExtraction,
    ProfileFieldCorrection,
)
from scripts.import_onet import import_onet_tsv
from tests.conftest import create_user_with_role

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_structured_resume_docx(lines: list[str]) -> bytes:
    doc = docx.Document()
    for ln in lines:
        doc.add_paragraph(ln)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _register(client: TestClient, email: str, full_name: str) -> tuple[str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": full_name},
    )
    assert reg.status_code == 201
    data = reg.json()
    return data["csrf_token"], data["user"]["candidate_id"]


def test_structured_profile_extraction_normalization_correction_and_delete(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "prof_store"))
    get_settings.cache_clear()

    # Seed O*NET taxonomy so skill_taxonomy_id links resolve
    sample_tsv = Path(__file__).resolve().parent.parent / "data" / "onet_v29_sample.tsv"
    import_onet_tsv(db_session, sample_tsv)

    csrf, cid = _register(client, "prof.one@example.com", "Profile One")

    resume_bytes = make_structured_resume_docx(
        [
            "Skills",
            "Python, postgres, k8s, TypeScript, Python",
            "Work Experience",
            "Backend Engineer | Acme Corp | Jan 2021 - Present",
            "Junior Developer | Beta Labs",
            "Education",
            "B.S. Computer Science | State University | 2016 - 2020",
            "Projects",
            "RoleBridge | Evidence-linked recruitment platform",
            "Certifications",
            "AWS Certified Developer | Amazon Web Services | 2023",
            "References",
            "References available upon request",
        ]
    )

    up = client.post(
        "/api/v1/resumes",
        files={"file": ("structured.docx", resume_bytes, DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert up.status_code == 201
    rid = up.json()["id"]

    # Attempting profile extraction before text extraction returns 409 TEXT_EXTRACTION_REQUIRED
    pre_ext = client.post(f"/api/v1/resumes/{rid}/profile/extract", headers={"X-CSRF-Token": csrf})
    assert pre_ext.status_code == 409
    assert pre_ext.json()["error"]["code"] == "TEXT_EXTRACTION_REQUIRED"

    # Extract resume text first
    assert (
        client.post(f"/api/v1/resumes/{rid}/extract", headers={"X-CSRF-Token": csrf}).status_code
        == 200
    )

    # Extract structured profile
    p_ext1 = client.post(f"/api/v1/resumes/{rid}/profile/extract", headers={"X-CSRF-Token": csrf})
    assert p_ext1.status_code == 200
    assert p_ext1.json()["profile_version"] == 1
    assert p_ext1.json()["items_extracted"] >= 8

    # Idempotent re-run without force=true returns v1
    p_idem = client.post(f"/api/v1/resumes/{rid}/profile/extract", headers={"X-CSRF-Token": csrf})
    assert p_idem.status_code == 200
    assert p_idem.json()["profile_version"] == 1

    # Force refresh creates v2
    p_ext2 = client.post(
        f"/api/v1/resumes/{rid}/profile/extract?force=true", headers={"X-CSRF-Token": csrf}
    )
    assert p_ext2.status_code == 200
    assert p_ext2.json()["profile_version"] == 2

    # Inspect structured profile
    prof = client.get("/api/v1/profiles/me").json()
    assert prof["candidate_id"] == cid

    skill_names = [s["normalized_name"] for s in prof["skills"]]
    # Deduplicated Python, normalized postgres -> PostgreSQL, k8s -> Kubernetes
    assert skill_names.count("Python") == 1
    assert "PostgreSQL" in skill_names
    assert "Kubernetes" in skill_names
    assert "TypeScript" in skill_names

    pg_skill = next(s for s in prof["skills"] if s["normalized_name"] == "PostgreSQL")
    assert pg_skill["original_text"] == "postgres"
    assert pg_skill["evidence_type"] == "NORMALIZED"
    assert pg_skill["skill_taxonomy_id"] is not None

    # Experience: entry with dates is EXTRACTED; entry missing dates is UNCERTAIN with None dates
    assert len(prof["experience"]) == 2
    acme = next(e for e in prof["experience"] if e["organization"] == "Acme Corp")
    assert acme["start_date_text"] == "Jan 2021"
    assert acme["end_date_text"] == "Present"
    assert acme["review_status"] == "EXTRACTED"

    beta = next(e for e in prof["experience"] if e["organization"] == "Beta Labs")
    assert beta["start_date_text"] is None
    assert beta["end_date_text"] is None
    assert beta["review_status"] == "UNCERTAIN"

    # Education, Projects, Certifications extracted; References ignored
    assert len(prof["education"]) == 1
    assert prof["education"][0]["title"] == "B.S. Computer Science"
    assert len(prof["projects"]) == 1
    assert prof["projects"][0]["title"] == "RoleBridge"
    assert len(prof["certifications"]) == 1
    assert "AWS Certified Developer" in prof["certifications"][0]["title"]

    # Evidence inspection & candidate correction preserving original source_snippet
    ev = client.get(f"/api/v1/profiles/items/entry/{beta['id']}/evidence").json()
    assert "Beta Labs" in ev["source_snippet"]
    assert ev["correction_history"] == []

    corr = client.post(
        f"/api/v1/profiles/entries/{beta['id']}/correct",
        json={
            "action": "CORRECTED",
            "title": "Junior Backend Developer",
            "start_date_text": "2019",
            "end_date_text": "2020",
            "reason": "Added missing employment dates",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert corr.status_code == 200
    assert corr.json()["review_status"] == "CORRECTED"
    assert corr.json()["title"] == "Junior Backend Developer"
    assert "Beta Labs" in corr.json()["source_snippet"]

    ev_after = client.get(f"/api/v1/profiles/items/entry/{beta['id']}/evidence").json()
    assert len(ev_after["correction_history"]) == 1
    assert ev_after["correction_history"][0]["previous_values"]["start_date_text"] is None

    # Confirm skill
    sk_conf = client.post(
        f"/api/v1/profiles/skills/{pg_skill['id']}/correct",
        json={"action": "CONFIRMED"},
        headers={"X-CSRF-Token": csrf},
    )
    assert sk_conf.status_code == 200
    assert sk_conf.json()["review_status"] == "CONFIRMED"

    # Delete resume -> purges all profile extraction, skill, entry, and correction PII
    assert (
        client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": csrf}).status_code == 204
    )
    cid_uuid = uuid.UUID(cid)
    assert (
        db_session.scalars(
            select(ProfileExtraction).where(ProfileExtraction.candidate_id == cid_uuid)
        ).all()
        == []
    )
    assert (
        db_session.scalars(
            select(CandidateSkill).where(CandidateSkill.candidate_id == cid_uuid)
        ).all()
        == []
    )
    assert (
        db_session.scalars(
            select(CandidateProfileEntry).where(CandidateProfileEntry.candidate_id == cid_uuid)
        ).all()
        == []
    )
    assert (
        db_session.scalars(
            select(ProfileFieldCorrection).where(ProfileFieldCorrection.candidate_id == cid_uuid)
        ).all()
        == []
    )

    monkeypatch.undo()
    get_settings.cache_clear()


def test_profile_rbac_and_cross_candidate_isolation(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "prof_rbac"))
    get_settings.cache_clear()

    csrf_a, cid_a = _register(client, "prof.a@example.com", "Prof A")
    up_a = client.post(
        "/api/v1/resumes",
        files={"file": ("a.docx", make_structured_resume_docx(["Skills", "Python"]), DOCX_MIME)},
        headers={"X-CSRF-Token": csrf_a},
    )
    rid_a = up_a.json()["id"]
    client.post(f"/api/v1/resumes/{rid_a}/extract", headers={"X-CSRF-Token": csrf_a})
    client.post(f"/api/v1/resumes/{rid_a}/profile/extract", headers={"X-CSRF-Token": csrf_a})
    skill_a_id = client.get("/api/v1/profiles/me").json()["skills"][0]["id"]

    # Candidate B cannot view A's profile, evidence, or correct A's skill
    csrf_b, _ = _register(client, "prof.b@example.com", "Prof B")
    assert client.get(f"/api/v1/profiles/{cid_a}").status_code == 403
    assert client.get(f"/api/v1/profiles/items/skill/{skill_a_id}/evidence").status_code == 403
    assert (
        client.post(
            f"/api/v1/profiles/skills/{skill_a_id}/correct",
            json={"action": "CONFIRMED"},
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 403
    )

    # Recruiter can read A's profile and evidence, but cannot submit candidate corrections
    create_user_with_role(
        db_session,
        email="prof.rec@example.com",
        password="RecruiterPassword123!",
        role_name=RoleName.RECRUITER,
    )
    rec_csrf = client.post(
        "/api/v1/auth/login",
        json={"email": "prof.rec@example.com", "password": "RecruiterPassword123!"},
    ).json()["csrf_token"]
    assert client.get(f"/api/v1/profiles/{cid_a}").status_code == 200
    assert client.get(f"/api/v1/profiles/items/skill/{skill_a_id}/evidence").status_code == 200
    assert (
        client.post(
            f"/api/v1/profiles/skills/{skill_a_id}/correct",
            json={"action": "CONFIRMED"},
            headers={"X-CSRF-Token": rec_csrf},
        ).status_code
        == 403
    )

    monkeypatch.undo()
    get_settings.cache_clear()
