import io
import uuid
from pathlib import Path

import docx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.credentials import CandidateCredential, CredentialVerificationEvent
from app.models.identity import RoleName
from app.models.talent_graph import TalentGraphEdge
from app.modules.background_jobs.worker import process_one_job
from app.modules.extraction.extractor import ExtractionFailure, extract_pdf_bytes
from app.modules.extraction.ocr import OcrPageResult
from app.modules.profiles.extractor import extract_structured_profile
from tests.conftest import create_user_with_role

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_MIME = "application/pdf"


def _make_docx(lines: list[str]) -> bytes:
    doc = docx.Document()
    for ln in lines:
        doc.add_paragraph(ln)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_encrypted_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret")
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _login_user(client: TestClient, db_session: Session, email: str, role: RoleName) -> str:
    password = "StrongPassword123!"
    create_user_with_role(db_session, email=email, password=password, role_name=role)
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


def test_pdf_ocr_fallback_encrypted_and_empty_handling() -> None:
    with pytest.raises(ExtractionFailure) as empty_exc:
        extract_pdf_bytes(b"")
    assert empty_exc.value.error_code == "EMPTY_DOCUMENT"

    with pytest.raises(ExtractionFailure) as enc_exc:
        extract_pdf_bytes(_make_encrypted_pdf())
    assert enc_exc.value.error_code == "ENCRYPTED_DOCUMENT"

    blank = _make_blank_pdf()
    with pytest.raises(ExtractionFailure) as no_ocr_exc:
        extract_pdf_bytes(blank)
    assert no_ocr_exc.value.error_code == "NO_EXTRACTABLE_TEXT"
    assert "OCR_REQUIRED" in no_ocr_exc.value.quality_flags

    class _FakeOcr:
        provider_name = "fake_ocr"
        provider_version = "1.0"

        def is_available(self) -> bool:
            return True

        def extract_pdf_pages(self, raw_bytes: bytes) -> list[OcrPageResult]:
            return [
                OcrPageResult(
                    page_number=1,
                    text="Skills\nPython, PostgreSQL",
                    confidence=0.65,
                )
            ]

    ocr_out = extract_pdf_bytes(blank, ocr_provider=_FakeOcr())
    assert ocr_out.extraction_method == "ocr"
    assert "OCR_FALLBACK" in ocr_out.quality_flags
    assert "LOW_CONFIDENCE" in ocr_out.quality_flags
    assert ocr_out.blocks[0].extraction_method == "ocr"
    assert ocr_out.blocks[0].section_hint == "skills"


def test_profile_extractor_flags_contradictions_duplicates_and_missing_fields() -> None:
    blocks = [
        (
            str(uuid.uuid4()),
            "\n".join(
                [
                    "Work Experience",
                    "Backend Engineer | Acme Corp | 2024 - 2020",
                    "Software Developer",
                    "Certifications",
                    "AWS Certified Developer | Amazon Web Services | 2023",
                    "AWS Certified Developer | Amazon Web Services | 2023",
                ]
            ),
        )
    ]
    res = extract_structured_profile(blocks, taxonomy_names=[], taxonomy_aliases={})
    assert "CONTRADICTORY_INFORMATION" in res.quality_flags
    assert "MISSING_FIELDS" in res.quality_flags
    assert "LOW_CONFIDENCE_ITEMS" in res.quality_flags
    exp_bad = res.entries[0]
    assert "CONTRADICTORY_DATES" in exp_bad.quality_flags
    assert exp_bad.review_status == "UNCERTAIN"
    assert exp_bad.confidence < 0.75


def test_end_to_end_document_to_verified_credential_and_privacy_lifecycle(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "cred_store"))
    get_settings.cache_clear()

    tag = uuid.uuid4().hex[:6]
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"cand.cred.{tag}@example.com",
            "password": "StrongPassword123!",
            "full_name": "Elena Credentials",
        },
    )
    assert reg.status_code == 201
    cand_csrf = reg.json()["csrf_token"]
    cand_id = reg.json()["user"]["candidate_id"]

    doc_bytes = _make_docx(
        [
            "Skills",
            "Python, PostgreSQL, FastAPI",
            "Education",
            "B.S. Computer Science | State Tech University | 2016 - 2020",
            "Certifications",
            "AWS Certified Developer | Amazon Web Services | ID: AWS-9981 | 2024 - 2029",
        ]
    )
    up = client.post(
        "/api/v1/resumes",
        files={"file": ("elena_resume.docx", doc_bytes, DOCX_MIME)},
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert up.status_code == 201
    rid = up.json()["id"]

    # Async extraction job enqueue + worker execution
    q_resp = client.post(
        f"/api/v1/resumes/{rid}/extract-async",
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert q_resp.status_code == 202
    assert "job_id" in q_resp.json()

    processed = process_one_job(db_session, worker_id="test-worker")
    assert processed is True
    from app.models.background_jobs import BackgroundJob

    job_row = db_session.get(BackgroundJob, uuid.UUID(q_resp.json()["job_id"]))
    assert job_row is not None
    assert job_row.job_type == "resume.extract_and_index"
    assert job_row.status == "SUCCEEDED", job_row.last_error

    # Credentials are created automatically in unverified state (never auto-verified)
    creds_resp = client.get("/api/v1/credentials/me")
    assert creds_resp.status_code == 200
    creds = creds_resp.json()
    assert len(creds) >= 2
    assert all(c["status"] != "verified" for c in creds)

    aws_cred = next(c for c in creds if "AWS" in c["title"])
    assert aws_cred["credential_identifier"] == "AWS-9981"
    assert aws_cred["status"] == "evidence_received"

    # Candidate cannot self-verify
    self_dec = client.post(
        f"/api/v1/credentials/{aws_cred['id']}/decision",
        json={
            "new_status": "verified",
            "verification_method": "manual_review",
            "rationale": "Trying to self verify my own certificate.",
            "expected_review_version": aws_cred["review_version"],
        },
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert self_dec.status_code == 403

    # Reviewer cannot verify before consent is recorded
    rev_csrf = _login_user(client, db_session, f"rev.cred.{tag}@example.com", RoleName.REVIEWER)
    no_consent = client.post(
        f"/api/v1/credentials/{aws_cred['id']}/decision",
        json={
            "new_status": "verified",
            "verification_method": "document_inspection",
            "issuer_reference": "https://aws.amazon.com/verification/AWS-9981",
            "rationale": "Checked certificate snippet against issuer details.",
            "expected_review_version": aws_cred["review_version"],
        },
        headers={"X-CSRF-Token": rev_csrf},
    )
    assert no_consent.status_code == 409
    assert no_consent.json()["error"]["code"] == "CONSENT_REQUIRED"

    # External issuer provider reports unavailable honestly
    ext_chk = client.post(
        f"/api/v1/credentials/{aws_cred['id']}/external-check",
        headers={"X-CSRF-Token": rev_csrf},
    )
    assert ext_chk.status_code == 200
    assert ext_chk.json()["available"] is False
    assert ext_chk.json()["status"] == "PROVIDER_UNAVAILABLE"

    # Search before verification does not treat unverified credentials as verified
    pre_search = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Python PostgreSQL FastAPI", "mode": "reranked"},
        headers={"X-CSRF-Token": rev_csrf},
    )
    assert pre_search.status_code == 200
    pre_row = next(r for r in pre_search.json()["results"] if r["candidate_id"] == cand_id)
    assert "VERIFIED_CREDENTIALS" not in pre_row["provenance_summary"]

    # Record candidate consent (logged back in as candidate)
    cand_login = client.post(
        "/api/v1/auth/login",
        json={"email": f"cand.cred.{tag}@example.com", "password": "StrongPassword123!"},
    )
    cand_csrf2 = cand_login.json()["csrf_token"]
    ev_resp = client.post(
        f"/api/v1/credentials/{aws_cred['id']}/evidence",
        json={"consent_recorded": True, "note": "Candidate consents to verification."},
        headers={"X-CSRF-Token": cand_csrf2},
    )
    assert ev_resp.status_code == 200
    assert ev_resp.json()["consent_recorded"] is True
    ver_num = ev_resp.json()["review_version"]

    # Reviewer verifies with stale version -> 409
    rev_login = client.post(
        "/api/v1/auth/login",
        json={"email": f"rev.cred.{tag}@example.com", "password": "StrongPassword123!"},
    )
    rev_csrf2 = rev_login.json()["csrf_token"]
    stale = client.post(
        f"/api/v1/credentials/{aws_cred['id']}/decision",
        json={
            "new_status": "verified",
            "verification_method": "document_inspection",
            "issuer_reference": "https://aws.amazon.com/verification/AWS-9981",
            "rationale": "Verified certificate evidence and ID.",
            "expected_review_version": 1,
        },
        headers={"X-CSRF-Token": rev_csrf2},
    )
    assert stale.status_code == 409

    # Valid verification decision
    ok_dec = client.post(
        f"/api/v1/credentials/{aws_cred['id']}/decision",
        json={
            "new_status": "verified",
            "verification_method": "document_inspection",
            "issuer_reference": "https://aws.amazon.com/verification/AWS-9981",
            "rationale": "Verified certificate evidence and ID AWS-9981.",
            "expected_review_version": ver_num,
        },
        headers={"X-CSRF-Token": rev_csrf2},
    )
    assert ok_dec.status_code == 200
    assert ok_dec.json()["status"] == "verified"

    # Search now surfaces VERIFIED_CREDENTIALS: 1 and TalentGraph edge is VERIFIED
    post_search = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Python PostgreSQL FastAPI", "mode": "reranked"},
        headers={"X-CSRF-Token": rev_csrf2},
    )
    post_row = next(r for r in post_search.json()["results"] if r["candidate_id"] == cand_id)
    assert post_row["provenance_summary"].get("VERIFIED_CREDENTIALS") == 1

    graph_edge = db_session.scalar(
        select(TalentGraphEdge).where(TalentGraphEdge.source_record_id == uuid.UUID(aws_cred["id"]))
    )
    assert graph_edge is not None
    assert graph_edge.provenance_status == "VERIFIED"

    # Candidate requests re-verification / disputes -> resets to under_review
    cand_login2 = client.post(
        "/api/v1/auth/login",
        json={"email": f"cand.cred.{tag}@example.com", "password": "StrongPassword123!"},
    )
    cand_csrf3 = cand_login2.json()["csrf_token"]
    disp = client.post(
        f"/api/v1/credentials/{aws_cred['id']}/dispute",
        json={
            "action": "REVERIFICATION_REQUESTED",
            "rationale": "Renewed credential with updated expiry date.",
            "expected_review_version": ok_dec.json()["review_version"],
        },
        headers={"X-CSRF-Token": cand_csrf3},
    )
    assert disp.status_code == 200
    assert disp.json()["status"] == "under_review"

    # Privacy export includes credentials
    exp = client.get("/api/v1/privacy/export")
    assert exp.status_code == 200
    assert len(exp.json()["credentials"]) >= 2

    # Resume deletion redacts snippet while preserving verification history
    del_resp = client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": cand_csrf3})
    assert del_resp.status_code == 204
    db_session.expire_all()
    cred_after_del = db_session.get(CandidateCredential, uuid.UUID(aws_cred["id"]))
    assert cred_after_del is not None
    assert cred_after_del.evidence_purged is True
    assert cred_after_del.source_snippet is None
    events = db_session.scalars(
        select(CredentialVerificationEvent).where(
            CredentialVerificationEvent.credential_id == uuid.UUID(aws_cred["id"])
        )
    ).all()
    assert any(e.action == "EVIDENCE_PURGED" for e in events)


def test_credential_tenant_isolation_expired_and_rejected_states(
    client: TestClient,
    db_session: Session,
) -> None:
    tag = uuid.uuid4().hex[:6]
    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"candA.{tag}@example.com",
            "password": "StrongPassword123!",
            "full_name": "Candidate A",
        },
    )
    assert reg_a.status_code == 201
    csrf_a = reg_a.json()["csrf_token"]
    cid_a = reg_a.json()["user"]["candidate_id"]

    # Expired credential cannot be marked verified
    exp_create = client.post(
        f"/api/v1/credentials/candidates/{cid_a}",
        json={
            "credential_type": "license",
            "title": "Expired Engineering License",
            "issuer": "State Board",
            "credential_identifier": "LIC-2018-01",
            "issue_date_text": "2018-01-01",
            "expiry_date_text": "2020-01-01",
            "source_snippet": "State Board License LIC-2018-01",
            "consent_recorded": True,
        },
        headers={"X-CSRF-Token": csrf_a},
    )
    assert exp_create.status_code == 201
    exp_cred = exp_create.json()
    assert exp_cred["status"] == "expired"
    assert "EXPIRED_DATE" in exp_cred["flags_json"]

    # Active credential for cross-tenant & rejection checks
    act_create = client.post(
        f"/api/v1/credentials/candidates/{cid_a}",
        json={
            "credential_type": "certification",
            "title": "CNCF Certified Kubernetes Admin",
            "issuer": "CNCF",
            "credential_identifier": "LF-8821",
            "issue_date_text": "2024-01-01",
            "expiry_date_text": "2028-01-01",
            "source_snippet": "CNCF CKA LF-8821",
            "consent_recorded": True,
        },
        headers={"X-CSRF-Token": csrf_a},
    )
    assert act_create.status_code == 201
    act_cred = act_create.json()

    # Candidate B cannot read, attach evidence, or dispute Candidate A's credentials
    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"candB.{tag}@example.com",
            "password": "StrongPassword123!",
            "full_name": "Candidate B",
        },
    )
    assert reg_b.status_code == 201
    csrf_b = reg_b.json()["csrf_token"]

    assert client.get(f"/api/v1/credentials/candidates/{cid_a}").status_code == 403
    assert client.get(f"/api/v1/credentials/{act_cred['id']}").status_code == 403
    assert (
        client.post(
            f"/api/v1/credentials/{act_cred['id']}/evidence",
            json={"note": "Unauthorized attach attempt"},
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/credentials/{act_cred['id']}/dispute",
            json={
                "action": "DISPUTED",
                "rationale": "Unauthorized dispute attempt",
                "expected_review_version": act_cred["review_version"],
            },
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 403
    )

    # Reviewer cannot mark expired credential as verified; can mark active unable_to_verify
    rev_csrf = _login_user(client, db_session, f"rev.iso.{tag}@example.com", RoleName.REVIEWER)
    exp_verify = client.post(
        f"/api/v1/credentials/{exp_cred['id']}/decision",
        json={
            "new_status": "verified",
            "verification_method": "document_inspection",
            "rationale": "Attempting to verify expired license.",
            "expected_review_version": exp_cred["review_version"],
        },
        headers={"X-CSRF-Token": rev_csrf},
    )
    assert exp_verify.status_code == 409
    assert exp_verify.json()["error"]["code"] == "CREDENTIAL_EXPIRED"

    utv = client.post(
        f"/api/v1/credentials/{act_cred['id']}/decision",
        json={
            "new_status": "unable_to_verify",
            "verification_method": "manual_review",
            "rationale": "Issuer portal unavailable; unable to verify LF-8821.",
            "expected_review_version": act_cred["review_version"],
        },
        headers={"X-CSRF-Token": rev_csrf},
    )
    assert utv.status_code == 200
    assert utv.json()["status"] == "unable_to_verify"
    edge = db_session.scalar(
        select(TalentGraphEdge).where(TalentGraphEdge.source_record_id == uuid.UUID(act_cred["id"]))
    )
    assert edge is None
