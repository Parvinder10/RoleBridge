import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class GraphSyncResponse(BaseModel):
    nodes_upserted: int
    edges_upserted: int
    candidates_synced: int
    talent_records_synced: int
    jobs_synced: int


class GraphEdgeOut(BaseModel):
    id: uuid.UUID
    edge_type: str
    target_node_type: str
    target_label: str
    target_entity_id: uuid.UUID | None
    provenance_status: str
    source_system: str
    source_record_id: uuid.UUID | None
    confidence: float
    metadata: dict[str, Any]
    updated_at: datetime


class SubjectGraphProfileOut(BaseModel):
    subject_id: uuid.UUID
    subject_type: str
    label: str
    properties: dict[str, Any]
    skills: list[GraphEdgeOut]
    qualifications: list[GraphEdgeOut]
    experience: list[GraphEdgeOut]
    employers: list[GraphEdgeOut]
    projects: list[GraphEdgeOut]
    certifications: list[GraphEdgeOut]
    total_edges: int


class RoleFitCandidateOut(BaseModel):
    subject_id: uuid.UUID
    subject_type: str
    full_name: str
    current_title: str | None
    employer: str | None
    years_experience: float | None
    matched_required_skills: list[dict[str, Any]]
    related_skill_hints: list[dict[str, Any]]
    missing_required_skills: list[str]
    matched_preferred_skills: list[str]
    experience_match: dict[str, Any]
    qualification_match: dict[str, Any]
    fit_score: float
    provenance_summary: dict[str, int]
    explanation: str
    advisory_notice: str = (
        "Explainable role-fit graph insight. Related skills are advisory only "
        "and never satisfy strict required criteria."
    )


class RoleMatchResponse(BaseModel):
    job_version_id: uuid.UUID
    job_title: str
    total_candidates_evaluated: int
    items: list[RoleFitCandidateOut]


class RelatedSkillItemOut(BaseModel):
    skill_name: str
    relationship: str
    provenance_status: str
    co_occurrence_count: int


class RelatedSkillDiscoveryResponse(BaseModel):
    skill_name: str
    related_skills: list[RelatedSkillItemOut]


class SkillDemandItemOut(BaseModel):
    skill_name: str
    required_demand_count: int
    preferred_demand_count: int
    verified_or_explicit_supply: int
    extracted_supply: int
    total_supply: int
    supply_gap: int


class SkillDemandAnalyticsResponse(BaseModel):
    items: list[SkillDemandItemOut]
    top_employers: list[dict[str, Any]]
