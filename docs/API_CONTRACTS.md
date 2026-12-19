# RoleBridge — API Contracts

**Status:** Phase 0 Blueprint (Design Only)  
**Base Path:** `/api/v1`  
**Format:** JSON (`application/json`), except file uploads (`multipart/form-data`).  
**Auth:** HTTP-only session cookie (`rb_session`) + CSRF token header (`X-CSRF-Token` matching `rb_csrf` cookie) on mutating requests.

---

## 1. Standard Error Contract

All 4xx/5xx responses return:
```json
{
  "error": {
    "code": "STRING_ENUM_CODE",
    "message": "Human-readable description",
    "details": {},
    "request_id": "uuid"
  }
}
```
Common codes: `VALIDATION_ERROR` (400), `UNAUTHORIZED` (401), `FORBIDDEN` (403), `NOT_FOUND` (404), `CONFLICT` (409), `UNPROCESSABLE_ENTITY` (422), `RATE_LIMITED` (429), `INTERNAL_ERROR` (500).

---

## 2. Endpoints by Domain

### 2.1 Authentication (`/api/v1/auth`) — Implemented in Phase 1
- **`POST /auth/register`**
  - *Request:* `{ "email": "str", "password": "str (>=10 chars)", "full_name": "str" }` *(always assigns `CANDIDATE` role and creates separate `candidates` record)*
  - *Response (201):* `{ "user": { ... }, "csrf_token": "str" }` + `Set-Cookie: rb_session` (`HttpOnly`), `rb_csrf`
  - *Errors:* `409 EMAIL_EXISTS`, `400 VALIDATION_ERROR`.
- **`POST /auth/login`**
  - *Request:* `{ "email": "str", "password": "str" }`
  - *Response (200):* `{ "user": { ... }, "csrf_token": "str" }` + `Set-Cookie`
  - *Errors:* `401 INVALID_CREDENTIALS`.
- **`POST /auth/logout`** *(Requires `rb_session` + `X-CSRF-Token`)*
  - *Response (204):* Revokes `user_sessions` row and clears cookies.
- **`GET /auth/me`**
  - *Response (200):* Current authenticated `UserOut`.
- **`POST /auth/users/{user_id}/roles`** *(Role: `ADMIN`)*
  - *Request:* `{ "role": "ADMIN|RECRUITER|REVIEWER|CANDIDATE" }`
  - *Response (200):* Updated `UserOut`.

### 2.2 Jobs & Versioning (`/api/v1/jobs`)
- **`POST /jobs`** *(Role: `recruiter`, `admin`)*
  - *Request:* `{ "title": "str", "department": "str", "location": "str", "description_text": "str", "requirements": [{ "skill_id": "uuid?", "requirement_type": "skill|experience|education|certification|work_auth", "priority": "required|preferred", "min_years": 2.0, "specification": {} }] }`
  - *Response (201):* `{ "job_id": "uuid", "job_version_id": "uuid", "version_number": 1 }`
- **`POST /jobs/{job_id}/versions`** *(Role: `recruiter`, `admin`)*
  - *Request:* `{ "description_text": "str", "requirements": [...] }`
  - *Response (201):* `{ "job_id": "uuid", "job_version_id": "uuid", "version_number": 2 }`
- **`GET /jobs/{job_id}/versions/{version_id}`** *(Role: authenticated)*
  - *Response (200):* Full job version, requirements, and active eligibility rules.

### 2.3 Resumes & Candidate Profile (`/api/v1/candidates`)
- **`POST /candidates/{candidate_id}/resumes`** *(Role: `candidate` (self), `recruiter`)*
  - *Headers:* `Idempotency-Key: <uuid>`
  - *Request:* `multipart/form-data` (`file`: PDF or DOCX, max 10 MB)
  - *Response (202 Accepted):* `{ "resume_id": "uuid", "parse_status": "pending", "job_id": "uuid" }`
  - *Errors:* `400 VALIDATION_ERROR` (invalid magic bytes/type/corrupt), `413 PAYLOAD_TOO_LARGE`, `403 FORBIDDEN`.
- **`GET /candidates/{candidate_id}/resumes/{resume_id}/status`** *(Role: `candidate` (self), `recruiter`)*
  - *Response (200):* `{ "resume_id": "uuid", "parse_status": "completed|failed", "page_count": 2, "parse_error": null }`
- **`GET /candidates/{candidate_id}/profile`** *(Role: `candidate` (self), `recruiter`, `hiring_manager`)*
  - *Response (200):* Extracted work history, education, skills (`direct` vs `inferred`), and `evidence` array (`page_number`, `raw_snippet`, `confidence`).
- **`PATCH /candidates/{candidate_id}/profile/corrections`** *(Role: `candidate` (self), `recruiter`)*
  - *Request:* `{ "field_path": "work_history[0].end_date", "corrected_value": "2025-06", "reason": "Date was on page 2 header" }`
  - *Response (200):* `{ "updated_field": "str", "source": "human_corrected", "audit_event_id": "uuid" }`

### 2.4 Deterministic Eligibility (`/api/v1/eligibility`)
- **`POST /jobs/{job_version_id}/eligibility/evaluate`** *(Role: `recruiter`, `admin`)*
  - *Request:* `{ "candidate_ids": ["uuid"] }` *(empty/omitted triggers async batch for all applicants)*
  - *Response (200 sync / 202 async):*
    ```json
    {
      "job_version_id": "uuid",
      "results": [
        {
          "candidate_id": "uuid",
          "overall_status": "INSUFFICIENT_EVIDENCE",
          "rule_results": [
            {
              "rule_id": "uuid",
              "rule_version": 1,
              "status": "INSUFFICIENT_EVIDENCE",
              "evidence_ids_used": ["uuid"],
              "missing_information": ["experience_duration_for_python"],
              "explanation": "Python is listed on page 1, but start/end dates are missing."
            }
          ]
        }
      ]
    }
    ```

### 2.5 Hybrid Retrieval & Ranking (`/api/v1/retrieval`)
- **`POST /jobs/{job_version_id}/retrieve`** *(Role: `recruiter`, `hiring_manager`)*
  - *Request:*
    ```json
    {
      "mode": "hybrid",
      "top_k": 20,
      "filters": { "eligibility_status": ["ELIGIBLE", "INSUFFICIENT_EVIDENCE"] },
      "weights": { "bm25": 0.35, "vector": 0.45, "skill_match": 0.20 },
      "enable_rerank": false
    }
    ```
  - *Response (200):*
    ```json
    {
      "retrieval_run_id": "uuid",
      "mode": "hybrid",
      "latency_ms": 142,
      "candidates": [
        {
          "candidate_id": "uuid",
          "rank": 1,
          "scores": { "bm25": 0.72, "vector": 0.81, "final": 0.77 },
          "explanation": {
            "matched_skills": [{ "canonical_name": "PostgreSQL", "source": "direct", "evidence_id": "uuid" }],
            "evidence_snippets": [{ "evidence_id": "uuid", "page_number": 1, "snippet": "..." }]
          }
        }
      ]
    }
    ```

### 2.6 Consent-Based Voice Assessment (`/api/v1/voice`)
- **`POST /voice/consent`** *(Role: `candidate`)*
  - *Request:* `{ "candidate_id": "uuid", "job_version_id": "uuid", "consent_types": ["voice_recording", "stt_processing", "rubric_assessment"], "granted": true, "policy_version": "2026-v1" }`
  - *Response (201):* `{ "consent_record_id": "uuid", "granted": true, "granted_at": "iso8601" }`
- **`POST /voice/sessions`** *(Role: `candidate`)*
  - *Request:* `{ "candidate_id": "uuid", "job_version_id": "uuid" }`
  - *Response (201):* `{ "session_id": "uuid", "questions": [{ "question_id": "uuid", "prompt_text": "str" }] }`
  - *Errors:* `403 FORBIDDEN` if no active `consent_record` (`granted = true`).
- **`POST /voice/sessions/{session_id}/responses`** *(Role: `candidate`)*
  - *Request:* `multipart/form-data` (`question_id`: uuid, `audio`: webm/wav/mp3, max 25 MB)
  - *Response (202):* `{ "response_id": "uuid", "status": "transcribing" }`
  - *Errors:* `403 FORBIDDEN` if consent revoked.
- **`PATCH /voice/responses/{response_id}/transcript`** *(Role: `candidate`)*
  - *Request:* `{ "corrected_transcript": "str" }`
  - *Response (200):* `{ "response_id": "uuid", "status": "updated" }`
- **`GET /voice/responses/{response_id}/audio`** *(Role: `candidate` (self), `recruiter`, `admin`)*
  - *Response (200):* Authenticated audio stream from private storage (`StorageBackend`). Verifies active consent and emits an `audit_events` access record on every read.
  - *Errors:* `403 FORBIDDEN` if unauthorized or consent revoked, `404 NOT_FOUND` if deleted/expired.
- **`DELETE /voice/sessions/{session_id}`** *(Role: `candidate`, `admin`)*
  - *Response (200):* `{ "session_id": "uuid", "status": "deleted", "audit_event_id": "uuid" }`

### 2.7 Human Review, Audit & Job Queue (`/api/v1/reviews`, `/api/v1/audit`, `/api/v1/admin/jobs`)
- **`POST /reviews`** *(Role: `recruiter`, `hiring_manager`)*
  - *Request:* `{ "candidate_id": "uuid", "job_version_id": "uuid", "target_type": "eligibility_override|ranking_adjustment|voice_review|final_shortlist", "target_id": "uuid", "new_decision": "ELIGIBLE|REVIEWED|...", "reason_code": "VERIFIED_PORTFOLIO", "rationale": "Verified 4 years Python via GitHub & candidate clarification." }`
  - *Response (201):* `{ "review_id": "uuid", "audit_event_id": "uuid" }`
  - *Errors:* `400 VALIDATION_ERROR` if `rationale` is empty.
- **`GET /audit/events`** *(Role: `admin`, `recruiter` scoped to own jobs)*
  - *Query:* `entity_type`, `entity_id`, `limit`, `cursor`
  - *Response (200):* Paginated immutable audit records.
- **`GET /admin/jobs/{background_job_id}`** *(Role: `admin`, `recruiter` for own uploads)*
  - *Response (200):* `{ "id": "uuid", "job_type": "str", "status": "queued|running|succeeded|failed|dead_letter", "attempts": 1, "max_attempts": 3, "locked_by": "worker-1", "lease_expires_at": "iso8601", "last_error": "str|null" }`
