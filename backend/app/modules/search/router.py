from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles
from app.core.rate_limit import enforce_rate_limit
from app.models.identity import RoleName
from app.modules.search.service import get_search_health, search_candidates
from app.schemas.search import (
    CandidateSearchRequest,
    CandidateSearchResponse,
    SearchHealthOut,
)

router = APIRouter(prefix="/search", tags=["candidate-search"])


@router.post("/candidates", response_model=CandidateSearchResponse)
def search_candidates_endpoint(
    payload: CandidateSearchRequest,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    _rl: None = Depends(enforce_rate_limit("search")),
    db: Session = Depends(get_db),
) -> CandidateSearchResponse:
    return search_candidates(db, payload=payload, actor_id=auth.user.id)


@router.get("/health", response_model=SearchHealthOut)
def search_health_endpoint(
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> SearchHealthOut:
    return get_search_health(db)
