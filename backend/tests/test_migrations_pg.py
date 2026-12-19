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
