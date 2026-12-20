from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles
from app.core.storage import StorageBackend
from app.models.identity import RoleName
from app.modules.privacy.service import anonymize_candidate_account, export_candidate_data
from app.modules.resumes.service import get_resume_storage

router = APIRouter(prefix="/privacy", tags=["privacy"])


@router.get("/export")
def export_my_data(
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return export_candidate_data(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
    )


@router.post("/anonymize")
def anonymize_my_account(
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_resume_storage),
) -> dict[str, Any]:
    return anonymize_candidate_account(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        storage=storage,
    )
