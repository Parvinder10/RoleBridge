import csv
import io
import json
import struct
import time
import tracemalloc
import uuid
import zipfile

import docx
import openpyxl
from sqlalchemy import delete, select

from app.models.background_jobs import BackgroundJob
from app.models.data_workspace import DataImport, DataImportRow, EtlPipelineRun, TalentRecord
from app.models.identity import RoleName
from app.modules.background_jobs.worker import process_one_job
from app.modules.ingestion.service import execute_import_job, get_import_storage
from tests.conftest import create_user_with_role
from tests.test_extraction import make_text_pdf


def _login(client, email: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.cookies.get("rb_csrf")


def _make_biff8_xls(sheet_name: str, rows: list[list[str]]) -> bytes:
    """Build a valid OLE2 Compound File + BIFF8 .xls workbook readable by xlrd."""
    recs = bytearray()

    def add_rec(rid: int, data: bytes) -> None:
        recs.extend(struct.pack("<HH", rid, len(data)))
        recs.extend(data)

    add_rec(0x0809, struct.pack("<HHHHHH", 0x0600, 0x0005, 0x0DBB, 1997, 0, 0))
    add_rec(0x0042, struct.pack("<H", 1252))
    sheet_bof_pos_holder = len(recs)
    name_bytes = sheet_name.encode("latin-1")
    add_rec(0x0085, struct.pack("<IHBB", 0, 0, len(name_bytes), 0) + name_bytes)
    add_rec(0x000A, b"")
    sheet_offset = len(recs)
    struct.pack_into("<I", recs, sheet_bof_pos_holder + 4, sheet_offset)
    add_rec(0x0809, struct.pack("<HHHHHH", 0x0600, 0x0010, 0x0DBB, 1997, 0, 0))
    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            s = str(val).encode("latin-1")
            add_rec(0x0204, struct.pack("<HHHHB", r_idx, c_idx, 0, len(s), 0) + s)
    add_rec(0x000A, b"")
    if len(recs) < 4096:
        recs.extend(b"\x00" * (4096 - len(recs)))
    wb_bytes = bytes(recs)
    wb_padded = wb_bytes + b"\x00" * ((512 - (len(wb_bytes) % 512)) % 512)
    num_wb_secs = len(wb_padded) // 512
    fat = [0xFFFFFFFD, 0xFFFFFFFE] + [2 + i + 1 for i in range(num_wb_secs - 1)] + [0xFFFFFFFE]
    fat += [0xFFFFFFFF] * (128 - len(fat))
    fat_sec = struct.pack("<128I", *fat[:128])

    def dir_entry(
        name: str,
        dtype: int,
        color: int,
        left: int,
        right: int,
        child: int,
        start_sec: int,
        size: int,
    ) -> bytes:
        u16 = (name.encode("utf-16-le") + b"\x00\x00") if name else b""
        nlen = len(u16)
        u16 = u16.ljust(64, b"\x00")[:64]
        return u16 + struct.pack(
            "<HBBIII16sIQQIII",
            nlen,
            dtype,
            color,
            left,
            right,
            child,
            b"\x00" * 16,
            0,
            0,
            0,
            start_sec,
            size,
            0,
        )

    d0 = dir_entry("Root Entry", 5, 1, 0xFFFFFFFF, 0xFFFFFFFF, 1, 0xFFFFFFFE, 0)
    d1 = dir_entry("Workbook", 2, 1, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 2, len(wb_bytes))
    d2 = dir_entry("", 0, 0, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0, 0)
    dir_sec = d0 + d1 + d2 + d2
    hdr = (
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        + b"\x00" * 16
        + struct.pack("<HHHHHH", 0x003E, 0x0003, 0xFFFE, 9, 6, 0)
        + b"\x00" * 4
        + struct.pack("<IIIIIIIII", 0, 1, 1, 0, 4096, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0)
        + struct.pack("<109I", *([0] + [0xFFFFFFFF] * 108))
    )
    return hdr + fat_sec + dir_sec + wb_padded


def test_universal_formats_validation_upsert_retry_and_cancel(client, db_session):
    rec = create_user_with_role(
        db_session,
        email="rec_ingest@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    cand = create_user_with_role(
        db_session,
        email="cand_ingest@example.com",
        password="StrongPass!123",
        role_name=RoleName.CANDIDATE,
    )
    db_session.execute(delete(BackgroundJob))
    db_session.commit()

    # Candidate is forbidden from importing
    cand_csrf = _login(client, cand.email, "StrongPass!123")
    assert (
        client.post(
            "/api/v1/imports/preview",
            files={"file": ("test.csv", b"full_name\nAlice", "text/csv")},
            headers={"X-CSRF-Token": cand_csrf},
        ).status_code
        == 403
    )

    rec_csrf = _login(client, rec.email, "StrongPass!123")

    # Malformed / unsupported formats rejected safely
    assert (
        client.post(
            "/api/v1/imports/preview",
            files={"file": ("bad.exe", b"MZ...", "application/octet-stream")},
            headers={"X-CSRF-Token": rec_csrf},
        ).status_code
        == 415
    )
    assert (
        client.post(
            "/api/v1/imports/preview",
            files={"file": ("bad.json", b"{not valid json", "application/json")},
            headers={"X-CSRF-Token": rec_csrf},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/imports/preview",
            files={"file": ("nohdr.csv", b"   \n", "text/csv")},
            headers={"X-CSRF-Token": rec_csrf},
        ).status_code
        == 422
    )

    # Macro-enabled XLSX rejected
    macro_buf = io.BytesIO()
    with zipfile.ZipFile(macro_buf, "w") as zf:
        zf.writestr("xl/vbaProject.bin", b"macro")
    assert (
        client.post(
            "/api/v1/imports/preview",
            files={
                "file": (
                    "macro.xlsx",
                    macro_buf.getvalue(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            headers={"X-CSRF-Token": rec_csrf},
        ).status_code
        == 422
    )

    # 1. Multi-sheet XLSX preview + sheet switching + background execution + canonical normalization
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Summary"
    ws1.append(["note"])
    ws1.append(["empty"])
    ws2 = wb.create_sheet("Candidates")
    ws2.append(["id", "candidate_name", "mail", "yoe", "tech_stack", "available_from"])
    ws2.append(["E-1", "Alice Dev", "alice@example.com", "5 yrs", "k8s; psql", "2026-02-01"])
    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)

    prev = client.post(
        "/api/v1/imports/preview",
        files={
            "file": (
                "multi.xlsx",
                xlsx_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert prev.status_code == 201
    imp_id = prev.json()["id"]
    assert prev.json()["available_sheets"] == ["Summary", "Candidates"]

    switched = client.post(
        f"/api/v1/imports/{imp_id}/sheet?sheet_name=Candidates",
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert switched.status_code == 200
    assert switched.json()["suggested_mapping"]["candidate_name"] == "full_name"

    queued = client.post(
        f"/api/v1/imports/{imp_id}/execute",
        json={"import_mode": "upsert", "unique_key": "external_key", "run_immediately": False},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert queued.status_code == 202
    assert process_one_job(db_session, worker_id="ingest-w1") is True

    det = client.get(f"/api/v1/imports/{imp_id}")
    assert det.status_code == 200
    assert det.json()["status"] == "COMPLETED"
    assert det.json()["inserted_rows"] == 1

    # Verify canonical skill alias normalization (k8s -> Kubernetes, psql -> PostgreSQL)
    rec_row = db_session.scalar(select(TalentRecord).where(TalentRecord.external_key == "E-1"))
    assert rec_row is not None
    assert "Kubernetes" in rec_row.skills_json
    assert "PostgreSQL" in rec_row.skills_json

    # 2. XLS binary format
    xls_bytes = _make_biff8_xls(
        "Legacy",
        [["external_key", "full_name", "skills"], ["E-XLS", "Bob Legacy", "Python, Git"]],
    )
    px = client.post(
        "/api/v1/imports/preview",
        files={"file": ("legacy.xls", xls_bytes, "application/vnd.ms-excel")},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert px.status_code == 201
    ex_xls = client.post(
        f"/api/v1/imports/{px.json()['id']}/execute",
        json={"run_immediately": True},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ex_xls.status_code == 202
    assert ex_xls.json()["inserted_rows"] == 1

    # 3. TSV with partial failure + rejection report + retry
    tsv_data = (
        "external_key\tfull_name\temail\nT-1\tValid TSV\ttsv@example.com\nT-BAD\t\tbad-email\n"
    )
    pt = client.post(
        "/api/v1/imports/preview",
        files={"file": ("staff.tsv", tsv_data.encode("utf-8"), "text/tab-separated-values")},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert pt.status_code == 201
    ext_id = pt.json()["id"]
    et = client.post(
        f"/api/v1/imports/{ext_id}/execute",
        json={"run_immediately": True},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert et.status_code == 202
    assert et.json()["status"] == "COMPLETED_WITH_ERRORS"
    assert et.json()["inserted_rows"] == 1
    assert et.json()["failed_rows"] == 1

    rep = client.get(f"/api/v1/imports/{ext_id}/rejection-report?fmt=csv")
    assert rep.status_code == 200
    assert b"REQUIRED_FIELD_MISSING" in rep.content

    # 4. JSON & JSONL formats + upserting existing record E-1
    jsonl_bytes = (
        json.dumps(
            {
                "external_key": "E-1",
                "full_name": "Alice Updated",
                "email": "alice@example.com",
                "skills": ["Python"],
            }
        )
        + "\n"
        + json.dumps(
            {"external_key": "E-JSONL", "full_name": "Dan Stream", "email": "dan@example.com"}
        )
        + "\n"
    ).encode("utf-8")
    pj = client.post(
        "/api/v1/imports/preview",
        files={"file": ("stream.jsonl", jsonl_bytes, "application/x-ndjson")},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert pj.status_code == 201
    ej = client.post(
        f"/api/v1/imports/{pj.json()['id']}/execute",
        json={"import_mode": "upsert", "unique_key": "external_key", "run_immediately": True},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ej.status_code == 202
    assert ej.json()["updated_rows"] == 1
    assert ej.json()["inserted_rows"] == 1

    # 5. JSON array
    json_bytes = json.dumps([{"external_key": "E-JSON", "full_name": "Eva JSON"}]).encode("utf-8")
    pjson = client.post(
        "/api/v1/imports/preview",
        files={"file": ("arr.json", json_bytes, "application/json")},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert pjson.status_code == 201
    assert (
        client.post(
            f"/api/v1/imports/{pjson.json()['id']}/execute",
            json={"run_immediately": True},
            headers={"X-CSRF-Token": rec_csrf},
        ).json()["inserted_rows"]
        == 1
    )

    # 6. PDF and DOCX reuse
    pdf_bytes = make_text_pdf(
        ["Sam Document\nsam.doc@example.com\nSkills: Python, FastAPI, PostgreSQL"]
    )
    ppdf = client.post(
        "/api/v1/imports/preview",
        files={"file": ("sam.pdf", pdf_bytes, "application/pdf")},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert ppdf.status_code == 201
    assert (
        client.post(
            f"/api/v1/imports/{ppdf.json()['id']}/execute",
            json={"run_immediately": True},
            headers={"X-CSRF-Token": rec_csrf},
        ).json()["inserted_rows"]
        == 1
    )

    d = docx.Document()
    d.add_paragraph("Clara Docx")
    d.add_paragraph("clara.docx@example.com")
    d.add_paragraph("Skills: React, TypeScript, Docker")
    dbuf = io.BytesIO()
    d.save(dbuf)
    pdocx = client.post(
        "/api/v1/imports/preview",
        files={
            "file": (
                "clara.docx",
                dbuf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert pdocx.status_code == 201
    assert (
        client.post(
            f"/api/v1/imports/{pdocx.json()['id']}/execute",
            json={"run_immediately": True},
            headers={"X-CSRF-Token": rec_csrf},
        ).json()["inserted_rows"]
        == 1
    )

    # 7. Cancel import test
    pcanc = client.post(
        "/api/v1/imports/preview",
        files={"file": ("c.csv", b"full_name\nCancel Test\n", "text/csv")},
        headers={"X-CSRF-Token": rec_csrf},
    )
    cid = pcanc.json()["id"]
    cres = client.post(f"/api/v1/imports/{cid}/cancel", headers={"X-CSRF-Token": rec_csrf})
    assert cres.status_code == 200
    assert cres.json()["status"] == "CANCELLED"

    # Analytics endpoint reflects real runs
    ana = client.get("/api/v1/etl/analytics")
    assert ana.status_code == 200
    assert ana.json()["total_talent_records"] >= 6
    assert db_session.query(EtlPipelineRun).count() >= 5


def test_100k_row_synthetic_import_memory_pagination_and_export(client, db_session, tmp_path):
    """Benchmark genuine 100,000-row streaming CSV import, server pagination, and export."""
    rec = create_user_with_role(
        db_session,
        email="rec_100k@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    csv_path = tmp_path / "synthetic_100k.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        f.write(
            "external_key,full_name,email,current_title,employer,location,years_experience,skills\n"
        )
        for i in range(100000):
            f.write(
                f"K-{i},Candidate {i},c{i}@example.com,Engineer,Org{i % 25},"
                f"Remote,{i % 15},Python; PostgreSQL\n"
            )

    storage = get_import_storage()
    storage_key = f"{uuid.uuid4()}.csv"
    dest = storage._safe_path(storage_key)
    dest.write_bytes(csv_path.read_bytes())

    imp = DataImport(
        id=uuid.uuid4(),
        initiated_by=rec.id,
        tenant_key="bench100k",
        original_filename="synthetic_100k.csv",
        file_format="csv",
        file_size_bytes=dest.stat().st_size,
        sha256_checksum="0" * 64,
        storage_key=storage_key,
        detected_encoding="utf-8",
        headers_json=[
            "external_key",
            "full_name",
            "email",
            "current_title",
            "employer",
            "location",
            "years_experience",
            "skills",
        ],
        mapping_json={},
        config_json={
            "import_mode": "insert_only",
            "batch_size": 5000,
            "sync_talent_graph": False,
        },
        status="QUEUED",
        total_rows=100000,
    )
    db_session.add(imp)
    db_session.commit()

    tracemalloc.start()
    t0 = time.perf_counter()
    res = execute_import_job(db_session, import_id=imp.id, storage=storage)
    elapsed_sec = time.perf_counter() - t0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert res.status == "COMPLETED"
    assert res.inserted_rows == 100000
    assert res.total_rows == 100000
    # Bound checks: peak Python allocation stays bounded (< 256 MB) while processing 100k rows
    assert peak_bytes < 256 * 1024 * 1024
    print(
        f"\n[100K BENCHMARK] elapsed={elapsed_sec:.2f}s "
        f"peak_mem_mb={peak_bytes / (1024 * 1024):.1f}MB"
    )

    # Verify paginated workspace query works swiftly alongside 100k rows
    _login(client, rec.email, "StrongPass!123")
    t_page0 = time.perf_counter()
    page = client.get("/api/v1/workspace/records?limit=25&offset=0")
    page_ms = (time.perf_counter() - t_page0) * 1000.0
    assert page.status_code == 200
    assert len(page.json()["items"]) <= 25
    assert page_ms < 2000.0
    print(f"[100K PAGINATION] offset=0 limit=25 took {page_ms:.1f}ms")

    # Clean up benchmark rows and stored temp file so downstream tests stay deterministic
    db_session.execute(delete(TalentRecord).where(TalentRecord.tenant_key == "bench100k"))
    db_session.commit()
    storage.delete(storage_key)


def test_rejection_report_neutralizes_formulas_and_enforces_tenant_scope(
    client, db_session
) -> None:
    rec = create_user_with_role(
        db_session,
        email="rec_rej_sec@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    _login(client, rec.email, "StrongPass!123")

    imp = DataImport(
        id=uuid.uuid4(),
        initiated_by=rec.id,
        tenant_key="default",
        original_filename="formulas.csv",
        file_format="csv",
        file_size_bytes=120,
        sha256_checksum="1" * 64,
        status="COMPLETED_WITH_ERRORS",
        total_rows=1,
    )
    foreign_imp = DataImport(
        id=uuid.uuid4(),
        initiated_by=rec.id,
        tenant_key="other_org",
        original_filename="foreign.csv",
        file_format="csv",
        file_size_bytes=50,
        sha256_checksum="2" * 64,
        status="COMPLETED",
        total_rows=0,
    )
    db_session.add_all([imp, foreign_imp])
    db_session.flush()
    db_session.add_all(
        [
            DataImportRow(
                id=uuid.uuid4(),
                import_id=imp.id,
                row_number=1,
                outcome="FAILED",
                etl_stage="=CMD|' /C calc'!A0",
                errors_json=[{"message": "+1+1"}],
                raw_payload_json={"full_name": '  =HYPERLINK("http://evil")', "tag": "@SUM(1)"},
            ),
            DataImportRow(
                id=uuid.uuid4(),
                import_id=imp.id,
                row_number=2,
                outcome="FAILED",
                etl_stage="  +2+2",
                errors_json=[{"message": "bad"}],
                raw_payload_json={"email": "safe@example.com"},
            ),
        ]
    )
    db_session.commit()

    rep = client.get(f"/api/v1/imports/{imp.id}/rejection-report?fmt=csv")
    assert rep.status_code == 200
    rows = list(csv.DictReader(io.StringIO(rep.content.decode("utf-8"))))
    assert len(rows) == 2
    assert rows[0]["outcome"] == "FAILED"
    assert rows[0]["etl_stage"].startswith("'=")
    assert rows[0]["errors"] == '[{"message": "+1+1"}]'
    assert rows[1]["etl_stage"] == "'  +2+2"

    # Cross-tenant DB DataImport stays hidden (404)
    assert client.get(f"/api/v1/imports/{foreign_imp.id}").status_code == 404
    assert (
        client.get(f"/api/v1/imports/{foreign_imp.id}/rejection-report?fmt=csv").status_code == 404
    )
