import uuid
from datetime import UTC, datetime, timedelta

from fastapi import UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.storage import StorageBackend, StorageError, create_private_storage
from app.models.identity import Candidate, RoleName
from app.models.jobs import JobVersion
from app.models.voice import (
    VoiceConsentRecord,
    VoiceInterviewQuestion,
    VoiceResponse,
    VoiceRubricAssessment,
    VoiceTranscript,
)
from app.modules.audit.service import record_audit_event
from app.modules.background_jobs.service import enqueue_job
from app.modules.resumes.service import get_candidate_for_user
from app.modules.voice.evaluator import evaluate_content_rubric, get_stt_provider
from app.modules.voice.validator import (
    ALLOWED_AUDIO_EXTENSIONS,
    AudioValidationError,
    stream_and_validate_audio,
)
from app.schemas.voice import (
    VOICE_CONSENT_PURPOSE,
    TranscriptSegmentOut,
    VoiceConsentGrantIn,
    VoiceConsentOut,
    VoiceConsentRevokeIn,
    VoiceQuestionCreateIn,
    VoiceQuestionOut,
    VoiceResponseOut,
    VoiceRubricAssessmentOut,
    VoiceRubricCriterionScoreOut,
    VoiceRubricReviewIn,
    VoiceTranscriptCorrectionIn,
    VoiceTranscriptOut,
)


def get_audio_storage() -> StorageBackend:
    return create_private_storage(
        kind="audio",
        local_root=get_settings().audio_storage_root,
        allowed_extensions=ALLOWED_AUDIO_EXTENSIONS,
    )


def _consent_to_out(rec: VoiceConsentRecord) -> VoiceConsentOut:
    return VoiceConsentOut(
        id=rec.id,
        candidate_id=rec.candidate_id,
        job_version_id=rec.job_version_id,
        granted=rec.granted,
        consent_version=rec.consent_version,
        purpose=rec.purpose,
        granted_at=rec.granted_at,
        revoked_at=rec.revoked_at,
        created_at=rec.created_at,
    )


def _question_to_out(q: VoiceInterviewQuestion) -> VoiceQuestionOut:
    return VoiceQuestionOut(
        id=q.id,
        job_version_id=q.job_version_id,
        question_order=q.question_order,
        prompt_text=q.prompt_text,
        rubric_criteria=list(q.rubric_criteria_json or []),
        max_duration_seconds=q.max_duration_seconds,
        created_at=q.created_at,
    )


def _transcript_to_out(t: VoiceTranscript | None) -> VoiceTranscriptOut | None:
    if t is None:
        return None
    return VoiceTranscriptOut(
        id=t.id,
        voice_response_id=t.voice_response_id,
        stt_provider=t.stt_provider,
        stt_model_version=t.stt_model_version,
        original_text=t.original_text,
        segments=[TranscriptSegmentOut(**seg) for seg in (t.segments_json or [])],
        corrected_text=t.corrected_text,
        corrected_at=t.corrected_at,
        created_at=t.created_at,
    )


def _rubric_to_out(a: VoiceRubricAssessment | None) -> VoiceRubricAssessmentOut | None:
    if a is None:
        return None
    return VoiceRubricAssessmentOut(
        id=a.id,
        voice_response_id=a.voice_response_id,
        rubric_version=a.rubric_version,
        criterion_scores=[
            VoiceRubricCriterionScoreOut(**c) for c in (a.criterion_scores_json or [])
        ],
        total_score=a.total_score,
        max_total_score=a.max_total_score,
        review_status=a.review_status,  # type: ignore[arg-type]
        reviewed_at=a.reviewed_at,
        review_rationale=a.review_rationale,
        created_at=a.created_at,
    )


def _response_to_out(db: Session, resp: VoiceResponse) -> VoiceResponseOut:
    transcript = db.scalar(
        select(VoiceTranscript).where(VoiceTranscript.voice_response_id == resp.id)
    )
    rubric = db.scalar(
        select(VoiceRubricAssessment).where(VoiceRubricAssessment.voice_response_id == resp.id)
    )
    return VoiceResponseOut(
        id=resp.id,
        candidate_id=resp.candidate_id,
        job_version_id=resp.job_version_id,
        question_id=resp.question_id,
        consent_record_id=resp.consent_record_id,
        original_filename=resp.original_filename,
        detected_format=resp.detected_format,
        file_size_bytes=resp.file_size_bytes,
        sha256_checksum=resp.sha256_checksum,
        status=resp.status,
        retention_until=resp.retention_until,
        deleted_at=resp.deleted_at,
        created_at=resp.created_at,
        transcript=_transcript_to_out(transcript),
        rubric_assessment=_rubric_to_out(rubric),
    )


def grant_voice_consent(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    payload: VoiceConsentGrantIn,
) -> VoiceConsentOut:
    candidate = get_candidate_for_user(db, user_id)
    jv = db.get(JobVersion, payload.job_version_id)
    if jv is None or not jv.is_published:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "JOB_VERSION_NOT_FOUND",
            "Published job version not found.",
        )

    existing = db.scalar(
        select(VoiceConsentRecord).where(
            VoiceConsentRecord.candidate_id == candidate.id,
            VoiceConsentRecord.job_version_id == jv.id,
            VoiceConsentRecord.granted.is_(True),
            VoiceConsentRecord.revoked_at.is_(None),
        )
    )
    if existing is not None:
        return _consent_to_out(existing)

    now = datetime.now(UTC)
    rec = VoiceConsentRecord(
        id=uuid.uuid4(),
        candidate_id=candidate.id,
        job_version_id=jv.id,
        granted=True,
        consent_version=payload.consent_version,
        purpose=VOICE_CONSENT_PURPOSE,
        granted_at=now,
    )
    db.add(rec)
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_CONSENT_GRANTED",
        entity_type="voice_consent_record",
        entity_id=rec.id,
        metadata={"candidate_id": str(candidate.id), "job_version_id": str(jv.id)},
    )
    db.commit()
    db.refresh(rec)
    return _consent_to_out(rec)


def revoke_voice_consent(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    payload: VoiceConsentRevokeIn,
    storage: StorageBackend,
) -> dict[str, object]:
    candidate = get_candidate_for_user(db, user_id)
    active = db.scalar(
        select(VoiceConsentRecord).where(
            VoiceConsentRecord.candidate_id == candidate.id,
            VoiceConsentRecord.job_version_id == payload.job_version_id,
            VoiceConsentRecord.granted.is_(True),
            VoiceConsentRecord.revoked_at.is_(None),
        )
    )
    if active is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "CONSENT_NOT_FOUND",
            "No active voice consent record found for this job version.",
        )

    now = datetime.now(UTC)
    active.granted = False
    active.revoked_at = now

    responses = db.scalars(
        select(VoiceResponse).where(
            VoiceResponse.candidate_id == candidate.id,
            VoiceResponse.job_version_id == payload.job_version_id,
            VoiceResponse.deleted_at.is_(None),
        )
    ).all()

    keys_to_delete: list[tuple[uuid.UUID, str]] = []
    for resp in responses:
        if resp.storage_key:
            keys_to_delete.append((resp.id, resp.storage_key))
        resp.status = "DELETED"
        resp.deleted_at = now

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_CONSENT_REVOKED",
        entity_type="voice_consent_record",
        entity_id=active.id,
        metadata={
            "candidate_id": str(candidate.id),
            "job_version_id": str(payload.job_version_id),
            "responses_marked_deleted": len(responses),
        },
    )
    db.commit()

    for resp_id, key in keys_to_delete:
        try:
            storage.delete(key)
            row = db.get(VoiceResponse, resp_id)
            if row is not None:
                row.storage_key = None
                db.commit()
        except StorageError:
            enqueue_job(
                db,
                job_type="storage.delete_blob",
                idempotency_key=f"storage_delete:audio:{resp_id}",
                payload={"kind": "audio", "entity_id": str(resp_id), "storage_key": key},
            )
            db.commit()

    return {
        "status": "REVOKED",
        "consent_id": str(active.id),
        "responses_deleted": len(responses),
    }


def get_voice_consent_status(
    db: Session,
    *,
    user_id: uuid.UUID,
    job_version_id: uuid.UUID,
) -> VoiceConsentOut | None:
    candidate = get_candidate_for_user(db, user_id)
    rec = db.scalar(
        select(VoiceConsentRecord)
        .where(
            VoiceConsentRecord.candidate_id == candidate.id,
            VoiceConsentRecord.job_version_id == job_version_id,
        )
        .order_by(VoiceConsentRecord.created_at.desc())
    )
    return _consent_to_out(rec) if rec is not None else None


def create_voice_question(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    payload: VoiceQuestionCreateIn,
) -> VoiceQuestionOut:
    jv = db.get(JobVersion, payload.job_version_id)
    if jv is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_VERSION_NOT_FOUND", "Job version not found.")

    q = VoiceInterviewQuestion(
        id=uuid.uuid4(),
        job_version_id=jv.id,
        question_order=payload.question_order,
        prompt_text=payload.prompt_text.strip(),
        rubric_criteria_json=[c.model_dump() for c in payload.rubric_criteria],
        max_duration_seconds=payload.max_duration_seconds,
    )
    db.add(q)
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_QUESTION_CREATED",
        entity_type="voice_interview_question",
        entity_id=q.id,
        metadata={"job_version_id": str(jv.id)},
    )
    db.commit()
    db.refresh(q)
    return _question_to_out(q)


def list_voice_questions(db: Session, *, job_version_id: uuid.UUID) -> list[VoiceQuestionOut]:
    rows = db.scalars(
        select(VoiceInterviewQuestion)
        .where(VoiceInterviewQuestion.job_version_id == job_version_id)
        .order_by(VoiceInterviewQuestion.question_order.asc())
    ).all()
    return [_question_to_out(r) for r in rows]


async def upload_voice_response(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    job_version_id: uuid.UUID,
    question_id: uuid.UUID,
    file: UploadFile,
    storage: StorageBackend,
    transcript_hint: str | None = None,
) -> VoiceResponseOut:
    candidate = get_candidate_for_user(db, user_id)

    # Mandatory explicit consent gate (403 Forbidden if missing or revoked)
    consent = db.scalar(
        select(VoiceConsentRecord).where(
            VoiceConsentRecord.candidate_id == candidate.id,
            VoiceConsentRecord.job_version_id == job_version_id,
            VoiceConsentRecord.granted.is_(True),
            VoiceConsentRecord.revoked_at.is_(None),
        )
    )
    if consent is None:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "VOICE_CONSENT_REQUIRED",
            "Explicit voice assessment consent is required before uploading audio.",
        )

    question = db.get(VoiceInterviewQuestion, question_id)
    if question is None or question.job_version_id != job_version_id:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "VOICE_QUESTION_NOT_FOUND",
            "Interview question not found for this job version.",
        )

    settings = get_settings()
    try:
        validated = await stream_and_validate_audio(file, max_bytes=settings.audio_max_bytes)
    except AudioValidationError as exc:
        raise AppError(exc.status_code, exc.code, exc.message) from exc

    storage_key = f"{uuid.uuid4()}.{validated.detected_format}"
    try:
        storage.save_from_temp(validated.temp_path, storage_key)
    except StorageError as exc:
        validated.temp_path.unlink(missing_ok=True)
        raise AppError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "AUDIO_STORAGE_FAILED",
            "Failed to persist audio in private storage.",
        ) from exc

    resp = VoiceResponse(
        id=uuid.uuid4(),
        candidate_id=candidate.id,
        job_version_id=job_version_id,
        question_id=question.id,
        consent_record_id=consent.id,
        original_filename=validated.original_filename,
        detected_format=validated.detected_format,
        file_size_bytes=validated.file_size_bytes,
        sha256_checksum=validated.sha256_checksum,
        storage_key=storage_key,
        status="UPLOADED",
        retention_until=datetime.now(UTC) + timedelta(days=settings.voice_retention_days),
    )
    try:
        db.add(resp)
        db.flush()

        # If transcript_hint was provided, transcribe immediately for smooth workflow
        if transcript_hint and transcript_hint.strip():
            audio_bytes = storage.read_bytes(storage_key)
            stt = get_stt_provider().transcribe(
                audio_bytes,
                detected_format=validated.detected_format,
                transcript_hint=transcript_hint,
            )
            db.add(
                VoiceTranscript(
                    id=uuid.uuid4(),
                    voice_response_id=resp.id,
                    stt_provider=stt.stt_provider,
                    stt_model_version=stt.stt_model_version,
                    original_text=stt.text,
                    segments_json=stt.segments,
                )
            )
            resp.status = "TRANSCRIBED"

        record_audit_event(
            db,
            actor_id=user_id,
            actor_role=actor_role,
            action="VOICE_AUDIO_UPLOADED",
            entity_type="voice_response",
            entity_id=resp.id,
            metadata={
                "candidate_id": str(candidate.id),
                "job_version_id": str(job_version_id),
                "detected_format": validated.detected_format,
                "file_size_bytes": validated.file_size_bytes,
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        try:
            storage.delete(storage_key)
        except StorageError:
            pass
        raise

    db.refresh(resp)
    return _response_to_out(db, resp)


def _authorize_voice_response(
    db: Session,
    *,
    response_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
    owner_only: bool = False,
) -> VoiceResponse:
    resp = db.get(VoiceResponse, response_id)
    if resp is None or resp.deleted_at is not None or resp.status == "DELETED":
        raise AppError(
            status.HTTP_404_NOT_FOUND, "VOICE_RESPONSE_NOT_FOUND", "Voice response not found."
        )

    if not owner_only and (
        RoleName.ADMIN.value in roles
        or RoleName.RECRUITER.value in roles
        or RoleName.REVIEWER.value in roles
    ):
        return resp

    candidate = db.scalar(select(Candidate).where(Candidate.user_id == user_id))
    if candidate is None or resp.candidate_id != candidate.id:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "You do not have permission to access this voice response.",
        )
    return resp


def list_voice_responses(
    db: Session,
    *,
    user_id: uuid.UUID,
    roles: set[str],
    job_version_id: uuid.UUID | None = None,
) -> list[VoiceResponseOut]:
    stmt = (
        select(VoiceResponse)
        .where(VoiceResponse.deleted_at.is_(None))
        .order_by(VoiceResponse.created_at.desc())
    )
    if job_version_id is not None:
        stmt = stmt.where(VoiceResponse.job_version_id == job_version_id)

    if (
        RoleName.ADMIN.value not in roles
        and RoleName.RECRUITER.value not in roles
        and RoleName.REVIEWER.value not in roles
    ):
        candidate = get_candidate_for_user(db, user_id)
        stmt = stmt.where(VoiceResponse.candidate_id == candidate.id)

    rows = db.scalars(stmt).all()
    return [_response_to_out(db, r) for r in rows]


def read_private_voice_audio(
    db: Session,
    *,
    response_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    storage: StorageBackend,
) -> tuple[bytes, str]:
    resp = _authorize_voice_response(db, response_id=response_id, user_id=user_id, roles=roles)
    if not resp.storage_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "AUDIO_NOT_FOUND", "Audio file not available.")

    audio_bytes = storage.read_bytes(resp.storage_key)
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_AUDIO_ACCESSED",
        entity_type="voice_response",
        entity_id=resp.id,
        metadata={"candidate_id": str(resp.candidate_id)},
    )
    db.commit()
    media_types = {
        "wav": "audio/wav",
        "webm": "audio/webm",
        "ogg": "audio/ogg",
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
    }
    return audio_bytes, media_types.get(resp.detected_format, "application/octet-stream")


def transcribe_voice_response(
    db: Session,
    *,
    response_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    storage: StorageBackend,
    transcript_hint: str | None = None,
) -> VoiceTranscriptOut:
    resp = _authorize_voice_response(db, response_id=response_id, user_id=user_id, roles=roles)
    existing = db.scalar(
        select(VoiceTranscript).where(VoiceTranscript.voice_response_id == resp.id)
    )
    if existing is not None:
        return _transcript_to_out(existing)  # type: ignore[return-value]

    if not resp.storage_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "AUDIO_NOT_FOUND", "Audio file not available.")

    audio_bytes = storage.read_bytes(resp.storage_key)
    stt = get_stt_provider().transcribe(
        audio_bytes,
        detected_format=resp.detected_format,
        transcript_hint=transcript_hint,
    )
    transcript = VoiceTranscript(
        id=uuid.uuid4(),
        voice_response_id=resp.id,
        stt_provider=stt.stt_provider,
        stt_model_version=stt.stt_model_version,
        original_text=stt.text,
        segments_json=stt.segments,
    )
    db.add(transcript)
    resp.status = "TRANSCRIBED"
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_TRANSCRIBED",
        entity_type="voice_response",
        entity_id=resp.id,
        metadata={"stt_provider": stt.stt_provider, "stt_model_version": stt.stt_model_version},
    )
    db.commit()
    db.refresh(transcript)
    return _transcript_to_out(transcript)  # type: ignore[return-value]


def correct_voice_transcript(
    db: Session,
    *,
    response_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    payload: VoiceTranscriptCorrectionIn,
) -> VoiceTranscriptOut:
    resp = _authorize_voice_response(
        db, response_id=response_id, user_id=user_id, roles=roles, owner_only=True
    )
    transcript = db.scalar(
        select(VoiceTranscript).where(VoiceTranscript.voice_response_id == resp.id)
    )
    if transcript is None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "TRANSCRIPT_NOT_FOUND",
            "Voice response must be transcribed before correction.",
        )

    transcript.corrected_text = payload.corrected_text.strip()
    transcript.corrected_by_user_id = user_id
    transcript.corrected_at = datetime.now(UTC)
    resp.status = "CORRECTED"
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_TRANSCRIPT_CORRECTED",
        entity_type="voice_transcript",
        entity_id=transcript.id,
        metadata={"voice_response_id": str(resp.id)},
    )
    db.commit()
    db.refresh(transcript)
    return _transcript_to_out(transcript)  # type: ignore[return-value]


def assess_voice_response_rubric(
    db: Session,
    *,
    response_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> VoiceRubricAssessmentOut:
    resp = _authorize_voice_response(db, response_id=response_id, user_id=user_id, roles=roles)
    existing = db.scalar(
        select(VoiceRubricAssessment).where(VoiceRubricAssessment.voice_response_id == resp.id)
    )
    if existing is not None:
        return _rubric_to_out(existing)  # type: ignore[return-value]

    transcript = db.scalar(
        select(VoiceTranscript).where(VoiceTranscript.voice_response_id == resp.id)
    )
    if transcript is None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "TRANSCRIPT_REQUIRED",
            "Transcript must exist before rubric assessment.",
        )

    question = db.get(VoiceInterviewQuestion, resp.question_id)
    if question is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "VOICE_QUESTION_NOT_FOUND", "Question not found.")

    active_text = transcript.corrected_text or transcript.original_text
    scores, total, max_total = evaluate_content_rubric(
        transcript_text=active_text,
        segments=list(transcript.segments_json or []),
        rubric_criteria=list(question.rubric_criteria_json or []),
    )

    assessment = VoiceRubricAssessment(
        id=uuid.uuid4(),
        voice_response_id=resp.id,
        rubric_version="1.0.0",
        criterion_scores_json=scores,
        total_score=total,
        max_total_score=max_total,
        review_status="PENDING_REVIEW",
    )
    db.add(assessment)
    resp.status = "ASSESSED"
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_RUBRIC_ASSESSED",
        entity_type="voice_rubric_assessment",
        entity_id=assessment.id,
        metadata={
            "voice_response_id": str(resp.id),
            "total_score": total,
            "max_total_score": max_total,
        },
    )
    db.commit()
    db.refresh(assessment)
    return _rubric_to_out(assessment)  # type: ignore[return-value]


def review_voice_rubric_assessment(
    db: Session,
    *,
    response_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    payload: VoiceRubricReviewIn,
) -> VoiceRubricAssessmentOut:
    assessment = db.scalar(
        select(VoiceRubricAssessment).where(VoiceRubricAssessment.voice_response_id == response_id)
    )
    if assessment is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "VOICE_ASSESSMENT_NOT_FOUND",
            "Voice rubric assessment not found.",
        )

    if payload.action == "OVERRIDE":
        if payload.override_total_score is None:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "OVERRIDE_SCORE_REQUIRED",
                "override_total_score is required when overriding a rubric assessment.",
            )
        if payload.override_total_score > assessment.max_total_score:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "SCORE_EXCEEDS_MAX",
                "override_total_score cannot exceed max_total_score.",
            )
        assessment.total_score = payload.override_total_score
        assessment.review_status = "OVERRIDDEN"
    else:
        assessment.review_status = "APPROVED"

    assessment.reviewed_by_user_id = user_id
    assessment.reviewed_at = datetime.now(UTC)
    assessment.review_rationale = payload.review_rationale.strip()

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_RUBRIC_REVIEWED",
        entity_type="voice_rubric_assessment",
        entity_id=assessment.id,
        metadata={
            "voice_response_id": str(response_id),
            "review_status": assessment.review_status,
            "total_score": assessment.total_score,
        },
    )
    db.commit()
    db.refresh(assessment)
    return _rubric_to_out(assessment)  # type: ignore[return-value]


def delete_voice_response(
    db: Session,
    *,
    response_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    storage: StorageBackend,
) -> None:
    is_admin = RoleName.ADMIN.value in roles
    resp = _authorize_voice_response(
        db,
        response_id=response_id,
        user_id=user_id,
        roles=roles,
        owner_only=not is_admin,
    )
    key = resp.storage_key
    resp.status = "DELETED"
    resp.deleted_at = datetime.now(UTC)
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="VOICE_AUDIO_DELETED",
        entity_type="voice_response",
        entity_id=resp.id,
        metadata={"candidate_id": str(resp.candidate_id)},
    )
    db.commit()

    if key:
        try:
            storage.delete(key)
            resp.storage_key = None
            db.commit()
        except StorageError:
            enqueue_job(
                db,
                job_type="storage.delete_blob",
                idempotency_key=f"storage_delete:audio:{resp.id}",
                payload={"kind": "audio", "entity_id": str(resp.id), "storage_key": key},
            )
            db.commit()
