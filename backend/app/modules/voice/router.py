from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth, require_roles
from app.core.rate_limit import enforce_rate_limit
from app.core.storage import StorageBackend
from app.models.identity import RoleName
from app.modules.voice.service import (
    assess_voice_response_rubric,
    correct_voice_transcript,
    create_voice_question,
    delete_voice_response,
    get_audio_storage,
    get_voice_consent_status,
    grant_voice_consent,
    list_voice_questions,
    list_voice_responses,
    read_private_voice_audio,
    review_voice_rubric_assessment,
    revoke_voice_consent,
    transcribe_voice_response,
    upload_voice_response,
)
from app.schemas.voice import (
    VoiceConsentGrantIn,
    VoiceConsentOut,
    VoiceConsentRevokeIn,
    VoiceQuestionCreateIn,
    VoiceQuestionOut,
    VoiceResponseOut,
    VoiceRubricAssessmentOut,
    VoiceRubricReviewIn,
    VoiceTranscriptCorrectionIn,
    VoiceTranscriptOut,
)

router = APIRouter(prefix="/voice", tags=["voice-assessments"])


@router.post("/consent", response_model=VoiceConsentOut, status_code=status.HTTP_201_CREATED)
def grant_consent(
    payload: VoiceConsentGrantIn,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> VoiceConsentOut:
    return grant_voice_consent(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
    )


@router.post("/consent/revoke")
def revoke_consent(
    payload: VoiceConsentRevokeIn,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_audio_storage),
) -> dict[str, object]:
    return revoke_voice_consent(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
        storage=storage,
    )


@router.get("/consent/{job_version_id}", response_model=VoiceConsentOut | None)
def read_consent_status(
    job_version_id: UUID,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> VoiceConsentOut | None:
    return get_voice_consent_status(
        db,
        user_id=auth.user.id,
        job_version_id=job_version_id,
    )


@router.post("/questions", response_model=VoiceQuestionOut, status_code=status.HTTP_201_CREATED)
def create_question(
    payload: VoiceQuestionCreateIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> VoiceQuestionOut:
    return create_voice_question(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
    )


@router.get("/questions/{job_version_id}", response_model=list[VoiceQuestionOut])
def get_questions(
    job_version_id: UUID,
    _auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> list[VoiceQuestionOut]:
    return list_voice_questions(db, job_version_id=job_version_id)


@router.post("/responses", response_model=VoiceResponseOut, status_code=status.HTTP_201_CREATED)
async def upload_audio_response(
    job_version_id: UUID = Form(...),
    question_id: UUID = Form(...),
    transcript_hint: str | None = Form(default=None),
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    _rl: None = Depends(enforce_rate_limit("upload")),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_audio_storage),
) -> VoiceResponseOut:
    return await upload_voice_response(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        job_version_id=job_version_id,
        question_id=question_id,
        file=file,
        storage=storage,
        transcript_hint=transcript_hint,
    )


@router.get("/responses", response_model=list[VoiceResponseOut])
def get_voice_responses(
    job_version_id: UUID | None = Query(default=None),
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> list[VoiceResponseOut]:
    return list_voice_responses(
        db,
        user_id=auth.user.id,
        roles=auth.roles,
        job_version_id=job_version_id,
    )


@router.get("/responses/{response_id}/audio")
def stream_private_audio(
    response_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_audio_storage),
) -> Response:
    audio_bytes, media_type = read_private_voice_audio(
        db,
        response_id=response_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        storage=storage,
    )
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/responses/{response_id}/transcribe", response_model=VoiceTranscriptOut)
def transcribe_response(
    response_id: UUID,
    transcript_hint: str | None = Query(default=None),
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_audio_storage),
) -> VoiceTranscriptOut:
    return transcribe_voice_response(
        db,
        response_id=response_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        storage=storage,
        transcript_hint=transcript_hint,
    )


@router.patch("/responses/{response_id}/transcript", response_model=VoiceTranscriptOut)
def patch_transcript(
    response_id: UUID,
    payload: VoiceTranscriptCorrectionIn,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE)),
    db: Session = Depends(get_db),
) -> VoiceTranscriptOut:
    return correct_voice_transcript(
        db,
        response_id=response_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        payload=payload,
    )


@router.post("/responses/{response_id}/assess", response_model=VoiceRubricAssessmentOut)
def assess_response(
    response_id: UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> VoiceRubricAssessmentOut:
    return assess_voice_response_rubric(
        db,
        response_id=response_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
    )


@router.post("/responses/{response_id}/review", response_model=VoiceRubricAssessmentOut)
def review_assessment(
    response_id: UUID,
    payload: VoiceRubricReviewIn,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> VoiceRubricAssessmentOut:
    return review_voice_rubric_assessment(
        db,
        response_id=response_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
    )


@router.delete("/responses/{response_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_voice_response(
    response_id: UUID,
    auth: AuthContext = Depends(require_roles(RoleName.CANDIDATE, RoleName.ADMIN)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_audio_storage),
) -> None:
    delete_voice_response(
        db,
        response_id=response_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        storage=storage,
    )
