# RoleBridge — System Architecture

**Document Scope:** System Architecture Specification  
**Architecture Style:** Modular Monolith + Single Background Worker (PostgreSQL-backed)

---

## 1. High-Level Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["Frontend (Next.js / React / TypeScript)"]
        UI_Recruiter["Recruiter & HM Workspace"]
        UI_Candidate["Candidate Portal & Voice Recorder"]
    end

    subgraph API["Backend API (FastAPI / Python / Pydantic)"]
        Auth["Auth & RBAC Middleware"]
        JobMod["Jobs & Taxonomy Module"]
        IngestAPI["Resume & Voice Upload API"]
        EligEngine["Deterministic Eligibility Engine"]
        RetRank["Hybrid Retrieval & Rerank Module"]
        ReviewMod["Human Review & Audit Module"]
    end

    subgraph Worker["Async Worker (Python)"]
        DocParser["PDF/DOCX Extractor (pypdf / python-docx)"]
        LLMExtract["Structured Extractor & Evidence Linker"]
        Embedder["Embedding Generator"]
        STT["Speech-to-Text & Rubric Evaluator"]
        RetentionJob["Retention & Deletion Sweeper"]
    end

    subgraph Data["Data & Storage Layer"]
        PG[("PostgreSQL 16 + pgvector\n(Relational + FTS + Vectors + Job Queue)")]
        ObjStore[("Local Volume / Supabase\nPrivate Object Storage")]
    end

    subgraph AIProviders["Replaceable AI Provider Interfaces"]
        EmbProv["Embedding Provider\n(HashingEmbeddingProvider 384 / Pluggable)"]
        LLMProv["LLM Provider\n(deterministic_local / http_json_compat)"]
        STTProv["STT Provider\n(LocalBaselineSTTProvider / External API)"]
    end

    UI_Recruiter -->|HTTPS / REST JSON| Auth
    UI_Candidate -->|HTTPS / REST + Multipart| Auth
    Auth --> JobMod & IngestAPI & EligEngine & RetRank & ReviewMod

    JobMod & IngestAPI & EligEngine & RetRank & ReviewMod --> PG
    IngestAPI -->|Validated File| ObjStore
    IngestAPI -->|Enqueue Task| PG

    Worker -->|Poll / LISTEN-NOTIFY| PG
    DocParser & STT -->|Read File| ObjStore
    LLMExtract --> LLMProv
    Embedder --> EmbProv
    STT --> STTProv
    DocParser & LLMExtract & Embedder & STT & RetentionJob --> PG
```

---

## 2. Technology Stack & Justification

| Layer | Choice | Why (Trade-offs & Engineering Fit) |
|---|---|---|
| Frontend | Next.js (App Router), React, TypeScript | Strong typing, SSR/CSR flexibility, easy form validation & audio MediaRecorder integration. |
| Backend API | Python 3.12, FastAPI, Pydantic v2 | Unified language with AI/ML/PDF libraries; automatic OpenAPI schema generation; strict request/response validation. |
| Database | PostgreSQL 16 + `pgvector` | Single source of truth for relational data, full-text search (`tsvector`/`pg_trgm`), vector similarity (`HNSW`/`IVFFlat`), and lightweight job queue (`FOR UPDATE SKIP LOCKED`). Eliminates Redis/Kafka/Pinecone. |
| Document Parsing | `pypdf` + `python-docx` (plus `openpyxl` / `xlrd` for tabular sheets) | Permissive BSD/MIT parsing without AGPL dependencies; extracts page-indexed PDF text, ordered DOCX blocks, and detects empty/scanned PDFs (`NO_EXTRACTABLE_TEXT`). |
| AI Providers | Abstract provider interfaces (`HashingEmbeddingProvider` 384-dim, `deterministic_local` / `http_json_compat`, `LocalBaselineSTTProvider`) | Zero external API keys or GPUs required for baseline reproducibility; replaceable with hosted providers via env config. |
| Storage | Private local Docker volume (dev) / Replaceable `StorageBackend` S3-compatible private bucket (prod) | Never exposed via static URLs; supports authenticated streaming, encryption at rest, and access auditing. |
| Testing & CI | `pytest`, `Playwright`, Docker Compose, GitHub Actions | Reproducible local stack and automated CI verification. |

---

## 3. Modular Monolith Structure

Inside `backend/app/`:
- `core/`: Config, DB session/transactions, auth/JWT, RBAC dependencies, rate limiting, audit logger.
- `modules/jobs/`: Job CRUD, immutable `job_versions`, `job_requirements`, `skill_taxonomy`.
- `modules/resumes/`, `modules/extraction/`, `modules/profiles/`: Streaming PDF/DOCX validation, `pypdf` / `python-docx` page/block extraction, immutable `evidence_blocks`, deterministic structured profile extraction, and separate correction tracking.
- `modules/assessments/`: Deterministic rule engine (`rule_engine.py` v1.0.0) evaluating published `job_versions` against authoritative `profile_extractions`, concurrency-safe versioned `candidate_assessments`, snapshotted `assessment_criterion_results`, append-only `assessment_reviews` with optimistic concurrency, and resume-deletion snippet redaction.
- `modules/search/`: Query parser (`required_skills` vs `preferred_skills`, O\*NET/ESCO alias normalization), incremental search document indexer (`candidate_search_documents` with `content_hash` deduplication), PostgreSQL weighted FTS (`tsvector` + GIN) + `pgvector` `VECTOR(384)` (HNSW) hybrid RRF (`k=60`) + reranked retrieval, and grounded evidence explanations (`search_runs`).
- `modules/voice/`: Consent verification, interview session state machine, transcript review, job-content rubric evaluator, retention cleanup.
- `modules/ingestion/`, `modules/workspace/`, `modules/talent_graph/`: 100k multi-format ETL pipeline, paginated Data Workspace CRUD + formula-sanitized exports, and PostgreSQL Talent Graph matching.
- `modules/credentials/`, `modules/workflows/`, `modules/mcp_server/`, `modules/integrations/`, `modules/mlops/`: Consent-gated credential verification, resumable workflows with human approvals, audited MCP tools, versioned data contracts/webhooks, and MLOps evaluation telemetry.
- `modules/background_jobs/`: Async PostgreSQL task queue (`FOR UPDATE SKIP LOCKED`), worker daemon/CLI (`worker.py`), leases, retry backoff, dead-letter recovery, configurable inline fallback, and admin drain.

---

## 4. Synchronous vs. Asynchronous Boundary

| Operation | Mode | Justification |
|---|---|---|
| Auth, Job CRUD, Taxonomy lookup, Profile reads | **Sync** | Fast indexed DB operations (<100 ms); user needs immediate UI state. |
| Resume/Audio upload validation & storage | **Sync** | Must immediately validate magic bytes, size, and consent, returning `400`/`403` on failure or `202 Accepted` with `job_id` on success. |
| PDF/DOCX text extraction, LLM structured extraction, chunk embedding | **Async** | Takes 2–30 seconds depending on CPU/local LLM; blocking HTTP workers causes timeouts and poor UX. |
| Deterministic Eligibility Check | **Sync** (or batch Async) | Pure rule evaluation over already-extracted DB rows takes <50 ms per candidate; batch re-evaluation of 1,000+ candidates on a new `job_version` runs **Async**. |
| Hybrid Retrieval (BM25 + pgvector) | **Sync** | Indexed PostgreSQL queries over <50k candidates complete in <300 ms. |
| Optional Cross-Encoder Reranking (Top-K=50) | **Sync** (with timeout fallback) or **Async** | Reranking 20–50 candidates on CPU takes 0.5–3s; configurable timeout falls back to hybrid score if exceeded. |
| Voice STT Transcription & Rubric Assessment | **Async / Pluggable** | Baseline runs deterministically via `LocalBaselineSTTProvider`; external STT transcription requires async worker processing. |
| Scheduled Retention Deletion | **Async (Cron/Worker)** | Periodic sweeper deletes expired audio/files and logs `audit_events`. |

---

## 5. Key Architectural Decisions & Trade-offs

1. **PostgreSQL `background_jobs` Queue with Leases instead of Redis/Celery/Kafka:**
   - *Benefit:* Zero extra infrastructure services to deploy, monitor, or secure; transactional enqueueing (job row committed in same DB transaction as upload). Supports worker leases (`locked_by`, `lease_expires_at`) for crash recovery, `idempotency_key` deduplication, exponential backoff retries, `dead_letter` handling, and SQL-queryable job/error observability.
   - *Trade-off:* Lower max throughput than Kafka (~hundreds of jobs/sec), which is well suited for a recruitment platform at SMB and mid-market scale.
2. **Deterministic Eligibility Separated from AI Ranking & Prompt-Injection Defense:**
   - *Benefit:* Guarantees reproducible, auditable `ELIGIBLE` / `NOT_ELIGIBLE` / `INSUFFICIENT_EVIDENCE` outcomes without LLM hallucination. Extraction is strictly isolated from eligibility and ranking; because XML delimiters/nonces alone are insufficient against prompt injection, all LLM outputs must pass strict Pydantic schemas and post-extraction evidence anchoring against raw document text.
   - *Trade-off:* Requires structured extraction to be accurate and human-correctable; mitigated by `INSUFFICIENT_EVIDENCE` fallback and candidate review UI.
3. **Replaceable 384-dim Embedding Configuration & Index Migration:**
   - *Benefit:* Current implementation uses a replaceable `EmbeddingProvider` interface (`app/core/embeddings.py`) with `HashingEmbeddingProvider`, a deterministic 384-dimensional feature-hashing baseline (not a neural transformer or language-model embedding, with zero paid API keys or external downloads). Every stored vector records `embedding_provider`, `embedding_model`, `embedding_model_version`, and `embedding_dimension`. When an embedding provider is unavailable, search degrades gracefully to PostgreSQL full-text search (`semantic_available: false`).
   - *Trade-off:* Changing models or dimensions requires re-embedding. *Migration procedure:* Add a shadow vector column (or versioned embedding table), backfill asynchronously via `background_jobs`, build the new HNSW index concurrently, and atomically swap the active column/view before dropping the old index.
4. **Separation of Auth Identities (`users`) from Candidate Profiles (`candidates`):**
   - *Benefit:* Keeps credentials, tokens, and simple initial RBAC roles separate from recruitment profile data and evidence, allowing recruiter-uploaded candidates without login accounts and enforcing strict privacy boundaries.

---

## 6. Product Requirement to Architecture Mapping

| Requirement | Architecture Component |
|---|---|
| FR-1 (Job Versioning) | `modules/jobs` + `jobs`, `job_versions`, `job_requirements` |
| FR-2 (Resume Ingestion & Correction) | `IngestAPI` + `DocParser` + `LLMExtract` + `modules/candidates` |
| FR-3 (Skill Intelligence) | `modules/jobs` (`skill_taxonomy`) + `LLMExtract` (`candidate_skills`) |
| FR-4 (Deterministic Eligibility) | `modules/eligibility` (`EligEngine`) |
| FR-5 (Hybrid Retrieval & Ranking) | `modules/retrieval` (`RetRank`) + PostgreSQL FTS & `pgvector` |
| FR-6 (Consent-Based Voice Assessment) | `modules/voice` + `STT` + `RetentionJob` |
| FR-7 (Human Review & Audit) | `modules/reviews` + `core/audit` |
