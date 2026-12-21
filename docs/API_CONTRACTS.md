# RoleBridge — API Contracts

**Document Scope:** API Specification (Implemented endpoints and planned extensions)  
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

### 2.1 Authentication (`/api/v1/auth`) — Available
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

### 2.3 Resumes & Candidate Profile (`/api/v1/resumes` — Available)
- **`POST /api/v1/resumes`** *(Role: `CANDIDATE`, requires `X-CSRF-Token`)*
  - *Request:* `multipart/form-data` (`file`: PDF or DOCX, max 10 MB, max 5 active uploads)
  - *Response (201 Created):* Sanitized `ResumeOut` (`id`, `candidate_id`, `original_filename`, `detected_file_type`, `file_size_bytes`, `sha256_checksum`, `status`, `is_active`, `created_at`, `updated_at`). Never exposes `storage_key` or physical paths.
  - *Errors:* `400` (`UNSUPPORTED_FILE_EXTENSION`, `UNSUPPORTED_MIME_TYPE`, `EMPTY_FILE`, `INVALID_PDF_SIGNATURE`, `MALFORMED_PDF`, `INVALID_DOCX_SIGNATURE`, `MALFORMED_DOCX`, `UNSAFE_DOCX_ARCHIVE`, `MACRO_DOCX_UNSUPPORTED`, `UNSAFE_DOCX_XML`), `409` (`DUPLICATE_RESUME`, `MAX_RESUMES_EXCEEDED`), `413` (`FILE_TOO_LARGE`), `422` (`ENCRYPTED_PDF_UNSUPPORTED`, `ENCRYPTED_DOCX_UNSUPPORTED`).
- **`GET /api/v1/resumes`** *(Role: `CANDIDATE`)*
  - *Response (200):* List of authenticated candidate's validated, non-deleted `ResumeOut` records.
- **`GET /api/v1/resumes/{resume_id}`** *(Role: `CANDIDATE` owner, or `RECRUITER`/`REVIEWER`/`ADMIN`)*
  - *Response (200):* `ResumeOut`. Cross-candidate access returns `403 FORBIDDEN`.
- **`POST /api/v1/resumes/{resume_id}/activate`** *(Role: `CANDIDATE` owner, requires `X-CSRF-Token`)*
  - *Response (200):* Marks resume active and deactivates prior active resume atomically.
- **`DELETE /api/v1/resumes/{resume_id}`** *(Role: `CANDIDATE` owner, requires `X-CSRF-Token`)*
  - *Response (204):* Idempotently removes file from private `StorageBackend` and marks DB row `DELETED`. Returns `500 STORAGE_DELETE_FAILED` if storage deletion fails.
- **`POST /api/v1/resumes/{resume_id}/extract?force=false`** *(Role: `CANDIDATE` owner, `RECRUITER`, `ADMIN`, requires `X-CSRF-Token`)*
  - *Response (200):* `ResumeExtractionOut` (`status`: `COMPLETED` or `FAILED` with `error_code` such as `NO_EXTRACTABLE_TEXT` or `CORRUPT_DOCUMENT`). Idempotent when `force=false` and latest is `COMPLETED`.
- **`GET /api/v1/resumes/{resume_id}/extractions`** *(Role: `CANDIDATE` owner, `RECRUITER`, `REVIEWER`, `ADMIN`)*
  - *Response (200):* List of `ResumeExtractionOut` versions newest-first.
- **`GET /api/v1/resumes/{resume_id}/evidence`** *(Role: `CANDIDATE` owner, `RECRUITER`, `REVIEWER`, `ADMIN`)*
  - *Response (200):* `ResumeEvidenceOut` containing latest `COMPLETED` extraction and `blocks` (`raw_text`, `page_number` for PDF or `null` for DOCX, and `latest_correction`).
- **`POST /api/v1/resumes/{resume_id}/evidence/{block_id}/corrections`** *(Role: `CANDIDATE` owner, requires `X-CSRF-Token`)*
  - *Request:* `{ "corrected_text": "str", "reason": "str?" }`
  - *Response (201):* `EvidenceCorrectionOut`. Original `raw_text` remains immutable.
- **`POST /api/v1/resumes/{resume_id}/profile/extract?force=false`** *(Role: `CANDIDATE` owner, `RECRUITER`, `ADMIN`, requires `X-CSRF-Token`)*
  - *Response (200):* `ProfileExtractionOut` (idempotent when `force=false` and latest `COMPLETED` exists for current text extraction).
- **`GET /api/v1/profiles/me`** *(Role: `CANDIDATE`)* & **`GET /api/v1/profiles/{candidate_id}`** *(Role: `CANDIDATE` owner, `RECRUITER`, `REVIEWER`, `ADMIN`)*
  - *Query:* `resume_id`, `limit` (1–200), `offset` (>=0)
  - *Response (200):* `StructuredProfileOut` (`skills`, `education`, `experience`, `projects`, `certifications`, each linked to `evidence_block_id` and `source_snippet`).
- **`GET /api/v1/profiles/me/extractions`** *(Role: `CANDIDATE`)*
  - *Response (200):* Paginated `ProfileExtractionOut` history.
- **`GET /api/v1/profiles/items/{target_type}/{target_id}/evidence`** *(Role: `CANDIDATE` owner, `RECRUITER`, `REVIEWER`, `ADMIN`)*
  - *Response (200):* `ProfileItemEvidenceOut` (`source_snippet`, `block_raw_text`, `page_number`, `correction_history`).
- **`POST /api/v1/profiles/skills/{skill_id}/correct`** & **`POST /api/v1/profiles/entries/{entry_id}/correct`** *(Role: `CANDIDATE` owner, requires `X-CSRF-Token`)*
  - *Request:* `{ "action": "CORRECTED|CONFIRMED", ... }`
  - *Response (200):* Updated item with `ProfileFieldCorrectionOut` appended.

### 2.4 Evidence-Based Candidate Assessment (`/api/v1/assessments`)
- **`POST /api/v1/assessments/evaluate`** *(Role: `RECRUITER`, `REVIEWER`, `ADMIN`; requires `X-CSRF-Token`)*
  - *Request:* `{ "job_version_id": "uuid", "candidate_id": "uuid", "force": false }`
  - *Response (200 if `idempotent_reused`, 201 if new version):* `CandidateAssessmentOut` with `overall_status`, `human_review_status`, `review_version`, `criterion_results`, and `reviews`.
  - *Errors:* `409 JOB_VERSION_NOT_PUBLISHED`, `409 RESUME_REQUIRED`, `409 PROFILE_EXTRACTION_REQUIRED`.
- **`GET /api/v1/assessments`** *(Role: `RECRUITER`, `REVIEWER`, `ADMIN`)* — paginated list filtered by optional `job_version_id` and `candidate_id`.
- **`GET /api/v1/assessments/me`** *(Role: `CANDIDATE`)* — candidate-safe list (`CandidateAssessmentPublicOut`; excludes `internal_explanation` and `reviews`).
- **`GET /api/v1/assessments/{assessment_id}`** *(Role: `RECRUITER`, `REVIEWER`, `ADMIN`, or `CANDIDATE` owner)* — staff receive `CandidateAssessmentOut`; candidate owner receives `CandidateAssessmentPublicOut`; non-owner candidate receives `403 FORBIDDEN`.
- **`POST /api/v1/assessments/{assessment_id}/review`** *(Role: `RECRUITER`, `REVIEWER`, `ADMIN`; requires `X-CSRF-Token`)*
  - *Request:* `{ "expected_review_version": 1, "action": "APPROVED|HOLD|OVERRIDDEN", "new_decision": "...", "reason_code": "str", "rationale": "str (>=10 chars)" }`
  - *Errors:* `409 REVIEW_CONFLICT` on stale `expected_review_version`, `409 INVALID_REVIEW_TRANSITION`, `422 OVERRIDE_MUST_DIFFER`.

### 2.5 Candidate Search & Evidence-Backed Ranking (`/api/v1/search`)
- **`POST /api/v1/search/candidates`** *(Role: `RECRUITER`, `REVIEWER`, `ADMIN`; `CANDIDATE` receives `403 FORBIDDEN`)*
  - *Request:*
    ```json
    {
      "query_text": "Python backend developer with PostgreSQL and FastAPI, preferably k8s",
      "mode": "hybrid",
      "required_skills": ["Python"],
      "preferred_skills": ["Kubernetes"],
      "education_keyword": "Computer Science",
      "certification_keyword": null,
      "limit": 20,
      "offset": 0
    }
    ```
  - *Response (200):* Returns `search_run_id`, `mode`, `semantic_available`, `semantic_status`, `parsed_query`, `total_count`, `limit`, `offset`, `latency_ms`, and `results[]` containing `rank`, `candidate_id`, `full_name`, `resume_id`, `profile_extraction_id`, `lexical_score`, `lexical_rank`, `semantic_score`, `semantic_rank`, `rrf_score`, `matched_required_skills`, `matched_preferred_skills`, `relevant_entries`, `evidence_references`, and `explanation_text`.
  - *Errors:* `400 EMPTY_SEARCH_QUERY` if `query_text` is blank and no structured filters are provided; `403 FORBIDDEN` for `CANDIDATE`; `422` for oversized `query_text` (`>1000` chars) or invalid pagination.
- **`GET /api/v1/search/health`** *(Role: `RECRUITER`, `REVIEWER`, `ADMIN`)*
  - *Response (200):* `{ "embedding_provider": "hashing_384", "embedding_model": "rolebridge-hash-384", "embedding_dimension": 384, "semantic_available": true, "indexed_candidates_count": 0 }`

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

### 2.7 Audit, Background Queue, & Health Operations (`/api/v1/audit`, `/api/v1/background-jobs`, `/api/v1/health`)
- **`POST /assessments/{assessment_id}/review`** *(Role: `RECRUITER`, `REVIEWER`, `ADMIN`; requires `X-CSRF-Token`)*
  - *Request:* `{ "expected_review_version": 1, "action": "APPROVED|HOLD|OVERRIDDEN", "new_decision": "ELIGIBLE|NOT_ELIGIBLE|INSUFFICIENT_EVIDENCE", "reason_code": "VERIFIED_PORTFOLIO", "rationale": "Verified 4 years Python via portfolio and clarification." }`
  - *Response (200):* Updated `CandidateAssessmentOut` with appended `assessment_reviews` record and audit event.
- **`GET /audit/events`** *(Role: `ADMIN`, `RECRUITER`, `REVIEWER`)*
  - *Query:* `entity_type`, `entity_id`, `limit`
  - *Response (200):* Paginated immutable `AuditEventOut` records.
- **`GET /background-jobs`**, **`POST /background-jobs/{job_id}/retry`**, & **`POST /background-jobs/drain`** *(Role: `ADMIN`)*
  - List queued/dead-letter jobs alongside `stale_pending_count`, retry `DEAD_LETTER` jobs, or drain runnable `PENDING` jobs when no worker daemon is active.
- **`GET /health/live`**, **`GET /health/ready`**, & **`GET /health/metrics`**
  - Process liveness (`live`), DB readiness (`ready`), and `ADMIN`/`RECRUITER`-restricted operational metrics (`api`, `worker_jobs`, `stale_pending_count`, `worker_inline_fallback_enabled`).
