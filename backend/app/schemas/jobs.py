from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SkillTaxonomyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    canonical_name: str
    category: str
    onet_element_id: str | None
    source_dataset: str
    source_version: str


class JobRequirementIn(BaseModel):
    skill_id: UUID | None = None
    requirement_type: Literal["skill", "experience", "education", "certification", "work_auth"]
    priority: Literal["required", "preferred"]
    label: str = Field(min_length=1, max_length=255)
    min_years: float | None = Field(default=None, ge=0, le=50)
    specification: dict[str, Any] = Field(default_factory=dict)


class JobRequirementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    skill_id: UUID | None
    requirement_type: str
    priority: str
    label: str
    min_years: float | None
    specification: dict[str, Any]


class JobCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    department: str | None = Field(default=None, max_length=150)
    location: str | None = Field(default=None, max_length=150)
    description_text: str = Field(min_length=10)
    requirements: list[JobRequirementIn] = Field(default_factory=list)


class JobVersionUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    department: str | None = Field(default=None, max_length=150)
    location: str | None = Field(default=None, max_length=150)
    description_text: str | None = Field(default=None, min_length=10)
    requirements: list[JobRequirementIn] | None = None


class JobVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    version_number: int
    title: str
    department: str | None
    location: str | None
    description_text: str
    is_published: bool
    created_by: UUID
    updated_by: UUID | None
    published_by: UUID | None
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None
    requirements: list[JobRequirementOut] = Field(default_factory=list)


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_by: UUID
    status: str
    created_at: datetime
    latest_version: JobVersionOut | None = None
    published_version: JobVersionOut | None = None
