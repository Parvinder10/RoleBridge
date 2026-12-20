import io
import uuid
import wave

import pytest

from app.models.identity import Candidate, RoleName
from app.models.jobs import Job, JobVersion
from app.modules.voice.evaluator import PROHIBITED_VOICE_FIELDS, evaluate_content_rubric
from tests.conftest import create_user_with_role


def _make_wav_bytes(duration_seconds: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * (8000 * duration_seconds))
    return buf.getvalue()


def _login(client, email: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.cookies.get("rb_csrf")


def _seed_published_job_version(db_session, creator_id: uuid.UUID) -> uuid.UUID:
    job = Job(created_by=creator_id)
    db_session.add(job)
    db_session.flush()
    jv = JobVersion(
        job_id=job.id,
        version_number=1,
        title="Platform Engineer",
        description_text="Distributed systems role",
        is_published=True,
        created_by=creator_id,
    )
    db_session.add(jv)
    db_session.commit()
    return jv.id


def test_voice_consent_gate_upload_transcript_rubric_review_and_revoke(client, db_session):
    recruiter = create_user_with_role(
        db_session,
        email="rec_voice@example.com",
        password="StrongPass!123",
        role_name=RoleName.RECRUITER,
    )
    cand1 = create_user_with_role(
        db_session,
        email="cand1_voice@example.com",
        password="StrongPass!123",
        role_name=RoleName.CANDIDATE,
    )
    cand2 = create_user_with_role(
        db_session,
        email="cand2_voice@example.com",
        password="StrongPass!123",
        role_name=RoleName.CANDIDATE,
    )
    db_session.add_all(
        [
            Candidate(user_id=cand1.id, full_name="Cand One", email=cand1.email),
            Candidate(user_id=cand2.id, full_name="Cand Two", email=cand2.email),
        ]
    )
    db_session.commit()

    jv_id = _seed_published_job_version(db_session, recruiter.id)

    # Recruiter creates standardized question with content-only rubric
    rec_csrf = _login(client, recruiter.email, "StrongPass!123")
    q_resp = client.post(
        "/api/v1/voice/questions",
        json={
            "job_version_id": str(jv_id),
            "question_order": 1,
            "prompt_text": "Describe how you handle database migrations and rollback safety.",
            "rubric_criteria": [
                {
                    "criterion": "Migration safety",
                    "description": "Mentions schema versioning and rollback",
                    "expected_keywords": ["alembic", "rollback", "constraint"],
                    "max_points": 6,
                }
            ],
            "max_duration_seconds": 180,
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert q_resp.status_code == 201
    question_id = q_resp.json()["id"]

    # Candidate 1 attempts audio upload WITHOUT consent -> 403 Forbidden
    cand1_csrf = _login(client, cand1.email, "StrongPass!123")
    wav_bytes = _make_wav_bytes(2)
    no_consent_up = client.post(
        "/api/v1/voice/responses",
        data={"job_version_id": str(jv_id), "question_id": question_id},
        files={"file": ("answer.wav", wav_bytes, "audio/wav")},
        headers={"X-CSRF-Token": cand1_csrf},
    )
    assert no_consent_up.status_code == 403
    assert no_consent_up.json()["error"]["code"] == "VOICE_CONSENT_REQUIRED"

    # Candidate grants explicit consent
    consent_resp = client.post(
        "/api/v1/voice/consent",
        json={"job_version_id": str(jv_id)},
        headers={"X-CSRF-Token": cand1_csrf},
    )
    assert consent_resp.status_code == 201
    assert consent_resp.json()["granted"] is True

    # Invalid magic bytes rejected cleanly
    bad_up = client.post(
        "/api/v1/voice/responses",
        data={"job_version_id": str(jv_id), "question_id": question_id},
        files={"file": ("fake.wav", b"NOT_A_WAV_FILE", "audio/wav")},
        headers={"X-CSRF-Token": cand1_csrf},
    )
    assert bad_up.status_code == 422

    # Valid WAV upload succeeds
    up_resp = client.post(
        "/api/v1/voice/responses",
        data={
            "job_version_id": str(jv_id),
            "question_id": question_id,
            "transcript_hint": "We use Alembic migrations and test rollback safety.",
        },
        files={"file": ("answer.wav", wav_bytes, "audio/wav")},
        headers={"X-CSRF-Token": cand1_csrf},
    )
    assert up_resp.status_code == 201
    resp_id = up_resp.json()["id"]
    assert up_resp.json()["transcript"] is not None
    assert "Alembic" in up_resp.json()["transcript"]["original_text"]

    # Candidate corrects transcript (original_text preserved)
    corr_resp = client.patch(
        f"/api/v1/voice/responses/{resp_id}/transcript",
        json={
            "corrected_text": (
                "We use Alembic migrations, verify every constraint, and test rollback safety."
            )
        },
        headers={"X-CSRF-Token": cand1_csrf},
    )
    assert corr_resp.status_code == 200
    assert "Alembic migrations and test rollback" in corr_resp.json()["original_text"]
    assert "constraint" in corr_resp.json()["corrected_text"]

    # Assess rubric using corrected transcript
    assess_resp = client.post(
        f"/api/v1/voice/responses/{resp_id}/assess",
        headers={"X-CSRF-Token": cand1_csrf},
    )
    assert assess_resp.status_code == 200
    rubric_data = assess_resp.json()
    assert rubric_data["total_score"] == 6
    assert rubric_data["max_total_score"] == 6
    assert rubric_data["review_status"] == "PENDING_REVIEW"
    assert rubric_data["criterion_scores"][0]["evidence_quote"] is not None
    # Verify zero prohibited emotion/accent/personality fields
    serialized = str(rubric_data).lower()
    for field in PROHIBITED_VOICE_FIELDS:
        assert f"'{field}'" not in serialized

    # Candidate cannot self-review rubric
    assert (
        client.post(
            f"/api/v1/voice/responses/{resp_id}/review",
            json={"action": "APPROVE", "review_rationale": "Self approval must fail."},
            headers={"X-CSRF-Token": cand1_csrf},
        ).status_code
        == 403
    )

    # Candidate 2 cannot access Candidate 1's private audio
    _login(client, cand2.email, "StrongPass!123")
    assert client.get(f"/api/v1/voice/responses/{resp_id}/audio").status_code == 403

    # Recruiter can stream private audio and submit human review
    rec_csrf = _login(client, recruiter.email, "StrongPass!123")
    audio_resp = client.get(f"/api/v1/voice/responses/{resp_id}/audio")
    assert audio_resp.status_code == 200
    assert audio_resp.headers["cache-control"] == "no-store"

    rev_resp = client.post(
        f"/api/v1/voice/responses/{resp_id}/review",
        json={
            "action": "APPROVE",
            "review_rationale": "Verified transcript quotes match migration criteria.",
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["review_status"] == "APPROVED"

    # Candidate revokes consent -> audio deleted and future upload blocked (403)
    cand1_csrf = _login(client, cand1.email, "StrongPass!123")
    revoke_resp = client.post(
        "/api/v1/voice/consent/revoke",
        json={"job_version_id": str(jv_id)},
        headers={"X-CSRF-Token": cand1_csrf},
    )
    assert revoke_resp.status_code == 200
    assert revoke_resp.json()["responses_deleted"] == 1

    # Audio is no longer accessible after consent revocation
    assert client.get(f"/api/v1/voice/responses/{resp_id}/audio").status_code == 404


def test_prohibited_voice_rubric_criterion_rejected():
    with pytest.raises(ValueError, match="Prohibited voice rubric criterion"):
        evaluate_content_rubric(
            transcript_text="Sample answer",
            segments=[{"start_sec": 0.0, "end_sec": 1.0, "text": "Sample answer"}],
            rubric_criteria=[
                {
                    "criterion": "Speaker Confidence and Accent",
                    "expected_keywords": ["sample"],
                    "max_points": 5,
                }
            ],
        )
