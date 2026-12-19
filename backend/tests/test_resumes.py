import io
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.storage import LocalPrivateStorage, StorageError
from app.models.audit import AuditEvent
from app.models.resumes import Resume
from app.modules.resumes.service import get_resume_storage

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_valid_pdf(body_text: str = "Resume Content") -> bytes:
    return (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Count 1 >>\nendobj\n"
        b"% " + body_text.encode("utf-8") + b"\n"
        b"%%EOF\n"
    )


def make_valid_docx(text: str = "Candidate Resume") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    return buf.getvalue()


def _register_and_login(client: TestClient, email: str, full_name: str) -> str:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": full_name},
    )
    assert reg.status_code == 201
    return reg.json()["csrf_token"]


def test_valid_pdf_and_docx_upload_activate_delete_and_audit(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage_dir = tmp_path / "private_resumes"
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(storage_dir))
    get_settings.cache_clear()

    csrf = _register_and_login(client, "cand.upload@example.com", "Candidate One")

    # 1. Valid PDF upload (auto-activated as first resume)
    pdf_resp = client.post(
        "/api/v1/resumes",
        files={"file": ("../evil/my_resume.pdf", make_valid_pdf("PDF1"), PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert pdf_resp.status_code == 201
    pdf_data = pdf_resp.json()
    assert pdf_data["original_filename"] == "my_resume.pdf"
    assert pdf_data["detected_file_type"] == "pdf"
    assert pdf_data["status"] == "VALIDATED"
    assert pdf_data["is_active"] is True
    assert "storage_key" not in pdf_data

    # 2. Valid DOCX upload (second resume, not active yet)
    docx_resp = client.post(
        "/api/v1/resumes",
        files={"file": ("cv_v2.docx", make_valid_docx("DOCX2"), DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert docx_resp.status_code == 201
    docx_data = docx_resp.json()
    assert docx_data["detected_file_type"] == "docx"
    assert docx_data["is_active"] is False

    # Verify private storage files exist on disk under opaque UUID names
    stored_files = list(storage_dir.iterdir())
    assert len(stored_files) == 2

    # 3. List resumes
    listed = client.get("/api/v1/resumes")
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    # 4. Activate DOCX resume
    act = client.post(
        f"/api/v1/resumes/{docx_data['id']}/activate",
        headers={"X-CSRF-Token": csrf},
    )
    assert act.status_code == 200
    assert act.json()["is_active"] is True

    # 5. Delete PDF resume safely and verify idempotent repeated delete
    del1 = client.delete(
        f"/api/v1/resumes/{pdf_data['id']}",
        headers={"X-CSRF-Token": csrf},
    )
    assert del1.status_code == 204
    assert len(list(storage_dir.iterdir())) == 1

    del2 = client.delete(
        f"/api/v1/resumes/{pdf_data['id']}",
        headers={"X-CSRF-Token": csrf},
    )
    assert del2.status_code == 204

    # 6. Verify audit events recorded without storage paths
    actions = set(
        db_session.scalars(
            select(AuditEvent.action).where(
                AuditEvent.action.in_(
                    [
                        "RESUME_UPLOAD_ATTEMPTED",
                        "RESUME_UPLOAD_ACCEPTED",
                        "ACTIVE_RESUME_CHANGED",
                        "RESUME_DELETED",
                    ]
                )
            )
        ).all()
    )
    assert actions == {
        "RESUME_UPLOAD_ATTEMPTED",
        "RESUME_UPLOAD_ACCEPTED",
        "ACTIVE_RESUME_CHANGED",
        "RESUME_DELETED",
    }


def test_validation_rejections_and_limits(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "private_val"))
    monkeypatch.setenv("RESUME_MAX_BYTES", "2048")
    monkeypatch.setenv("RESUME_MAX_ACTIVE_PER_CANDIDATE", "2")
    get_settings.cache_clear()

    # Unauthenticated upload rejected
    unauth = client.post(
        "/api/v1/resumes",
        files={"file": ("a.pdf", make_valid_pdf(), PDF_MIME)},
    )
    assert unauth.status_code == 401

    csrf = _register_and_login(client, "cand.validate@example.com", "Candidate Validate")

    # Unsupported extension
    r_ext = client.post(
        "/api/v1/resumes",
        files={"file": ("resume.txt", b"hello", "text/plain")},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_ext.status_code == 400
    assert r_ext.json()["error"]["code"] == "UNSUPPORTED_FILE_EXTENSION"

    # MIME type spoofing
    r_mime = client.post(
        "/api/v1/resumes",
        files={"file": ("resume.pdf", make_valid_pdf(), "text/plain")},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_mime.status_code == 400
    assert r_mime.json()["error"]["code"] == "UNSUPPORTED_MIME_TYPE"

    # Empty file
    r_empty = client.post(
        "/api/v1/resumes",
        files={"file": ("empty.pdf", b"", PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_empty.status_code == 400
    assert r_empty.json()["error"]["code"] == "EMPTY_FILE"

    # Invalid PDF signature
    r_sig = client.post(
        "/api/v1/resumes",
        files={"file": ("fake.pdf", b"NOT A PDF FILE", PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_sig.status_code == 400
    assert r_sig.json()["error"]["code"] == "INVALID_PDF_SIGNATURE"

    # Encrypted PDF
    enc_pdf = make_valid_pdf().replace(b"%%EOF", b"/Encrypt 3 0 R\n%%EOF")
    r_enc_pdf = client.post(
        "/api/v1/resumes",
        files={"file": ("locked.pdf", enc_pdf, PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_enc_pdf.status_code == 422
    assert r_enc_pdf.json()["error"]["code"] == "ENCRYPTED_PDF_UNSUPPORTED"

    # Malformed DOCX (not a ZIP)
    r_bad_docx = client.post(
        "/api/v1/resumes",
        files={"file": ("bad.docx", b"not-a-zip", DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_bad_docx.status_code == 400
    assert r_bad_docx.json()["error"]["code"] == "INVALID_DOCX_SIGNATURE"

    # Encrypted DOCX
    enc_docx_buf = io.BytesIO()
    with zipfile.ZipFile(enc_docx_buf, "w") as zf:
        zf.writestr("EncryptionInfo", b"encrypted")
        zf.writestr("EncryptedPackage", b"encrypted")
    r_enc_docx = client.post(
        "/api/v1/resumes",
        files={"file": ("locked.docx", enc_docx_buf.getvalue(), DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_enc_docx.status_code == 422
    assert r_enc_docx.json()["error"]["code"] == "ENCRYPTED_DOCX_UNSUPPORTED"

    # Oversized upload (> 2048 bytes)
    r_big = client.post(
        "/api/v1/resumes",
        files={"file": ("big.pdf", make_valid_pdf("A" * 3000), PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_big.status_code == 413
    assert r_big.json()["error"]["code"] == "FILE_TOO_LARGE"

    # Duplicate checksum rejected
    p1 = make_valid_pdf("Unique1")
    assert (
        client.post(
            "/api/v1/resumes",
            files={"file": ("u1.pdf", p1, PDF_MIME)},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 201
    )
    r_dup = client.post(
        "/api/v1/resumes",
        files={"file": ("u1_copy.pdf", p1, PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "DUPLICATE_RESUME"

    # Max active resumes limit (2)
    assert (
        client.post(
            "/api/v1/resumes",
            files={"file": ("u2.pdf", make_valid_pdf("Unique2"), PDF_MIME)},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 201
    )
    r_max = client.post(
        "/api/v1/resumes",
        files={"file": ("u3.pdf", make_valid_pdf("Unique3"), PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_max.status_code == 409
    assert r_max.json()["error"]["code"] == "MAX_RESUMES_EXCEEDED"

    # Audit event recorded for rejected uploads
    rej_events = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "RESUME_UPLOAD_REJECTED")
    ).all()
    assert len(rej_events) >= 5

    # Reset env overrides
    monkeypatch.undo()
    get_settings.cache_clear()


def test_cross_candidate_idor_and_ownership_protection(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "private_idor"))
    get_settings.cache_clear()

    csrf_a = _register_and_login(client, "cand.a@example.com", "Candidate A")
    up_a = client.post(
        "/api/v1/resumes",
        files={"file": ("a.pdf", make_valid_pdf("A"), PDF_MIME)},
        headers={"X-CSRF-Token": csrf_a},
    )
    assert up_a.status_code == 201
    resume_a_id = up_a.json()["id"]

    # Candidate B tries to read, activate, and delete Candidate A's resume
    csrf_b = _register_and_login(client, "cand.b@example.com", "Candidate B")
    assert client.get(f"/api/v1/resumes/{resume_a_id}").status_code == 403
    assert (
        client.post(
            f"/api/v1/resumes/{resume_a_id}/activate",
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/resumes/{resume_a_id}",
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 403
    )


def test_storage_failure_and_cleanup_behavior(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
) -> None:
    class FailingSaveStorage(LocalPrivateStorage):
        def save_from_temp(self, temp_path: Path, storage_key: str) -> None:
            raise StorageError("Simulated disk failure")

    class FailingDeleteStorage(LocalPrivateStorage):
        def delete(self, storage_key: str) -> bool:
            raise StorageError("Simulated delete failure")

    csrf = _register_and_login(client, "cand.storage@example.com", "Candidate Storage")

    # Save failure must roll back DB and return 500
    client.app.dependency_overrides[get_resume_storage] = lambda: FailingSaveStorage(  # type: ignore[attr-defined]
        tmp_path / "fail_save"
    )
    fail_up = client.post(
        "/api/v1/resumes",
        files={"file": ("fail.pdf", make_valid_pdf("FailSave"), PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert fail_up.status_code == 500
    assert fail_up.json()["error"]["code"] == "STORAGE_ERROR"
    assert db_session.scalar(select(Resume).where(Resume.original_filename == "fail.pdf")) is None

    # Normal save succeeds
    real_storage = LocalPrivateStorage(tmp_path / "real_store")
    client.app.dependency_overrides[get_resume_storage] = lambda: real_storage  # type: ignore[attr-defined]
    ok_up = client.post(
        "/api/v1/resumes",
        files={"file": ("ok.pdf", make_valid_pdf("OkSave"), PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert ok_up.status_code == 201
    rid = ok_up.json()["id"]

    # Delete failure: DB marks DELETED (never stays VALIDATED), preserves storage_key for retry,
    # returns 500 STORAGE_DELETE_FAILED, and subsequent DELETE retries and succeeds.
    client.app.dependency_overrides[get_resume_storage] = lambda: FailingDeleteStorage(  # type: ignore[attr-defined]
        tmp_path / "real_store"
    )
    fail_del = client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": csrf})
    assert fail_del.status_code == 500
    assert fail_del.json()["error"]["code"] == "STORAGE_DELETE_FAILED"

    row = db_session.get(Resume, uuid.UUID(rid))
    assert row is not None
    assert row.status == "DELETED"
    assert row.storage_key is not None
    assert real_storage.exists(row.storage_key)

    # Retry with working storage finishes orphaned file cleanup
    client.app.dependency_overrides[get_resume_storage] = lambda: real_storage  # type: ignore[attr-defined]
    retry_del = client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": csrf})
    assert retry_del.status_code == 204
    db_session.refresh(row)
    assert row.storage_key is None

    client.app.dependency_overrides.pop(get_resume_storage, None)  # type: ignore[attr-defined]


def test_adversarial_docx_corrupt_pdf_and_role_boundaries(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models.identity import RoleName
    from tests.conftest import create_user_with_role

    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "private_adv"))
    get_settings.cache_clear()

    csrf = _register_and_login(client, "cand.adv@example.com", "Candidate Adv")

    # 1. DOCX with XXE / ENTITY declaration
    xxe_buf = io.BytesIO()
    with zipfile.ZipFile(xxe_buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><w:document/>',
        )
    r_xxe = client.post(
        "/api/v1/resumes",
        files={"file": ("xxe.docx", xxe_buf.getvalue(), DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_xxe.status_code == 400
    assert r_xxe.json()["error"]["code"] == "UNSAFE_DOCX_XML"

    # 2. DOCX containing VBA macros
    macro_buf = io.BytesIO()
    with zipfile.ZipFile(macro_buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("word/vbaProject.bin", b"macro-bytes")
    r_macro = client.post(
        "/api/v1/resumes",
        files={"file": ("macro.docx", macro_buf.getvalue(), DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_macro.status_code == 400
    assert r_macro.json()["error"]["code"] == "MACRO_DOCX_UNSUPPORTED"

    # 3. DOCX with zip-slip entry
    slip_buf = io.BytesIO()
    with zipfile.ZipFile(slip_buf, "w") as zf:
        zf.writestr("../evil.txt", b"escape")
    r_slip = client.post(
        "/api/v1/resumes",
        files={"file": ("slip.docx", slip_buf.getvalue(), DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_slip.status_code == 400
    assert r_slip.json()["error"]["code"] == "UNSAFE_DOCX_ARCHIVE"

    # 4. Corrupt/truncated PDF (missing %%EOF)
    r_trunc_pdf = client.post(
        "/api/v1/resumes",
        files={"file": ("trunc.pdf", b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n", PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_trunc_pdf.status_code == 400
    assert r_trunc_pdf.json()["error"]["code"] == "MALFORMED_PDF"

    # 5. Corrupt DOCX (missing word/document.xml)
    corrupt_docx = io.BytesIO()
    with zipfile.ZipFile(corrupt_docx, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
    r_trunc_docx = client.post(
        "/api/v1/resumes",
        files={"file": ("trunc.docx", corrupt_docx.getvalue(), DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_trunc_docx.status_code == 400
    assert r_trunc_docx.json()["error"]["code"] == "MALFORMED_DOCX"

    # Upload a valid resume as candidate so privileged read can be tested
    ok = client.post(
        "/api/v1/resumes",
        files={"file": ("valid.pdf", make_valid_pdf("AdvValid"), PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert ok.status_code == 201
    resume_id = ok.json()["id"]

    # 6. Recruiter cannot upload to candidate-only POST /resumes, but CAN read metadata
    create_user_with_role(
        db_session,
        email="recruiter.adv@example.com",
        password="RecruiterPassword123!",
        role_name=RoleName.RECRUITER,
    )
    rec_login = client.post(
        "/api/v1/auth/login",
        json={"email": "recruiter.adv@example.com", "password": "RecruiterPassword123!"},
    )
    rec_csrf = rec_login.json()["csrf_token"]
    assert (
        client.post(
            "/api/v1/resumes",
            files={"file": ("rec.pdf", make_valid_pdf("Rec"), PDF_MIME)},
            headers={"X-CSRF-Token": rec_csrf},
        ).status_code
        == 403
    )
    assert client.get(f"/api/v1/resumes/{resume_id}").status_code == 200

    # 7. Reviewer & Admin can read metadata
    for role, email in (
        (RoleName.REVIEWER, "rev.adv@example.com"),
        (RoleName.ADMIN, "adm.adv@example.com"),
    ):
        create_user_with_role(db_session, email=email, password="RolePassword123!", role_name=role)
        client.post("/api/v1/auth/login", json={"email": email, "password": "RolePassword123!"})
        assert client.get(f"/api/v1/resumes/{resume_id}").status_code == 200

    monkeypatch.undo()
    get_settings.cache_clear()
