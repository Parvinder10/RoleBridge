import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

VOICE_CONSENT_PURPOSE = (
    "Audio recording and verbatim transcription strictly for job-related rubric evaluation. "
    "No emotion, accent, personality, or speaking-style inference is performed."
)


class VoiceConsentGrantIn(BaseModel):
    job_version_id: uuid.UUID
    consent_version: str = Field(default="1.0", max_length=32)


class VoiceConsentRevokeIn(BaseModel):
    job_version_id: uuid.UUID


class VoiceConsentOut(BaseModel):
    id: uuid.UUID
    candidate_id: uuid.UUID
    job_version_id: uuid.UUID
    granted: bool
    consent_version: str
    purpose: str
    granted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class RubricCriterionIn(BaseModel):
    criterion: str = Field(min_length=2, max_length=120)
    description: str = Field(min_length=2, max_length=500)
    expected_keywords: list[str] = Field(min_length=1, max_length=25)
    max_points: int = Field(default=5, ge=1, le=20)


class VoiceQuestionCreateIn(BaseModel):
    job_version_id: uuid.UUID
    question_order: int = Field(default=1, ge=1, le=50)
    prompt_text: str = Field(min_length=10, max_length=2000)
    rubric_criteria: list[RubricCriterionIn] = Field(min_length=1, max_length=10)
    max_duration_seconds: int = Field(default=180, ge=15, le=600)


class VoiceQuestionOut(BaseModel):
    id: uuid.UUID
    job_version_id: uuid.UUID
    question_order: int
    prompt_text: str
    rubric_criteria: list[dict]
    max_duration_seconds: int
    created_at: datetime


class TranscriptSegmentOut(BaseModel):
    start_sec: float
    end_sec: float
    text: str


class VoiceTranscriptOut(BaseModel):
    id: uuid.UUID
    voice_response_id: uuid.UUID
    stt_provider: str
    stt_model_version: str
    original_text: str
    segments: list[TranscriptSegmentOut]
    corrected_text: str | None
    corrected_at: datetime | None
    created_at: datetime


class VoiceTranscriptCorrectionIn(BaseModel):
    corrected_text: str = Field(min_length=1, max_length=20000)


class VoiceRubricCriterionScoreOut(BaseModel):
    criterion: str
    score: int
    max_points: int
    matched_keywords: list[str]
    evidence_quote: str | None
    start_sec: float | None
    end_sec: float | None


class VoiceRubricAssessmentOut(BaseModel):
    id: uuid.UUID
    voice_response_id: uuid.UUID
    rubric_version: str
    criterion_scores: list[VoiceRubricCriterionScoreOut]
    total_score: int
    max_total_score: int
    review_status: Literal["PENDING_REVIEW", "APPROVED", "OVERRIDDEN"]
    reviewed_at: datetime | None
    review_rationale: str | None
    advisory_notice: str = (
        "Content-only rubric assessment. No emotion, accent, or personality scoring. "
        "Advisory only; requires human review."
    )
    created_at: datetime


class VoiceRubricReviewIn(BaseModel):
    action: Literal["APPROVE", "OVERRIDE"]
    review_rationale: str = Field(min_length=10, max_length=2000)
    override_total_score: int | None = Field(default=None, ge=0, le=200)


class VoiceResponseOut(BaseModel):
    id: uuid.UUID
    candidate_id: uuid.UUID
    job_version_id: uuid.UUID
    question_id: uuid.UUID
    consent_record_id: uuid.UUID
    original_filename: str
    detected_format: str
    file_size_bytes: int
    sha256_checksum: str
    status: str
    retention_until: datetime | None
    deleted_at: datetime | None
    created_at: datetime
    transcript: VoiceTranscriptOut | None = None
    rubric_assessment: VoiceRubricAssessmentOut | None = None
