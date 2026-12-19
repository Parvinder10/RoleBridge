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
from app.models.audit import AuditEvent
from app.models.extraction import (
    ResumeEvidenceBlock,
    ResumeEvidenceCorrection,
    ResumeExtraction,
)
from app.models.identity import RoleName
from tests.conftest import create_user_with_role

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_text_pdf(pages: list[str]) -> bytes:
    """Build a valid multi-page PDF with selectable Helvetica text streams."""
    objects: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    page_refs = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objects.append(f"<< /Type /Pages /Kids [{page_refs}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    for i, text in enumerate(pages):
        page_obj_num = 4 + i * 2
        content_obj_num = page_obj_num + 1
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_obj_num} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{idx} 0 obj\n".encode())
        out.write(obj)
        out.write(b"\nendobj\n")

    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode())
    trailer = (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    )
    out.write(trailer.encode())
    return out.getvalue()


def make_blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def make_docx_with_para_and_table() -> bytes:
    doc = docx.Document()
    doc.add_paragraph("Senior Software Engineer")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Skill"
    table.cell(0, 1).text = "Years"
    table.cell(1, 0).text = "Python"
    table.cell(1, 1).text = "5"
    doc.add_paragraph("Education: B.S. Computer Science")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _register_and_login(client: TestClient, email: str, full_name: str) -> str:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": full_name},
    )
    assert reg.status_code == 201
    return reg.json()["csrf_token"]


def test_multipage_pdf_extraction_correction_idempotency_and_pii_delete(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "ext_store"))
    get_settings.cache_clear()

    csrf = _register_and_login(client, "ext.pdf@example.com", "PDF Candidate")
    pdf_bytes = make_text_pdf(["Alice Smith - Python Engineer", "Page Two Experience"])

    up = client.post(
        "/api/v1/resumes",
        files={"file": ("multi.pdf", pdf_bytes, PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert up.status_code == 201
    rid = up.json()["id"]

    # 1. Extract multi-page PDF
    ext1 = client.post(f"/api/v1/resumes/{rid}/extract", headers={"X-CSRF-Token": csrf})
    assert ext1.status_code == 200
    ext1_data = ext1.json()
    assert ext1_data["status"] == "COMPLETED"
    assert ext1_data["extraction_version"] == 1
    assert ext1_data["page_count"] == 2
    assert ext1_data["block_count"] == 2

    # 2. Idempotent repeat without force=true returns v1
    ext_idem = client.post(f"/api/v1/resumes/{rid}/extract", headers={"X-CSRF-Token": csrf})
    assert ext_idem.status_code == 200
    assert ext_idem.json()["extraction_version"] == 1

    # 3. Force re-extraction creates v2 without overwriting v1
    ext2 = client.post(f"/api/v1/resumes/{rid}/extract?force=true", headers={"X-CSRF-Token": csrf})
    assert ext2.status_code == 200
    assert ext2.json()["extraction_version"] == 2

    history = client.get(f"/api/v1/resumes/{rid}/extractions").json()
    assert [e["extraction_version"] for e in history] == [2, 1]

    # 4. Verify page-level evidence & submit correction without mutating raw_text
    ev = client.get(f"/api/v1/resumes/{rid}/evidence").json()
    assert len(ev["blocks"]) == 2
    assert ev["blocks"][0]["page_number"] == 1
    assert "Alice Smith" in ev["blocks"][0]["raw_text"]
    assert ev["blocks"][1]["page_number"] == 2
    assert "Page Two Experience" in ev["blocks"][1]["raw_text"]

    block_id = ev["blocks"][0]["id"]
    corr = client.post(
        f"/api/v1/resumes/{rid}/evidence/{block_id}/corrections",
        json={
            "corrected_text": "Alice Smith - Principal Python Engineer",
            "reason": "Clarify title",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert corr.status_code == 201

    ev_after = client.get(f"/api/v1/resumes/{rid}/evidence").json()
    assert "Alice Smith" in ev_after["blocks"][0]["raw_text"]
    assert (
        ev_after["blocks"][0]["latest_correction"]["corrected_text"]
        == "Alice Smith - Principal Python Engineer"
    )

    # 5. Delete resume -> purges extraction, evidence blocks, and corrections (PII cleanup)
    del_resp = client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": csrf})
    assert del_resp.status_code == 204

    rid_uuid = uuid.UUID(rid)
    assert (
        db_session.scalars(
            select(ResumeExtraction).where(ResumeExtraction.resume_id == rid_uuid)
        ).all()
        == []
    )
    assert (
        db_session.scalars(
            select(ResumeEvidenceBlock).where(ResumeEvidenceBlock.resume_id == rid_uuid)
        ).all()
        == []
    )
    assert (
        db_session.scalars(
            select(ResumeEvidenceCorrection).where(
                ResumeEvidenceCorrection.evidence_block_id == uuid.UUID(block_id)
            )
        ).all()
        == []
    )

    # Audit events logged without raw resume text
    events = db_session.scalars(
        select(AuditEvent).where(
            AuditEvent.action.in_(["RESUME_EXTRACTION_COMPLETED", "RESUME_EVIDENCE_CORRECTED"])
        )
    ).all()
    assert len(events) >= 2
    for e in events:
        assert "Alice Smith" not in str(e.event_metadata)


def test_docx_order_without_fake_pages_and_failure_states(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage_dir = tmp_path / "ext_docx"
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(storage_dir))
    get_settings.cache_clear()

    csrf = _register_and_login(client, "ext.docx@example.com", "DOCX Candidate")

    # 1. DOCX paragraphs + tables in order with page_number=None
    up_docx = client.post(
        "/api/v1/resumes",
        files={"file": ("order.docx", make_docx_with_para_and_table(), DOCX_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert up_docx.status_code == 201
    docx_rid = up_docx.json()["id"]

    ext_docx = client.post(f"/api/v1/resumes/{docx_rid}/extract", headers={"X-CSRF-Token": csrf})
    assert ext_docx.status_code == 200
    assert ext_docx.json()["status"] == "COMPLETED"
    assert ext_docx.json()["page_count"] is None

    ev_docx = client.get(f"/api/v1/resumes/{docx_rid}/evidence").json()
    blocks = ev_docx["blocks"]
    assert [b["block_type"] for b in blocks] == ["paragraph", "table", "paragraph"]
    assert all(b["page_number"] is None for b in blocks)
    assert "Python | 5" in blocks[1]["raw_text"]

    # 2. Empty / scanned PDF -> FAILED with NO_EXTRACTABLE_TEXT
    up_blank = client.post(
        "/api/v1/resumes",
        files={"file": ("scanned.pdf", make_blank_pdf(), PDF_MIME)},
        headers={"X-CSRF-Token": csrf},
    )
    assert up_blank.status_code == 201
    blank_rid = up_blank.json()["id"]

    ext_blank = client.post(f"/api/v1/resumes/{blank_rid}/extract", headers={"X-CSRF-Token": csrf})
    assert ext_blank.status_code == 200
    assert ext_blank.json()["status"] == "FAILED"
    assert ext_blank.json()["error_code"] == "NO_EXTRACTABLE_TEXT"

    # 3. Corrupt file in storage -> FAILED with CORRUPT_DOCUMENT (no path/stack trace leak)
    stored = list(storage_dir.glob("*.pdf"))
    for p in stored:
        if p.read_bytes() == make_blank_pdf():
            p.write_bytes(b"%PDF-1.4\ncorrupted-bytes-here")
    ext_corrupt = client.post(
        f"/api/v1/resumes/{blank_rid}/extract", headers={"X-CSRF-Token": csrf}
    )
    assert ext_corrupt.status_code == 200
    assert ext_corrupt.json()["status"] == "FAILED"
    assert ext_corrupt.json()["error_code"] == "CORRUPT_DOCUMENT"
    assert ext_corrupt.json()["extraction_version"] == 2
    assert str(storage_dir) not in str(ext_corrupt.json())


def test_extraction_rbac_and_cross_candidate_isolation(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "ext_rbac"))
    get_settings.cache_clear()

    csrf_a = _register_and_login(client, "ext.a@example.com", "Ext A")
    up_a = client.post(
        "/api/v1/resumes",
        files={"file": ("a.pdf", make_text_pdf(["Candidate A"]), PDF_MIME)},
        headers={"X-CSRF-Token": csrf_a},
    )
    rid_a = up_a.json()["id"]
    client.post(f"/api/v1/resumes/{rid_a}/extract", headers={"X-CSRF-Token": csrf_a})
    block_a_id = client.get(f"/api/v1/resumes/{rid_a}/evidence").json()["blocks"][0]["id"]

    # Cross-candidate B blocked from extract, extractions, evidence, and corrections
    csrf_b = _register_and_login(client, "ext.b@example.com", "Ext B")
    assert (
        client.post(
            f"/api/v1/resumes/{rid_a}/extract", headers={"X-CSRF-Token": csrf_b}
        ).status_code
        == 403
    )
    assert client.get(f"/api/v1/resumes/{rid_a}/extractions").status_code == 403
    assert client.get(f"/api/v1/resumes/{rid_a}/evidence").status_code == 403
    assert (
        client.post(
            f"/api/v1/resumes/{rid_a}/evidence/{block_a_id}/corrections",
            json={"corrected_text": "Tampered"},
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 403
    )

    # Reviewer can read evidence, cannot trigger extract or submit candidate corrections
    create_user_with_role(
        db_session,
        email="ext.rev@example.com",
        password="ReviewerPassword123!",
        role_name=RoleName.REVIEWER,
    )
    rev_csrf = client.post(
        "/api/v1/auth/login",
        json={"email": "ext.rev@example.com", "password": "ReviewerPassword123!"},
    ).json()["csrf_token"]
    assert client.get(f"/api/v1/resumes/{rid_a}/evidence").status_code == 200
    assert (
        client.post(
            f"/api/v1/resumes/{rid_a}/extract", headers={"X-CSRF-Token": rev_csrf}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/resumes/{rid_a}/evidence/{block_a_id}/corrections",
            json={"corrected_text": "Tampered"},
            headers={"X-CSRF-Token": rev_csrf},
        ).status_code
        == 403
    )

    monkeypatch.undo()
    get_settings.cache_clear()
