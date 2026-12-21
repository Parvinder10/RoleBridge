import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class BackgroundJobOut(BaseModel):
    id: uuid.UUID
    job_type: str
    idempotency_key: str | None
    payload_json: dict[str, Any]
    status: str
    priority: int
    attempts: int
    max_attempts: int
    run_after: datetime
    locked_by: str | None
    lease_expires_at: datetime | None
    last_error: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BackgroundJobListResponse(BaseModel):
    items: list[BackgroundJobOut]
    counts: dict[str, int]
    stale_pending_count: int = 0
    worker_inline_fallback_enabled: bool = False


class BackgroundJobDrainOut(BaseModel):
    processed: int
    remaining_pending: int


class AsyncExtractionAcceptedResponse(BaseModel):
    job_id: uuid.UUID
    resume_id: uuid.UUID
    status: str
    message: str
