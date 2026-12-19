from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ResumeOut(BaseModel):
    """Sanitized resume upload metadata; never exposes storage_key or physical paths."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    candidate_id: UUID
    original_filename: str
    detected_file_type: str
    file_size_bytes: int
    sha256_checksum: str
    status: str
    is_active: bool
    failure_reason_code: str | None = None
    created_at: datetime
    updated_at: datetime
