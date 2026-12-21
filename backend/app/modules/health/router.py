from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import check_db_health, get_db
from app.core.dependencies import AuthContext, require_roles
from app.core.metrics import ops_metrics
from app.models.background_jobs import BackgroundJob
from app.models.identity import RoleName

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def readiness(db: Session = Depends(get_db)) -> JSONResponse:
    try:
        check_db_health(db)
        return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "ready"})
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "unavailable"},
        )


@router.get("/metrics")
def operational_metrics(
    _auth: AuthContext = Depends(require_roles(RoleName.ADMIN, RoleName.RECRUITER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    settings = get_settings()
    db_status = "ready"
    worker_jobs: dict[str, int] = {"PENDING": 0, "RUNNING": 0, "FAILED": 0, "DEAD_LETTER": 0}
    stale_pending = 0
    try:
        check_db_health(db)
        rows = db.execute(
            select(BackgroundJob.status, func.count(BackgroundJob.id)).group_by(
                BackgroundJob.status
            )
        ).all()
        for st, cnt in rows:
            worker_jobs[str(st)] = int(cnt)
        cutoff = datetime.now(UTC) - timedelta(seconds=settings.worker_stale_pending_seconds)
        stale_pending = int(
            db.scalar(
                select(func.count(BackgroundJob.id)).where(
                    BackgroundJob.status == "PENDING",
                    BackgroundJob.created_at <= cutoff,
                )
            )
            or 0
        )
    except Exception:
        db_status = "unavailable"
    return {
        "database_status": db_status,
        "api": ops_metrics.snapshot(),
        "worker_jobs": worker_jobs,
        "stale_pending_count": stale_pending,
        "worker_inline_fallback_enabled": settings.worker_inline_fallback_enabled,
    }
