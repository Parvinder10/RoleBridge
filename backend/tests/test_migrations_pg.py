import os
import uuid
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import sessionmaker

from alembic import command


def test_alembic_clean_upgrade_and_constraints_sqlite(tmp_path: Path) -> None:
    """SQLite-only migration and constraint check (does not verify PG triggers or pgvector)."""
    db_path = tmp_path / "mig_test.sqlite3"
    url = f"sqlite:///{db_path.as_posix()}"

    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    tables = set(inspect(eng).get_table_names())
    assert {
        "roles",
        "users",
        "user_roles",
        "user_sessions",
        "candidates",
        "jobs",
        "job_versions",
        "job_requirements",
        "skill_taxonomy",
        "audit_events",
        "resumes",
        "resume_extractions",
        "resume_evidence_blocks",
        "resume_evidence_corrections",
        "profile_extractions",
        "candidate_skills",
        "candidate_profile_entries",
        "profile_field_corrections",
        "candidate_search_documents",
        "search_runs",
        "candidate_assessments",
        "assessment_criterion_results",
        "assessment_reviews",
        "background_jobs",
        "voice_consent_records",
        "voice_interview_questions",
        "voice_responses",
        "voice_transcripts",
        "voice_rubric_assessments",
        "data_imports",
        "data_import_rows",
        "talent_records",
        "data_exports",
        "etl_pipeline_runs",
        "talent_graph_nodes",
        "talent_graph_edges",
        "candidate_credentials",
        "credential_verification_events",
        "talent_workflows",
        "workflow_steps",
        "workflow_approvals",
        "mcp_tool_invocations",
        "data_contracts",
        "data_lineage_events",
        "integration_connections",
        "webhook_deliveries",
        "ai_evaluation_datasets",
        "ai_evaluation_runs",
        "model_invocation_logs",
        "ai_human_feedback",
    }.issubset(tables)

    SessionLocal = sessionmaker(bind=eng)
    with SessionLocal() as s:
        with pytest.raises(IntegrityError):
            s.execute(
                text(
                    "INSERT INTO roles (id, name, description) "
                    "VALUES ('00000000-0000-0000-0000-000000000099', 'ADMIN', 'dup')"
                )
            )
            s.commit()
        s.rollback()

    eng.dispose()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or "").startswith("postgresql"),
    reason="PostgreSQL 16 not available in local environment (set TEST_DATABASE_URL to run).",
)
def test_postgresql_pgvector_and_immutability_triggers() -> None:
    """Verify pgvector and SQL-level immutability triggers on PG 16."""
    pg_url = os.environ["TEST_DATABASE_URL"]
    eng = create_engine(pg_url)
    SessionLocal = sessionmaker(bind=eng)

    with SessionLocal() as s:
        ext = s.execute(
            text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        ).scalar_one_or_none()
        assert ext == "vector"

        user_id = uuid.uuid4()
        job_id = uuid.uuid4()
        version_id = uuid.uuid4()
        s.execute(
            text(
                "INSERT INTO users (id, email, password_hash, is_active, created_at) "
                "VALUES (:uid, :email, 'hash', true, now())"
            ),
            {"uid": user_id, "email": f"pg-trigger-{user_id}@example.com"},
        )
        s.execute(
            text(
                "INSERT INTO jobs (id, created_by, status, created_at) "
                "VALUES (:jid, :uid, 'open', now())"
            ),
            {"jid": job_id, "uid": user_id},
        )
        s.execute(
            text(
                "INSERT INTO job_versions (id, job_id, version_number, title, "
                "description_text, is_published, created_by, created_at, updated_at) "
                "VALUES (:vid, :jid, 1, 'PG Immutable Job', 'Description text', "
                "true, :uid, now(), now())"
            ),
            {"vid": version_id, "jid": job_id, "uid": user_id},
        )
        s.commit()

        # Direct SQL UPDATE on published job_version must be blocked by trg_job_versions_immutable
        with pytest.raises(ProgrammingError):
            s.execute(
                text("UPDATE job_versions SET title = 'Tampered' WHERE id = :vid"),
                {"vid": version_id},
            )
            s.commit()
        s.rollback()

        # Direct SQL DELETE on published job_version must be blocked by trg_job_versions_immutable
        with pytest.raises(ProgrammingError):
            s.execute(text("DELETE FROM job_versions WHERE id = :vid"), {"vid": version_id})
            s.commit()
        s.rollback()

        # Direct SQL INSERT on job_requirements of published job_version must be blocked
        req_id = uuid.uuid4()
        with pytest.raises(ProgrammingError):
            s.execute(
                text(
                    "INSERT INTO job_requirements "
                    "(id, job_version_id, requirement_type, priority, label, specification) "
                    "VALUES (:rid, :vid, 'skill', 'required', 'Python', '{}'::jsonb)"
                ),
                {"rid": req_id, "vid": version_id},
            )
            s.commit()
        s.rollback()

        # Create a draft version with a requirement, publish it, then verify UPDATE/DELETE blocked
        draft_vid = uuid.uuid4()
        draft_rid = uuid.uuid4()
        s.execute(
            text(
                "INSERT INTO job_versions (id, job_id, version_number, title, "
                "description_text, is_published, created_by, created_at, updated_at) "
                "VALUES (:vid, :jid, 2, 'PG Draft', 'Draft description', "
                "false, :uid, now(), now())"
            ),
            {"vid": draft_vid, "jid": job_id, "uid": user_id},
        )
        s.execute(
            text(
                "INSERT INTO job_requirements "
                "(id, job_version_id, requirement_type, priority, label, specification) "
                "VALUES (:rid, :vid, 'skill', 'required', 'PostgreSQL', '{}'::jsonb)"
            ),
            {"rid": draft_rid, "vid": draft_vid},
        )
        s.execute(
            text("UPDATE job_versions SET is_published = true WHERE id = :vid"),
            {"vid": draft_vid},
        )
        s.commit()

        with pytest.raises(ProgrammingError):
            s.execute(
                text("UPDATE job_requirements SET label = 'Tampered' WHERE id = :rid"),
                {"rid": draft_rid},
            )
            s.commit()
        s.rollback()

        with pytest.raises(ProgrammingError):
            s.execute(text("DELETE FROM job_requirements WHERE id = :rid"), {"rid": draft_rid})
            s.commit()
        s.rollback()

    eng.dispose()


@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or "").startswith("postgresql"),
    reason="PostgreSQL 16 not available in local environment (set TEST_DATABASE_URL to run).",
)
def test_postgresql_concurrency_resume_activation_and_job_versioning() -> None:
    """Verify concurrent resume activation and job versioning/publishing on PostgreSQL 16."""
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import select

    from app.core.errors import AppError
    from app.models.identity import Candidate, User
    from app.models.jobs import Job, JobVersion
    from app.models.resumes import Resume
    from app.modules.jobs.service import create_new_version_from_job, publish_job_version
    from app.modules.resumes.service import activate_candidate_resume

    pg_url = os.environ["TEST_DATABASE_URL"]
    eng = create_engine(pg_url, pool_size=10, max_overflow=10)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    uid = uuid.uuid4()
    cid = uuid.uuid4()
    r1_id, r2_id, r3_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    jid = uuid.uuid4()
    v1_id = uuid.uuid4()

    with SessionLocal() as s:
        s.add(User(id=uid, email=f"pg-conc-{uid}@example.com", password_hash="hash"))
        s.flush()
        s.add(
            Candidate(
                id=cid,
                user_id=uid,
                full_name="Concurrent Candidate",
                email=f"pg-conc-{uid}@example.com",
            )
        )
        s.flush()
        for idx, rid in enumerate((r1_id, r2_id, r3_id)):
            s.add(
                Resume(
                    id=rid,
                    candidate_id=cid,
                    original_filename=f"r{idx}.pdf",
                    detected_file_type="pdf",
                    declared_mime_type="application/pdf",
                    file_size_bytes=100,
                    sha256_checksum=f"{idx}" * 64,
                    storage_key=f"{rid}.pdf",
                    status="VALIDATED",
                    is_active=(idx == 0),
                )
            )
        s.add(Job(id=jid, created_by=uid, status="draft"))
        s.flush()
        s.add(
            JobVersion(
                id=v1_id,
                job_id=jid,
                version_number=1,
                title="Concurrent Job",
                description_text="Concurrent job description text.",
                is_published=False,
                created_by=uid,
            )
        )
        s.commit()

    def _activate(target_rid: uuid.UUID) -> str:
        with SessionLocal() as s:
            out = activate_candidate_resume(
                s, resume_id=target_rid, user_id=uid, actor_role="CANDIDATE"
            )
            return str(out.id)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(_activate, [r1_id, r2_id, r3_id]))
    assert len(results) == 3

    with SessionLocal() as s:
        active_rows = s.scalars(
            select(Resume).where(
                Resume.candidate_id == cid,
                Resume.is_active.is_(True),
                Resume.deleted_at.is_(None),
            )
        ).all()
        assert len(active_rows) == 1

    # Concurrent publish of v1: exactly 1 succeeds, others get 409 ALREADY_PUBLISHED
    def _publish(_: int) -> str:
        with SessionLocal() as s:
            try:
                publish_job_version(
                    s, job_id=jid, version_id=v1_id, actor_id=uid, actor_role="RECRUITER"
                )
                return "published"
            except AppError as exc:
                return exc.code

    with ThreadPoolExecutor(max_workers=3) as pool:
        pub_outcomes = list(pool.map(_publish, [1, 2, 3]))
    assert pub_outcomes.count("published") == 1
    assert pub_outcomes.count("ALREADY_PUBLISHED") == 2

    # Concurrent new version creation: produces sequential version numbers 2, 3, 4 without collision
    def _new_ver(_: int) -> int:
        with SessionLocal() as s:
            out = create_new_version_from_job(
                s, job_id=jid, payload=None, actor_id=uid, actor_role="RECRUITER"
            )
            return out.version_number

    with ThreadPoolExecutor(max_workers=3) as pool:
        vers = sorted(pool.map(_new_ver, [1, 2, 3]))
    assert vers == [2, 3, 4]

    # Concurrent profile extraction on a resume text extraction
    from app.models.extraction import ResumeEvidenceBlock, ResumeExtraction
    from app.modules.profiles.service import extract_profile_from_resume

    rext_id = uuid.uuid4()
    with SessionLocal() as s:
        s.add(
            ResumeExtraction(
                id=rext_id,
                resume_id=r1_id,
                candidate_id=cid,
                extraction_version=1,
                status="COMPLETED",
                extractor_name="pypdf",
                extractor_version="5.1.0",
                page_count=1,
                block_count=1,
            )
        )
        s.flush()
        s.add(
            ResumeEvidenceBlock(
                extraction_id=rext_id,
                resume_id=r1_id,
                candidate_id=cid,
                block_index=0,
                block_type="page",
                page_number=1,
                raw_text="Skills\nPython, PostgreSQL",
                char_start=0,
                char_end=25,
            )
        )
        s.commit()

    def _extract_prof(_: int) -> int:
        with SessionLocal() as s:
            out = extract_profile_from_resume(
                s,
                resume_id=r1_id,
                user_id=uid,
                actor_role="CANDIDATE",
                roles={"CANDIDATE"},
                force=True,
            )
            return out.profile_version

    with ThreadPoolExecutor(max_workers=3) as pool:
        pvers = sorted(pool.map(_extract_prof, [1, 2, 3]))
    assert pvers == [1, 2, 3]

    eng.dispose()


@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or "").startswith("postgresql"),
    reason="PostgreSQL 16 not available in local environment (set TEST_DATABASE_URL to run).",
)
def test_postgresql_search_fts_pgvector_and_explain() -> None:
    """PostgreSQL 16 verification: GIN FTS tsvector, pgvector HNSW cosine distance, and EXPLAIN."""
    pg_url = os.environ["TEST_DATABASE_URL"]

    from app.models.extraction import ResumeEvidenceBlock, ResumeExtraction
    from app.models.identity import Candidate, User
    from app.models.profiles import ProfileExtraction
    from app.models.resumes import Resume
    from app.modules.profiles.service import extract_profile_from_resume
    from app.modules.search.service import search_candidates
    from app.schemas.search import CandidateSearchRequest

    eng = create_engine(pg_url)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    uid = uuid.uuid4()
    cid = uuid.uuid4()
    rid = uuid.uuid4()
    rext_id = uuid.uuid4()

    with SessionLocal() as s:
        email = f"pgsearch_{uid.hex[:8]}@example.com"
        s.add(User(id=uid, email=email, password_hash="x"))
        s.flush()
        s.add(Candidate(id=cid, user_id=uid, full_name="PG Search Candidate", email=email))
        s.flush()
        s.add(
            Resume(
                id=rid,
                candidate_id=cid,
                original_filename="pg.pdf",
                detected_file_type="pdf",
                declared_mime_type="application/pdf",
                file_size_bytes=100,
                sha256_checksum="d" * 64,
                storage_key=f"pg_{rid.hex}.pdf",
                status="VALIDATED",
                is_active=True,
            )
        )
        s.flush()
        s.add(
            ResumeExtraction(
                id=rext_id,
                resume_id=rid,
                candidate_id=cid,
                extraction_version=1,
                extractor_name="pypdf",
                extractor_version="test",
                status="COMPLETED",
                page_count=1,
                block_count=1,
            )
        )
        s.flush()
        s.add(
            ResumeEvidenceBlock(
                id=uuid.uuid4(),
                extraction_id=rext_id,
                resume_id=rid,
                candidate_id=cid,
                block_index=0,
                block_type="page",
                page_number=1,
                raw_text=(
                    "Skills\nPython, PostgreSQL, FastAPI, Kubernetes\n"
                    "Work Experience\nBackend Engineer | PG Labs | 2022 - Present"
                ),
                char_start=0,
                char_end=108,
            )
        )
        s.commit()

    with SessionLocal() as s:
        out = extract_profile_from_resume(
            s,
            resume_id=rid,
            user_id=uid,
            actor_role="CANDIDATE",
            roles={"CANDIDATE"},
            force=True,
        )
        assert isinstance(out.id, uuid.UUID)

        # Verify GIN and HNSW indexes exist in PostgreSQL
        idx_rows = (
            s.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE tablename = 'candidate_search_documents'"
                )
            )
            .scalars()
            .all()
        )
        assert "ix_candidate_search_tsv" in idx_rows
        assert "ix_candidate_search_embedding_hnsw" in idx_rows

        # Verify hybrid, lexical, and semantic searches on PostgreSQL
        for mode in ("hybrid", "lexical", "semantic"):
            res = search_candidates(
                s,
                payload=CandidateSearchRequest(query_text="Python PostgreSQL FastAPI", mode=mode),
                actor_id=uid,
            )
            assert res.semantic_available is True
            assert any(item.candidate_id == cid for item in res.results)

        # Verify PostgreSQL EXPLAIN on FTS query executes cleanly
        explain_rows = s.execute(
            text(
                "EXPLAIN SELECT candidate_id FROM candidate_search_documents "
                "WHERE search_tsv @@ websearch_to_tsquery('english', 'Python PostgreSQL')"
            )
        ).all()
        assert len(explain_rows) > 0

        # Verify profile extraction row is linked
        pe = s.get(ProfileExtraction, out.id)
        assert pe is not None

    eng.dispose()


@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or "").startswith("postgresql"),
    reason="PostgreSQL 16 not available in local environment (set TEST_DATABASE_URL to run).",
)
def test_postgresql_concurrent_assessment_evaluation() -> None:
    """Verify PostgreSQL row lock serializes concurrent assessment_version allocation."""
    from concurrent.futures import ThreadPoolExecutor

    from app.models.extraction import ResumeEvidenceBlock, ResumeExtraction
    from app.models.identity import Candidate, User
    from app.models.jobs import Job, JobRequirement, JobVersion
    from app.models.resumes import Resume
    from app.modules.assessments.service import evaluate_candidate_for_job
    from app.modules.profiles.service import extract_profile_from_resume
    from app.schemas.assessments import AssessmentEvaluateRequest

    pg_url = os.environ["TEST_DATABASE_URL"]
    eng = create_engine(pg_url, pool_size=10, max_overflow=10)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    uid = uuid.uuid4()
    rec_uid = uuid.uuid4()
    cid = uuid.uuid4()
    rid = uuid.uuid4()
    rext_id = uuid.uuid4()
    jid = uuid.uuid4()
    jvid = uuid.uuid4()

    with SessionLocal() as s:
        s.add(User(id=uid, email=f"pgassess-{uid.hex[:8]}@example.com", password_hash="x"))
        s.add(User(id=rec_uid, email=f"pgrec-{rec_uid.hex[:8]}@example.com", password_hash="x"))
        s.flush()
        s.add(
            Candidate(
                id=cid,
                user_id=uid,
                full_name="PG Assess Candidate",
                email=f"pgassess-{uid.hex[:8]}@example.com",
            )
        )
        s.flush()
        s.add(
            Resume(
                id=rid,
                candidate_id=cid,
                original_filename="assess.pdf",
                detected_file_type="pdf",
                declared_mime_type="application/pdf",
                file_size_bytes=100,
                sha256_checksum="e" * 64,
                storage_key=f"pg_{rid.hex}.pdf",
                status="VALIDATED",
                is_active=True,
            )
        )
        s.flush()
        s.add(
            ResumeExtraction(
                id=rext_id,
                resume_id=rid,
                candidate_id=cid,
                extraction_version=1,
                extractor_name="pypdf",
                extractor_version="test",
                status="COMPLETED",
                page_count=1,
                block_count=1,
            )
        )
        s.flush()
        s.add(
            ResumeEvidenceBlock(
                id=uuid.uuid4(),
                extraction_id=rext_id,
                resume_id=rid,
                candidate_id=cid,
                block_index=0,
                block_type="page",
                page_number=1,
                raw_text="Skills\nPython\nWork Experience\nBackend Engineer | Co | 2021 - 2024",
                char_start=0,
                char_end=64,
            )
        )
        s.add(Job(id=jid, created_by=rec_uid, status="open"))
        s.flush()
        jv = JobVersion(
            id=jvid,
            job_id=jid,
            version_number=1,
            title="PG Assess Job",
            description_text="Python role",
            is_published=False,
            created_by=rec_uid,
        )
        s.add(jv)
        s.flush()
        s.add(
            JobRequirement(
                id=uuid.uuid4(),
                job_version_id=jvid,
                requirement_type="skill",
                priority="required",
                label="Python",
            )
        )
        s.flush()
        jv.is_published = True
        jv.published_by = rec_uid
        s.commit()

    with SessionLocal() as s:
        extract_profile_from_resume(
            s,
            resume_id=rid,
            user_id=uid,
            actor_role="CANDIDATE",
            roles={"CANDIDATE"},
        )

    def _run_eval(_: int) -> int:
        with SessionLocal() as s:
            out, _ = evaluate_candidate_for_job(
                s,
                payload=AssessmentEvaluateRequest(
                    job_version_id=jvid,
                    candidate_id=cid,
                    force=True,
                ),
                actor_id=rec_uid,
                actor_role="RECRUITER",
            )
            return out.assessment_version

    with ThreadPoolExecutor(max_workers=3) as pool:
        versions = sorted(pool.map(_run_eval, [1, 2, 3]))
    assert versions == [1, 2, 3]

    eng.dispose()


@pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") or "").startswith("postgresql"),
    reason="PostgreSQL 16 not available in local environment (set TEST_DATABASE_URL to run).",
)
def test_postgresql_background_queue_and_talent_graph_sync() -> None:
    """Verify PG FOR UPDATE SKIP LOCKED queue claiming and Talent Graph ON CONFLICT upsert."""
    from concurrent.futures import ThreadPoolExecutor

    from app.modules.background_jobs.service import claim_next_job, enqueue_job
    from app.modules.talent_graph.service import sync_full_talent_graph

    pg_url = os.environ["TEST_DATABASE_URL"]
    eng = create_engine(pg_url)
    SessionLocal = sessionmaker(bind=eng)

    with SessionLocal() as s:
        job = enqueue_job(
            s,
            job_type="search.reindex_candidate",
            payload={"candidate_id": str(uuid.uuid4())},
            idempotency_key=f"pg-lock-{uuid.uuid4()}",
        )
        s.commit()
        jid = job.id

    def _claim(worker_num: int) -> str | None:
        with SessionLocal() as s:
            claimed = claim_next_job(s, worker_id=f"pg-worker-{worker_num}", lease_seconds=60)
            return str(claimed.id) if claimed is not None else None

    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed_ids = [r for r in pool.map(_claim, [1, 2]) if r is not None]
    assert claimed_ids.count(str(jid)) == 1

    with SessionLocal() as s:
        res = sync_full_talent_graph(s, limit_records=100)
        assert res.nodes_upserted >= 0

    from app.modules.mlops.datasets import ensure_default_eval_datasets

    pg_tenant = f"pg_race_{uuid.uuid4().hex[:8]}"

    def _seed_defaults(_: int) -> int:
        with SessionLocal() as s:
            rows = ensure_default_eval_datasets(s, tenant_key=pg_tenant)
            return len(rows)

    with ThreadPoolExecutor(max_workers=3) as pool:
        counts = list(pool.map(_seed_defaults, [1, 2, 3]))
    assert counts == [3, 3, 3]

    eng.dispose()
