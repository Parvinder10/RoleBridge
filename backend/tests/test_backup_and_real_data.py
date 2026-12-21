import io
import json
import uuid
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import sessionmaker
from starlette.datastructures import Headers

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.main import create_app
from app.models.background_jobs import BackgroundJob
from app.models.identity import Candidate, Role, RoleName
from app.models.jobs import JobVersion, SkillTaxonomy
from app.models.profiles import CandidateSkill
from app.modules.ingestion.service import (
    execute_import_job,
    get_import_storage,
    upload_and_preview_import,
    validate_import_dataset,
)
from app.modules.profiles.service import extract_profile_from_resume
from app.modules.talent_graph.service import (
    match_candidates_to_job_version,
    sync_full_talent_graph,
)
from app.schemas.ingestion import ImportConfigIn
from scripts.db_backup import (
    assert_safe_restore_target,
    compute_sha256,
    prune_old_backups,
    redact_database_url,
    verify_backup_integrity,
)
from scripts.import_esco import import_esco_skills
from scripts.import_onet import import_onet_distribution, import_onet_tsv
from scripts.import_public_jobs import (
    export_onet_occupations_workspace_csv,
    import_nyc_postings,
)
from tests.conftest import create_user_with_role
from tests.test_extraction import make_text_pdf


def _login(client, email: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.cookies.get("rb_csrf")


def test_backup_checksum_retention_redaction_and_safety_guard(tmp_path: Path) -> None:
    raw = "postgresql+psycopg://rolebridge:super_secret_pw@db.internal:5432/rolebridge_prod"
    redacted = redact_database_url(raw)
    assert "super_secret_pw" not in redacted
    assert "***@db.internal:5432/rolebridge_prod" in redacted

    # Must refuse restoring over active source database
    with pytest.raises(ValueError, match="Refusing to restore"):
        assert_safe_restore_target(raw, source_url=raw)

    # Distinct target DB URL passes safety guard
    assert_safe_restore_target(
        "postgresql+psycopg://rolebridge:pw@localhost:5432/rolebridge_restore_test",
        source_url=raw,
    )

    # Checksum verification catches corruption cleanly
    dump = tmp_path / "rolebridge_20261221T000000Z.dump"
    dump.write_bytes(b"PGDMP-synthetic-test-payload")
    sha = compute_sha256(dump)
    Path(f"{dump}.sha256").write_text(f"{sha}  {dump.name}\n", encoding="utf-8")
    assert verify_backup_integrity(dump) == sha

    dump.write_bytes(b"PGDMP-corrupted-payload")
    with pytest.raises(ValueError, match="checksum mismatch"):
        verify_backup_integrity(dump)

    # Retention keeps N newest dump sets and prunes older ones
    for idx in range(4):
        p = tmp_path / f"rolebridge_2026122{idx}T000000Z.dump"
        p.write_bytes(b"payload")
        Path(f"{p}.sha256").write_text("0" * 64, encoding="utf-8")
        p.with_suffix(".manifest.json").write_text("{}", encoding="utf-8")
    removed = prune_old_backups(tmp_path, retain_count=2)
    assert len(list(tmp_path.glob("rolebridge_*.dump"))) == 2
    assert len(removed) >= 3


def test_real_onet_esco_nyc_importers_and_workspace_integration(
    tmp_path: Path, monkeypatch
) -> None:
    data_root = Path(__file__).resolve().parents[1] / "data"
    exp_dir = data_root / "experiments"

    db_file = tmp_path / "isolated_realdata.sqlite3"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(bind=eng)
    LocalSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    db_session = LocalSession()
    for rn in RoleName:
        db_session.add(Role(name=rn.value))
    db_session.commit()

    app = create_app()

    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setenv("DATA_IMPORT_STORAGE_ROOT", str(tmp_path / "imports"))
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "resumes"))
    get_settings.cache_clear()

    stack = ExitStack()
    client = stack.enter_context(TestClient(app))
    try:
        _run_real_data_suite(client, db_session, tmp_path, monkeypatch, data_root, exp_dir)
    finally:
        stack.close()
        db_session.close()
        eng.dispose()
        monkeypatch.delenv("DATA_IMPORT_STORAGE_ROOT", raising=False)
        monkeypatch.delenv("RESUME_STORAGE_ROOT", raising=False)
        get_settings.cache_clear()


def _run_real_data_suite(
    client: TestClient,
    db_session,
    tmp_path: Path,
    monkeypatch,
    data_root: Path,
    exp_dir: Path,
) -> None:

    recruiter = create_user_with_role(
        db_session,
        email="realdata.rec@example.com",
        password="StrongPassword123!",
        role_name=RoleName.RECRUITER,
    )

    # 1. Seed base O*NET 18-skill sample + official O*NET 29.0 Computer/Math excerpt
    s_base = import_onet_tsv(db_session, data_root / "onet_v29_sample.tsv")
    assert s_base.inserted == 18

    s_onet = import_onet_distribution(
        db_session,
        onet_dir=exp_dir,
        hot_tech_only=True,
        soc_prefix="15-",
        import_occupations=True,
        job_owner_email=recruiter.email,
        publish_jobs=True,
        occupation_limit=5,
    )
    assert s_onet.inserted > 0
    assert s_onet.occupations_imported == 5

    # Remaining 3 occupations are resumed on next batch; 3rd run is fully idempotent (0 imported)
    s_onet_resume = import_onet_distribution(
        db_session,
        onet_dir=exp_dir,
        hot_tech_only=True,
        soc_prefix="15-",
        import_occupations=True,
        job_owner_email=recruiter.email,
        occupation_limit=5,
    )
    assert s_onet_resume.inserted == 0
    assert s_onet_resume.occupations_imported == 3

    s_onet_2 = import_onet_distribution(
        db_session,
        onet_dir=exp_dir,
        hot_tech_only=True,
        soc_prefix="15-",
        import_occupations=True,
        job_owner_email=recruiter.email,
        occupation_limit=5,
    )
    assert s_onet_2.inserted == 0
    assert s_onet_2.occupations_imported == 0

    # 2. Import ESCO v1.2 skills & verify altLabels merge onto O*NET Python without duplicate row
    esco_raw = json.loads((exp_dir / "esco_v1_2_skills_sample.json").read_text(encoding="utf-8"))
    s_esco = import_esco_skills(db_session, esco_raw["skills"], source_version="1.2")
    assert s_esco.aliases_merged >= 1
    python_rows = list(
        db_session.scalars(select(SkillTaxonomy).where(SkillTaxonomy.canonical_name == "Python"))
    )
    assert len(python_rows) == 1
    assert "Py3K" in (python_rows[0].aliases or [])

    s_esco_2 = import_esco_skills(db_session, esco_raw["skills"], source_version="1.2")
    assert s_esco_2.inserted == 0

    # 3. Verify profile extraction consumes newly merged ESCO/O*NET aliases dynamically
    cand_user = create_user_with_role(
        db_session,
        email="realdata.cand@example.com",
        password="StrongPassword123!",
        role_name=RoleName.CANDIDATE,
    )
    cand = Candidate(user_id=cand_user.id, full_name="Real Taxonomy Cand", email=cand_user.email)
    db_session.add(cand)
    db_session.commit()

    cand_csrf = _login(client, cand_user.email, "StrongPassword123!")
    pdf = make_text_pdf(["Skills: Py3K, Postgres, TypeScript, MySQL"])
    up = client.post(
        "/api/v1/resumes",
        files={"file": ("cv.pdf", pdf, "application/pdf")},
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert up.status_code == 201
    rid = up.json()["id"]
    assert (
        client.post(
            f"/api/v1/resumes/{rid}/extract", headers={"X-CSRF-Token": cand_csrf}
        ).status_code
        == 200
    )
    extract_profile_from_resume(
        db_session,
        resume_id=uuid.UUID(rid),
        user_id=cand_user.id,
        actor_role="CANDIDATE",
        roles={"CANDIDATE"},
    )
    sk_names = {
        sk.normalized_name
        for sk in db_session.scalars(
            select(CandidateSkill).where(CandidateSkill.candidate_id == cand.id)
        ).all()
    }
    assert "Python" in sk_names
    assert "PostgreSQL" in sk_names

    # 4. Import authorized NYC Open Data public postings -> Job + JobVersion + JobRequirement
    nyc_raw = json.loads((exp_dir / "nyc_open_jobs_sample.json").read_text(encoding="utf-8"))
    s_nyc = import_nyc_postings(
        db_session, nyc_raw["jobs"][:5], owner_email=recruiter.email, publish=True
    )
    assert s_nyc.inserted_jobs == 5
    assert s_nyc.requirements_linked > 0

    s_nyc_2 = import_nyc_postings(
        db_session, nyc_raw["jobs"][:5], owner_email=recruiter.email, publish=True
    )
    assert s_nyc_2.inserted_jobs == 0
    assert s_nyc_2.skipped_existing == 5

    # 5. Export O*NET occupations CSV and run Data Workspace upload + validation + TG sync
    ws_csv = tmp_path / "onet_workspace.csv"
    exported_n = export_onet_occupations_workspace_csv(
        occupations_tsv=exp_dir / "onet_v29_occupations_excerpt.tsv",
        tech_skills_tsv=exp_dir / "onet_v29_technology_skills_excerpt.tsv",
        output_csv=ws_csv,
    )
    assert exported_n == 8

    monkeypatch.setenv("DATA_IMPORT_STORAGE_ROOT", str(tmp_path / "imports"))
    get_settings.cache_clear()
    try:
        storage = get_import_storage()

        async def _upload(csv_bytes: bytes, fname: str):
            uf = UploadFile(
                filename=fname,
                file=io.BytesIO(csv_bytes),
                headers=Headers({"content-type": "text/csv"}),
            )
            return await upload_and_preview_import(
                db_session,
                user_id=recruiter.id,
                actor_role="RECRUITER",
                file=uf,
                storage=storage,
                tenant_key="default",
            )

        import asyncio

        preview = asyncio.run(_upload(ws_csv.read_bytes(), "onet_workspace.csv"))
        cfg = ImportConfigIn(
            mapping={h: h for h in preview.headers},
            unique_key="external_key",
            import_mode="upsert",
            run_immediately=True,
        )
        val = validate_import_dataset(db_session, import_id=preview.id, config=cfg, storage=storage)
        assert val.valid_rows == 8
        assert val.invalid_rows == 0

        imp_out = execute_import_job(db_session, import_id=preview.id, storage=storage)
        assert imp_out.status == "COMPLETED"
        assert imp_out.inserted_rows == 8

        # Missing required full_name mapping returns clear FAILED status cleanly
        bad_preview = asyncio.run(_upload(ws_csv.read_bytes(), "onet_bad_map.csv"))
        from app.models.data_workspace import DataImport

        bad_row = db_session.get(DataImport, bad_preview.id)
        bad_row.headers_json = ["external_key", "wrong_col"]
        bad_row.mapping_json = {"wrong_col": "location"}
        db_session.commit()
        bad_exec = execute_import_job(db_session, import_id=bad_row.id, storage=storage)
        assert bad_exec.status == "FAILED"

        # Talent Graph matches imported records against published O*NET / NYC jobs
        sync_full_talent_graph(db_session, limit_records=50, tenant_key="default")
        pub_jv = db_session.scalar(
            select(JobVersion).where(JobVersion.is_published.is_(True)).limit(1)
        )
        assert pub_jv is not None
        matches = match_candidates_to_job_version(db_session, job_version_id=pub_jv.id)
        assert matches.job_version_id == pub_jv.id
    finally:
        pass


def test_worker_inline_fallback_and_admin_drain_prevent_indefinite_pending(
    client, db_session, monkeypatch
) -> None:
    db_session.execute(delete(BackgroundJob))
    db_session.commit()
    admin = create_user_with_role(
        db_session,
        email="drain.admin@example.com",
        password="StrongPassword123!",
        role_name=RoleName.ADMIN,
    )
    cand_user = create_user_with_role(
        db_session,
        email="drain.cand@example.com",
        password="StrongPassword123!",
        role_name=RoleName.CANDIDATE,
    )
    db_session.add(Candidate(user_id=cand_user.id, full_name="Drain Cand", email=cand_user.email))
    db_session.commit()

    # Create a stale PENDING job and verify stale_pending_count observability + admin drain
    stale_job = BackgroundJob(
        id=uuid.uuid4(),
        job_type="lifecycle.cleanup_expired_sessions",
        payload_json={"retention_days": 30},
        status="PENDING",
        priority=50,
        attempts=0,
        max_attempts=2,
        run_after=datetime.now(UTC) - timedelta(minutes=10),
        created_at=datetime.now(UTC) - timedelta(minutes=15),
    )
    db_session.add(stale_job)
    db_session.commit()

    admin_csrf = _login(client, admin.email, "StrongPassword123!")
    metrics = client.get("/api/v1/health/metrics")
    assert metrics.status_code == 200
    assert metrics.json()["stale_pending_count"] >= 1

    # Non-admin denied drain
    cand_csrf = _login(client, cand_user.email, "StrongPassword123!")
    assert (
        client.post(
            "/api/v1/background-jobs/drain", headers={"X-CSRF-Token": cand_csrf}
        ).status_code
        == 403
    )

    admin_csrf = _login(client, admin.email, "StrongPassword123!")
    drained = client.post("/api/v1/background-jobs/drain", headers={"X-CSRF-Token": admin_csrf})
    assert drained.status_code == 200
    assert drained.json()["processed"] >= 1
    db_session.expire_all()
    assert drained.json()["remaining_pending"] == 0

    # Enabling WORKER_INLINE_FALLBACK_ENABLED completes extract-async cleanly without worker daemon
    cand_csrf = _login(client, cand_user.email, "StrongPassword123!")
    up = client.post(
        "/api/v1/resumes",
        files={
            "file": ("inline.pdf", make_text_pdf(["Skills: Python, Docker"]), "application/pdf")
        },
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert up.status_code == 201
    rid = up.json()["id"]

    monkeypatch.setenv("WORKER_INLINE_FALLBACK_ENABLED", "true")
    get_settings.cache_clear()
    try:
        queued = client.post(
            f"/api/v1/resumes/{rid}/extract-async",
            headers={"X-CSRF-Token": cand_csrf},
        )
        assert queued.status_code == 202
        assert queued.json()["status"] == "SUCCEEDED"
    finally:
        monkeypatch.delenv("WORKER_INLINE_FALLBACK_ENABLED", raising=False)
        get_settings.cache_clear()
