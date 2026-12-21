from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthContext,
    get_current_auth,
    require_roles,
    resolve_authorized_tenant,
)
from app.models.identity import RoleName
from app.modules.audit.service import record_audit_event
from app.modules.talent_graph.service import (
    compute_skill_demand_analytics,
    discover_related_skills,
    get_subject_graph_profile,
    match_candidates_to_job_version,
    sync_full_talent_graph,
)
from app.schemas.talent_graph import (
    GraphSyncResponse,
    RelatedSkillDiscoveryResponse,
    RoleMatchResponse,
    SkillDemandAnalyticsResponse,
    SubjectGraphProfileOut,
)

router = APIRouter(prefix="/talent-graph", tags=["talent-graph"])


@router.post("/sync", response_model=GraphSyncResponse)
def sync_graph(
    limit_records: int = Query(default=5000, ge=10, le=100000),
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> GraphSyncResponse:
    res = sync_full_talent_graph(db, limit_records=limit_records, tenant_key=tenant_key)
    record_audit_event(
        db,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        action="TALENT_GRAPH_SYNCED",
        entity_type="talent_graph",
        entity_id="full_sync",
        metadata={"nodes_upserted": res.nodes_upserted, "edges_upserted": res.edges_upserted},
    )
    db.commit()
    return res


@router.get("/candidates/{subject_id}/profile", response_model=SubjectGraphProfileOut)
def read_subject_graph_profile(
    subject_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> SubjectGraphProfileOut:
    return get_subject_graph_profile(
        db,
        subject_id=subject_id,
        user_id=auth.user.id,
        roles=auth.roles,
        tenant_key=tenant_key,
    )


@router.get("/jobs/{job_version_id}/matches", response_model=RoleMatchResponse)
def get_job_role_matches(
    job_version_id: UUID,
    min_years: float | None = Query(default=None, ge=0.0, le=70.0),
    qualification: str | None = Query(default=None, max_length=150),
    provenance: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> RoleMatchResponse:
    return match_candidates_to_job_version(
        db,
        job_version_id=job_version_id,
        min_years=min_years,
        qualification=qualification,
        provenance=provenance,
        limit=limit,
        offset=offset,
    )


@router.get("/skills/{skill_name}/related", response_model=RelatedSkillDiscoveryResponse)
def get_related_skills(
    skill_name: str,
    _auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> RelatedSkillDiscoveryResponse:
    return discover_related_skills(db, skill_name=skill_name)


@router.get("/analytics/skill-demand", response_model=SkillDemandAnalyticsResponse)
def get_skill_demand_analytics(
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> SkillDemandAnalyticsResponse:
    return compute_skill_demand_analytics(db)
