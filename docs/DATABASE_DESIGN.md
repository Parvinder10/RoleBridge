# RoleBridge — Database Design

**Document Scope:** Relational Schema Specification  
**Database Engine:** PostgreSQL 16 with `pgvector` and `pg_trgm` extensions.

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o{ candidates : "has optional"
    users ||--o{ jobs : "creates"
    users ||--o{ recruiter_reviews : "authors"
    users ||--o{ audit_events : "triggers"
    roles ||--o{ users : "assigned to"

    jobs ||--o{ job_versions : "versions"
    job_versions ||--o{ job_requirements : "defines"
    job_versions ||--o{ eligibility_rules : "governs"
    job_versions ||--o{ eligibility_results : "evaluated against"
    job_versions ||--o{ retrieval_runs : "scoped to"
    job_versions ||--o{ interview_questions : "asks"
    job_versions ||--o{ relevance_judgements : "benchmarks"

    candidates ||--o{ candidate_profiles : "has"
    candidates ||--o{ resumes : "uploads"
    candidates ||--o{ candidate_skills : "possesses"
    candidates ||--o{ candidate_evidence : "supported by"
    candidates ||--o{ eligibility_results : "receives"
    candidates ||--o{ ranking_results : "ranked in"
    candidates ||--o{ interview_sessions : "completes"
    candidates ||--o{ consent_records : "grants"
    candidates ||--o{ recruiter_reviews : "reviewed in"

    resumes ||--o{ candidate_evidence : "contains"
    skill_taxonomy ||--o{ candidate_skills : "canonicalizes"
    skill_taxonomy ||--o{ job_requirements : "references"

    eligibility_rules ||--o{ eligibility_results : "produces"
    retrieval_runs ||--o{ ranking_results : "outputs"

    interview_sessions ||--o{ interview_responses : "records"
    interview_questions ||--o{ interview_responses : "answers"
    interview_responses ||--o{ assessment_results : "evaluated by"
```

---

## 2. Relational Schema Specification

All primary keys use `UUID` (`gen_random_uuid()`), and all timestamps use `TIMESTAMPTZ` in UTC.

### 2.1 Identity & Access (Separated from Candidate Profiles)
- **`roles`**: `id (UUID PK)`, `name (TEXT UNIQUE NOT NULL)` (`CANDIDATE`, `RECRUITER`, `REVIEWER`, `ADMIN`), `description (TEXT)`. *(Joined via `user_roles` for multi-role RBAC enforcement.)*
- **`users`**: `id (UUID PK)`, `email (TEXT UNIQUE NOT NULL)`, `password_hash (TEXT NOT NULL)`, `role_id (UUID FK -> roles.id)`, `is_active (BOOLEAN DEFAULT true)`, `created_at (TIMESTAMPTZ)`. *(Strictly authentication identity & RBAC; contains no resume, skill, or assessment data.)*
  - *Index:* `idx_users_email` (unique).

### 2.2 Jobs & Skill Taxonomy
- **`jobs`**: `id (UUID PK)`, `created_by (UUID FK -> users.id)`, `title (TEXT NOT NULL)`, `department (TEXT)`, `location (TEXT)`, `status (TEXT CHECK (status IN ('draft','open','closed','archived')))`, `created_at (TIMESTAMPTZ)`.
- **`job_versions`**: `id (UUID PK)`, `job_id (UUID FK -> jobs.id ON DELETE CASCADE)`, `version_number (INTEGER NOT NULL)`, `description_text (TEXT NOT NULL)`, `description_tsv (TSVECTOR GENERATED ALWAYS AS ...)`, `description_embedding (VECTOR(384))`, `embedding_provider (TEXT)`, `embedding_model (TEXT)`, `embedding_model_version (TEXT)`, `embedding_dimension (INTEGER DEFAULT 384)`, `is_published (BOOLEAN DEFAULT false)`, `created_by (UUID FK -> users.id)`, `created_at (TIMESTAMPTZ)`.
  - *Unique:* `(job_id, version_number)`.
- **`skill_taxonomy`**: `id (UUID PK)`, `canonical_name (TEXT UNIQUE NOT NULL)`, `category (TEXT)`, `aliases (TEXT[] DEFAULT '{}')`, `related_skill_ids (UUID[] DEFAULT '{}')`, `source_dataset (TEXT DEFAULT 'onet')`, `source_version (TEXT DEFAULT '29.0')`, `created_at (TIMESTAMPTZ)`.
  - *Indexes:* GIN on `aliases`, B-tree on `canonical_name`.
- **`job_requirements`**: `id (UUID PK)`, `job_version_id (UUID FK -> job_versions.id ON DELETE CASCADE)`, `skill_id (UUID FK -> skill_taxonomy.id NULLABLE)`, `requirement_type (TEXT CHECK (requirement_type IN ('skill','experience','education','certification','work_auth')))`, `priority (TEXT CHECK (priority IN ('required','preferred')))`, `min_years (NUMERIC(4,1))`, `specification (JSONB NOT NULL)`.

### 2.3 Candidates, Resumes & Evidence
- **`candidates`**: `id (UUID PK)`, `user_id (UUID UNIQUE FK -> users.id NULLABLE)`, `full_name (TEXT NOT NULL)`, `email (TEXT UNIQUE NOT NULL)`, `phone (TEXT)`, `is_synthetic (BOOLEAN DEFAULT false)`, `protected_attributes_isolated (JSONB)` *(strictly excluded from retrieval/ranking queries)*, `created_at (TIMESTAMPTZ)`, `deleted_at (TIMESTAMPTZ)`.
- **`resumes`** *(Alembic migration `0002_phase2_1_resumes`)*: `id (UUID PK)`, `candidate_id (UUID FK -> candidates.id ON DELETE CASCADE)`, `original_filename (VARCHAR(255) NOT NULL)`, `detected_file_type (VARCHAR(16) CHECK IN ('pdf','docx','unknown'))`, `declared_mime_type (VARCHAR(128))`, `file_size_bytes (INTEGER CHECK >= 0)`, `sha256_checksum (VARCHAR(64) NOT NULL)`, `storage_key (VARCHAR(128) UNIQUE NULLABLE)`, `status (VARCHAR(32) CHECK IN ('UPLOADED','VALIDATED','REJECTED','DELETED'))`, `is_active (BOOLEAN DEFAULT false)`, `failure_reason_code (VARCHAR(64))`, `created_at (TIMESTAMPTZ)`, `updated_at (TIMESTAMPTZ)`, `deleted_at (TIMESTAMPTZ)`.
  - *Indexes:* `(candidate_id)`, `(candidate_id, sha256_checksum)`, `(candidate_id, status)`, and PostgreSQL partial unique index `ix_resumes_one_active_per_candidate` on `(candidate_id)` `WHERE is_active = true AND deleted_at IS NULL`.
- **`resume_extractions`** *(Implemented in Alembic `0003_resume_extraction_evidence`)*: `id (UUID PK)`, `resume_id (UUID FK -> resumes.id ON DELETE CASCADE)`, `candidate_id (UUID FK -> candidates.id ON DELETE CASCADE)`, `extraction_version (INTEGER)`, `status (VARCHAR(32) CHECK IN ('PENDING','COMPLETED','FAILED'))`, `extractor_name`, `extractor_version`, `page_count`, `block_count`, `error_code`, `created_at`, `completed_at`. Unique `(resume_id, extraction_version)`.
- **`resume_evidence_blocks`** *(Implemented in Alembic `0003_resume_extraction_evidence`)*: `id (UUID PK)`, `extraction_id (UUID FK -> resume_extractions.id ON DELETE CASCADE)`, `resume_id (UUID FK -> resumes.id ON DELETE CASCADE)`, `candidate_id (UUID FK -> candidates.id ON DELETE CASCADE)`, `block_index`, `block_type ('page'|'paragraph'|'table')`, `page_number (NULLABLE)`, `raw_text (TEXT NOT NULL)`, `char_start`, `char_end`, `created_at`. Unique `(extraction_id, block_index)`.
- **`resume_evidence_corrections`** *(Implemented in Alembic `0003_resume_extraction_evidence`)*: `id (UUID PK)`, `evidence_block_id (UUID FK -> resume_evidence_blocks.id ON DELETE CASCADE)`, `candidate_id (UUID FK -> candidates.id ON DELETE CASCADE)`, `corrected_by (UUID FK -> users.id ON DELETE SET NULL)`, `corrected_text (TEXT NOT NULL)`, `reason`, `created_at`.
- **`profile_extractions`** *(Implemented in Alembic `0004_structured_candidate_profiles`)*: `id (UUID PK)`, `candidate_id`, `resume_id`, `resume_extraction_id`, `profile_version`, `status`, `extractor_name`, `extractor_version`, `taxonomy_version`, `items_extracted`, `error_code`, `created_at`. Unique `(resume_extraction_id, profile_version)`.
- **`candidate_skills`** *(Implemented in Alembic `0004_structured_candidate_profiles`)*: `id (UUID PK)`, `candidate_id`, `profile_extraction_id`, `resume_id`, `evidence_block_id (FK -> resume_evidence_blocks.id)`, `skill_taxonomy_id (FK -> skill_taxonomy.id NULLABLE)`, `original_text`, `normalized_name`, `source_snippet`, `evidence_type ('DIRECT'|'NORMALIZED'|'INFERRED')`, `review_status ('EXTRACTED'|'UNCERTAIN'|'CORRECTED'|'CONFIRMED')`, `dedup_key`, `created_at`, `updated_at`. Unique `(profile_extraction_id, dedup_key)`.
- **`candidate_profile_entries`** *(Implemented in Alembic `0004_structured_candidate_profiles`)*: `id (UUID PK)`, `candidate_id`, `profile_extraction_id`, `resume_id`, `evidence_block_id`, `entry_type ('education'|'experience'|'project'|'certification')`, `title`, `organization`, `start_date_text`, `end_date_text`, `description`, `source_snippet`, `evidence_type`, `review_status`, `dedup_key`, `created_at`, `updated_at`. Unique `(profile_extraction_id, entry_type, dedup_key)`.
- **`profile_field_corrections`** *(Implemented in Alembic `0004_structured_candidate_profiles`)*: `id (UUID PK)`, `candidate_id`, `target_type ('skill'|'entry')`, `target_id`, `corrected_by`, `action ('CORRECTED'|'CONFIRMED')`, `previous_values (JSONB)`, `corrected_values (JSONB)`, `reason`, `created_at`.

### 2.4 Deterministic Eligibility
### 2.4 Eligibility & Human Review (`0006_candidate_assessments`)
- **`candidate_assessments`**: `id (UUID PK)`, `candidate_id (UUID FK -> candidates.id ON DELETE RESTRICT)`, `job_id (UUID FK -> jobs.id ON DELETE RESTRICT)`, `job_version_id (UUID FK -> job_versions.id ON DELETE RESTRICT)`, `profile_extraction_id (UUID NULLABLE FK -> profile_extractions.id ON DELETE SET NULL)`, `resume_id (UUID NULLABLE FK -> resumes.id ON DELETE SET NULL)`, `assessment_version (INTEGER NOT NULL)`, `rule_engine_version (VARCHAR(32))`, `overall_status (CHECK IN ('ELIGIBLE','NOT_ELIGIBLE','INSUFFICIENT_EVIDENCE'))`, `required_met_count`, `required_missing_count`, `required_unmet_count`, `preferred_met_count`, `human_review_status (CHECK IN ('PENDING_REVIEW','APPROVED','HOLD','OVERRIDDEN'))`, `reviewed_decision`, `review_version (INTEGER DEFAULT 1)`, `evaluated_by (UUID FK -> users.id ON DELETE RESTRICT)`, `created_at (TIMESTAMPTZ)`.
  - *Unique:* `(candidate_id, job_version_id, assessment_version)`.
- **`assessment_criterion_results`**: `id (UUID PK)`, `assessment_id (UUID FK -> candidate_assessments.id ON DELETE CASCADE)`, `job_requirement_id (UUID FK -> job_requirements.id ON DELETE RESTRICT)`, `requirement_snapshot (JSONB)`, `status`, `evidence_refs (JSONB)`, `missing_information (JSONB)`, `candidate_explanation (TEXT)`, `internal_explanation (TEXT)`.
- **`assessment_reviews`** *(append-only)*: `id (UUID PK)`, `assessment_id (UUID FK -> candidate_assessments.id ON DELETE CASCADE)`, `reviewer_id (UUID FK -> users.id ON DELETE RESTRICT)`, `reviewer_role (VARCHAR(32))`, `action (CHECK IN ('APPROVED','HOLD','OVERRIDDEN'))`, `previous_review_status`, `new_review_status`, `previous_decision`, `new_decision`, `reason_code (VARCHAR(64))`, `rationale (TEXT)`, `created_at (TIMESTAMPTZ)`.

### 2.5 Retrieval, Ranking & Evaluation
- **`candidate_search_documents`** *(Implemented in `0005_candidate_search_index`)*: `id (UUID PK)`, `candidate_id (UUID UNIQUE FK -> candidates.id ON DELETE CASCADE)`, `profile_extraction_id (UUID FK -> profile_extractions.id ON DELETE CASCADE)`, `resume_id (UUID FK -> resumes.id ON DELETE CASCADE)`, `weighted_skills_text (TEXT)`, `weighted_titles_text (TEXT)`, `weighted_details_text (TEXT)`, `searchable_text (TEXT)`, `content_hash (VARCHAR(64))`, `search_tsv (TSVECTOR on PostgreSQL / TEXT on SQLite)`, `embedding (VECTOR(384) via pgvector on PostgreSQL / JSON text on SQLite)`, `embedding_provider (VARCHAR(64))`, `embedding_model (VARCHAR(128))`, `embedding_model_version (VARCHAR(64))`, `embedding_dimension (INTEGER)`, `embedding_status (VARCHAR(32))`, `updated_at (TIMESTAMPTZ)`.
  - *PostgreSQL Indexes:* `ix_candidate_search_tsv` (`GIN(search_tsv)`), `ix_candidate_search_embedding_hnsw` (`HNSW(embedding vector_cosine_ops)`).
- **`search_runs`** *(Implemented in `0005_candidate_search_index`)*: `id (UUID PK)`, `actor_id (UUID FK -> users.id)`, `query_text (TEXT)`, `parsed_query (JSONB)`, `retrieval_mode (VARCHAR(32))`, `total_results (INTEGER)`, `semantic_available (BOOLEAN)`, `latency_ms (INTEGER)`, `created_at (TIMESTAMPTZ)`.
- **`retrieval_runs` / `ranking_results` / `relevance_judgements`** *(Designed for job-versioned batch ranking & human relevance judgements)*.

### 2.6 Consent-Based Voice Assessment
- **`consent_records`**: `id (UUID PK)`, `candidate_id (UUID FK -> candidates.id ON DELETE CASCADE)`, `job_version_id (UUID FK -> job_versions.id)`, `consent_type (TEXT CHECK (consent_type IN ('voice_recording','stt_processing','rubric_assessment')))`, `granted (BOOLEAN NOT NULL)`, `policy_version (TEXT NOT NULL)`, `granted_at (TIMESTAMPTZ NOT NULL)`, `revoked_at (TIMESTAMPTZ)`.
- **`interview_questions`**: `id (UUID PK)`, `job_version_id (UUID FK -> job_versions.id ON DELETE CASCADE)`, `question_order (INTEGER NOT NULL)`, `prompt_text (TEXT NOT NULL)`, `rubric_definition (JSONB NOT NULL)`.
- **`interview_sessions`**: `id (UUID PK)`, `candidate_id (UUID FK -> candidates.id ON DELETE CASCADE)`, `job_version_id (UUID FK -> job_versions.id)`, `consent_record_id (UUID FK -> consent_records.id)`, `status (TEXT CHECK (status IN ('consent_pending','in_progress','transcribing','candidate_review','completed','declined','deleted')))`, `started_at (TIMESTAMPTZ)`, `completed_at (TIMESTAMPTZ)`, `retention_until (TIMESTAMPTZ)`.
- **`interview_responses`**: `id (UUID PK)`, `session_id (UUID FK -> interview_sessions.id ON DELETE CASCADE)`, `question_id (UUID FK -> interview_questions.id)`, `audio_storage_key (TEXT)`, `audio_duration_sec (INTEGER)`, `stt_provider (TEXT)`, `raw_transcript (TEXT)`, `transcript_segments (JSONB)` *(word/segment timestamps)*, `candidate_corrected_transcript (TEXT)`, `created_at (TIMESTAMPTZ)`.
  - *Unique:* `(session_id, question_id)`.
- **`assessment_results`**: `id (UUID PK)`, `response_id (UUID FK -> interview_responses.id ON DELETE CASCADE)`, `rubric_criterion (TEXT NOT NULL)`, `score (NUMERIC(3,1) NOT NULL)`, `max_score (NUMERIC(3,1) NOT NULL)`, `evidence_quotes (JSONB NOT NULL)` *(transcript timestamps & exact quotes)*, `evaluator_model (TEXT NOT NULL)`, `human_review_status (TEXT NOT NULL DEFAULT 'pending_review' CHECK (human_review_status IN ('pending_review','reviewed','overridden')))`, `created_at (TIMESTAMPTZ)`.

### 2.7 Human Review, Audit & Background Queue
- **`recruiter_reviews`**: `id (UUID PK)`, `candidate_id (UUID FK -> candidates.id)`, `job_version_id (UUID FK -> job_versions.id)`, `reviewer_id (UUID FK -> users.id)`, `target_type (TEXT CHECK (target_type IN ('eligibility_override','ranking_adjustment','voice_review','final_shortlist')))`, `target_id (UUID)`, `previous_decision (TEXT)`, `new_decision (TEXT NOT NULL)`, `reason_code (TEXT NOT NULL)`, `rationale (TEXT NOT NULL)`, `created_at (TIMESTAMPTZ)`.
- **`audit_events`**: `id (UUID PK)`, `actor_id (UUID FK -> users.id NULLABLE)`, `actor_role (TEXT)`, `action (TEXT NOT NULL)`, `entity_type (TEXT NOT NULL)`, `entity_id (UUID NOT NULL)`, `before_state (JSONB)`, `after_state (JSONB)`, `ip_hash (TEXT)`, `created_at (TIMESTAMPTZ NOT NULL DEFAULT now())`.
  - *Index:* `(entity_type, entity_id, created_at DESC)`.
- **`background_jobs`**: `id (UUID PK)`, `job_type (TEXT NOT NULL)`, `payload (JSONB NOT NULL)`, `status (TEXT CHECK (status IN ('queued','running','succeeded','failed','dead_letter')))`, `locked_by (TEXT)`, `lease_expires_at (TIMESTAMPTZ)`, `attempts (INTEGER DEFAULT 0)`, `max_attempts (INTEGER DEFAULT 3)`, `idempotency_key (TEXT UNIQUE)`, `run_after (TIMESTAMPTZ DEFAULT now())`, `started_at (TIMESTAMPTZ)`, `completed_at (TIMESTAMPTZ)`, `last_error (TEXT)`, `created_at (TIMESTAMPTZ)`.
  - *Index:* `(status, run_after, lease_expires_at)` for `FOR UPDATE SKIP LOCKED` polling and crashed-worker lease recovery.

---

## 3. Versioning, Retention & Deletion Strategy

- **Versioning:** `job_versions` and `eligibility_rules.rule_version` are append-only once published. `eligibility_results`, `retrieval_runs`, and `interview_sessions` reference `job_version_id` directly, ensuring historical decisions remain reproducible even after job edits.
- **Embedding Migration & Re-indexing:**
  - Configured for `VECTOR(384)` (default deterministic `HashingEmbeddingProvider` baseline; replaceable with denser 384-dim sentence-embedding models) with provider/model/version/dimension metadata recorded on every row.
  - To migrate to a new model or dimension: (1) add a nullable shadow column (e.g. `profile_embedding_v2 VECTOR(N)`), (2) enqueue batch re-embedding jobs in `background_jobs`, (3) build the new HNSW index `CONCURRENTLY`, (4) update app config to read the new column, and (5) drop the legacy column/index.
- **Retention & Deletion:**
  - `resumes` and `interview_sessions` carry `retention_until` (default: 90 days post-job-close or immediate on consent revocation).
  - A daily worker sweeps expired rows: hard-deletes audio/PDF files from object storage, nulls out `audio_storage_key` / `raw_transcript`, marks `deleted_at`, and logs an `audit_events` entry.
  - `audit_events` are append-only and retained for compliance/traceability (with PII minimized/hashed).

---

## 4. Schema Simplification: Unnecessary Tables Identified

To avoid overengineering for a small team, the following tables can be **removed or merged** without losing functionality:
1. **`roles` / `user_roles` vs. single role enum:** RoleBridge retains `roles` + `user_roles` so accounts such as sandbox demo recruiters can hold multiple roles cleanly (e.g. `RECRUITER` + `REVIEWER`) while keeping `users` auth records isolated from `candidates` PII.
2. **`candidate_profiles` (if 1:1 with `candidates`):** Could be merged into `candidates` if only one active profile per candidate were stored. Separating `candidates` (identity/PII) from structured profile/search tables enforces a clean boundary so retrieval queries never accidentally select PII or `protected_attributes_isolated`.
