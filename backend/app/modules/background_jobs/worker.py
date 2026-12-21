import argparse
import logging
import signal
import socket
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal, check_db_health
from app.core.logging import configure_logging
from app.core.storage import StorageBackend
from app.models.identity import UserSession
from app.models.resumes import Resume
from app.modules.background_jobs.service import (
    claim_next_job,
    mark_job_failed,
    mark_job_succeeded,
)
from app.modules.extraction.service import run_resume_extraction
from app.modules.profiles.service import extract_profile_from_resume
from app.modules.resumes.service import get_resume_storage
from app.modules.search.indexer import sync_candidate_search_document
from app.modules.voice.service import get_audio_storage

logger = logging.getLogger("rolebridge.worker")
_STOP_REQUESTED = False


def _handle_resume_extract_and_index(
    db: Session,
    payload: dict[str, Any],
    *,
    storage: StorageBackend,
) -> None:
    resume_id = uuid.UUID(str(payload["resume_id"]))
    user_id = uuid.UUID(str(payload["user_id"]))
    actor_role = str(payload.get("actor_role") or "CANDIDATE")
    roles = set(payload.get("roles") or [actor_role])
    force = bool(payload.get("force", False))

    ext = run_resume_extraction(
        db,
        resume_id=resume_id,
        user_id=user_id,
        actor_role=actor_role,
        roles=roles,
        storage=storage,
        force=force,
    )
    if ext.status == "COMPLETED":
        extract_profile_from_resume(
            db,
            resume_id=resume_id,
            user_id=user_id,
            actor_role=actor_role,
            roles=roles,
            force=force,
        )


def _handle_search_reindex_candidate(db: Session, payload: dict[str, Any]) -> None:
    candidate_id = uuid.UUID(str(payload["candidate_id"]))
    sync_candidate_search_document(db, candidate_id=candidate_id)
    db.commit()


def _handle_storage_delete_blob(db: Session, payload: dict[str, Any]) -> None:
    storage_key = str(payload["storage_key"])
    kind = str(payload.get("kind") or "resume")
    if kind == "audio":
        storage = get_audio_storage()
    else:
        storage = get_resume_storage()

    storage.delete(storage_key)

    entity_id = payload.get("entity_id")
    if entity_id and kind == "resume":
        resume = db.scalar(select(Resume).where(Resume.id == uuid.UUID(str(entity_id))))
        if resume is not None and resume.storage_key == storage_key:
            resume.storage_key = None
            db.commit()


def _handle_cleanup_expired_sessions(db: Session, payload: dict[str, Any]) -> None:
    retention_days = int(payload.get("retention_days") or get_settings().session_retention_days)
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    db.execute(
        delete(UserSession)
        .where(
            (UserSession.expires_at < cutoff)
            | ((UserSession.revoked_at.is_not(None)) & (UserSession.revoked_at < cutoff))
        )
        .execution_options(synchronize_session="fetch")
    )
    db.commit()


def dispatch_job(
    db: Session,
    *,
    job_type: str,
    payload: dict[str, Any],
    storage: StorageBackend | None = None,
) -> None:
    if job_type == "resume.extract_and_index":
        _handle_resume_extract_and_index(
            db,
            payload,
            storage=storage or get_resume_storage(),
        )
    elif job_type == "search.reindex_candidate":
        _handle_search_reindex_candidate(db, payload)
    elif job_type == "storage.delete_blob":
        _handle_storage_delete_blob(db, payload)
    elif job_type == "lifecycle.cleanup_expired_sessions":
        _handle_cleanup_expired_sessions(db, payload)
    elif job_type == "data.import_execute":
        from app.modules.ingestion.service import execute_import_job

        execute_import_job(db, import_id=uuid.UUID(str(payload["import_id"])))
    elif job_type == "data.export_execute":
        from app.modules.workspace.service import execute_export_job

        execute_export_job(db, export_id=uuid.UUID(str(payload["export_id"])))
    elif job_type == "talent_graph.sync_full":
        from app.modules.talent_graph.service import sync_full_talent_graph

        sync_full_talent_graph(
            db,
            limit_records=int(payload.get("limit_records") or 5000),
            tenant_key=str(payload.get("tenant_key") or get_settings().organization_tenant_key),
        )
    elif job_type == "workflow.advance":
        from app.modules.workflows.orchestrator import advance_workflow

        advance_workflow(
            db,
            workflow_id=uuid.UUID(str(payload["workflow_id"])),
            actor_id=uuid.UUID(str(payload["actor_id"])),
            actor_role=str(payload.get("actor_role") or "RECRUITER"),
            roles=set(payload.get("roles") or ["RECRUITER"]),
        )
    else:
        raise ValueError(f"Unsupported background job type: {job_type}")


def process_one_job(
    db: Session,
    *,
    worker_id: str,
    lease_seconds: int | None = None,
    storage: StorageBackend | None = None,
) -> bool:
    settings = get_settings()
    job = claim_next_job(
        db,
        worker_id=worker_id,
        lease_seconds=lease_seconds or settings.worker_lease_seconds,
    )
    if job is None:
        return False

    try:
        dispatch_job(db, job_type=job.job_type, payload=job.payload_json or {}, storage=storage)
    except Exception as exc:
        db.rollback()
        logger.warning(
            "background_job_failed",
            extra={"job_id": str(job.id), "job_type": job.job_type, "attempts": job.attempts},
        )
        mark_job_failed(
            db,
            job_id=job.id,
            worker_id=worker_id,
            error_message=f"{type(exc).__name__}: {exc}",
        )
        return True

    mark_job_succeeded(db, job_id=job.id, worker_id=worker_id)
    logger.info(
        "background_job_succeeded",
        extra={"job_id": str(job.id), "job_type": job.job_type, "attempts": job.attempts},
    )
    return True


def _on_signal(_signum: int, _frame: Any) -> None:
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def wait_for_database(*, max_attempts: int = 5, retry_delay: float = 1.0) -> bool:
    for attempt in range(1, max_attempts + 1):
        try:
            with SessionLocal() as db:
                check_db_health(db)
            return True
        except SQLAlchemyError:
            logger.warning("worker_db_wait", extra={"attempt": attempt, "max": max_attempts})
            if attempt < max_attempts:
                time.sleep(retry_delay * attempt)
    return False


def run_worker_loop(*, once: bool = False) -> None:
    configure_logging()
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    settings = get_settings()
    worker_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
    if not wait_for_database():
        logger.error("worker_startup_db_unavailable", extra={"worker_id": worker_id})
        return
    logger.info("background_worker_started", extra={"worker_id": worker_id, "once": once})

    while not _STOP_REQUESTED:
        processed = False
        try:
            with SessionLocal() as db:
                processed = process_one_job(db, worker_id=worker_id)
        except SQLAlchemyError:
            logger.exception("worker_poll_db_error", extra={"worker_id": worker_id})
        if once and not processed:
            break
        if not processed and not _STOP_REQUESTED:
            time.sleep(settings.worker_poll_interval_seconds)

    logger.info("background_worker_stopped", extra={"worker_id": worker_id})


def main() -> None:
    parser = argparse.ArgumentParser(description="RoleBridge PostgreSQL background job worker.")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Drain currently runnable jobs and exit instead of polling continuously.",
    )
    args = parser.parse_args()
    run_worker_loop(once=args.once)


if __name__ == "__main__":
    main()
