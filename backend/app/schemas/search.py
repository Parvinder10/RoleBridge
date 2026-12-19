from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CandidateSearchRequest(BaseModel):
    query_text: str = Field(default="", max_length=1000)
    mode: Literal["hybrid", "lexical", "semantic"] = "hybrid"
    required_skills: list[str] = Field(default_factory=list, max_length=30)
    preferred_skills: list[str] = Field(default_factory=list, max_length=30)
    education_keyword: str | None = Field(default=None, max_length=120)
    certification_keyword: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0)


class ParsedQueryOut(BaseModel):
    required_skills: list[str]
    preferred_skills: list[str]
    education_terms: list[str]
    certification_terms: list[str]


class MatchedSkillSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    original_text: str
    normalized_name: str
    evidence_type: str
    review_status: str
    evidence_block_id: UUID
    source_snippet: str


class RelevantEntrySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    entry_type: str
    title: str | None
    organization: str | None
    start_date_text: str | None
    end_date_text: str | None
    review_status: str
    evidence_block_id: UUID
    source_snippet: str


class SearchEvidenceRef(BaseModel):
    target_type: Literal["skill", "entry"]
    target_id: UUID
    evidence_block_id: UUID
    resume_id: UUID
    source_snippet: str
    review_status: str
    evidence_type: str


class CandidateSearchResultOut(BaseModel):
    rank: int
    candidate_id: UUID
    full_name: str
    resume_id: UUID
    profile_extraction_id: UUID
    lexical_score: float | None = None
    lexical_rank: int | None = None
    semantic_score: float | None = None
    semantic_rank: int | None = None
    rrf_score: float
    matched_required_skills: list[MatchedSkillSummary] = Field(default_factory=list)
    matched_preferred_skills: list[MatchedSkillSummary] = Field(default_factory=list)
    relevant_entries: list[RelevantEntrySummary] = Field(default_factory=list)
    evidence_references: list[SearchEvidenceRef] = Field(default_factory=list)
    explanation_text: str


class CandidateSearchResponse(BaseModel):
    search_run_id: UUID
    mode: str
    semantic_available: bool
    semantic_status: str
    parsed_query: ParsedQueryOut
    total_count: int
    limit: int
    offset: int
    latency_ms: int
    results: list[CandidateSearchResultOut]


class SearchHealthOut(BaseModel):
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int
    semantic_available: bool
    indexed_candidates_count: int
