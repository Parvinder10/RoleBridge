# RoleBridge
### Evidence-Based Recruitment & Candidate Assessment Platform

RoleBridge is a recruitment platform designed to make candidate evaluation more structured, evidence-based, traceable and accountable. It combines recruitment workflow management, secure candidate resume handling, occupational skill taxonomy and auditable application records.

---

## 1. Product Overview

RoleBridge helps hiring teams and candidates manage recruitment workflows with clear separation between identity, job requirements, and candidate documents. Rather than relying on opaque automated screening or ad-hoc file sharing, RoleBridge enforces role-based access control, immutable job requirement versioning, strict document validation, and append-only audit logging.

RoleBridge is **not** an autonomous hiring or auto-rejection system.

---

## 2. Core Capabilities

The following capabilities are implemented and verified in the repository:

- **User Authentication & Server-Side Sessions:** Registration and login backed by Argon2id password hashing, `HttpOnly` session cookies (`rb_session`), CSRF protection (`X-CSRF-Token`), and session revocation on logout.
- **Role-Based Access Control (RBAC):** Four roles (`ADMIN`, `RECRUITER`, `REVIEWER`, `CANDIDATE`) enforced on the backend for every protected endpoint.
- **Separate User Accounts & Candidate Profiles:** Authentication credentials (`users`) are stored separately from candidate recruitment profiles (`candidates`). Self-registration assigns only the `CANDIDATE` role.
- **Job Creation, Editing, Publishing & Immutable Version History:** Recruiters can create draft jobs, attach structured requirements linked to canonical skills, edit drafts, publish versions transactionally, and retrieve full version history. Published job versions and their requirements are protected by PostgreSQL immutability triggers (`trg_job_versions_immutable`, `trg_job_requirements_immutable`).
- **O\*NET v29.0 Skill Taxonomy Sample Import:** Reproducible, idempotent importer (`scripts/import_onet.py`) with canonical identifiers, source version tracking, duplicate handling, and CC BY 4.0 attribution.
- **Audit Event Recording:** Append-only `audit_events` for authentication, role assignments, job lifecycle changes, and resume operations, with automatic redaction of sensitive metadata keys.
- **Secure PDF & DOCX Resume Upload:** Authenticated candidate uploads supporting `.pdf` and `.docx` formats.
- **Streaming Upload Size Enforcement:** Enforces the configurable 10 MB maximum file size (`RESUME_MAX_BYTES`) while streaming in 64 KB chunks before buffering the full file in memory, alongside a configurable limit of 5 active uploads per candidate (`RESUME_MAX_ACTIVE_PER_CANDIDATE`).
- **File Signature & Document Structure Validation:** Rejects empty files, unsupported extensions, spoofed MIME types, invalid PDF signatures/EOF markers, encrypted PDFs (`/Encrypt`), malformed DOCX ZIP containers, zip-slip paths, macro-enabled Word documents (`vbaProject.bin`), encrypted Office packages, and unsafe XML (`<!DOCTYPE`/`<!ENTITY`).
- **Private Local File Storage:** Stores validated files outside the web root under opaque server-generated UUID keys via a `StorageBackend` abstraction (`LocalPrivateStorage`), with no public download URLs exposed.
- **SHA-256 Checksum Metadata:** Computes SHA-256 checksums during upload streaming and prevents duplicate validated uploads per candidate.
- **Candidate-Owned Resume Listing & Activation:** Candidates can list their validated resumes and atomically mark a specific resume as active (enforced by a PostgreSQL partial unique index).
- **Resume Deletion & Lifecycle Tracking:** Tracks `UPLOADED`, `VALIDATED`, `REJECTED`, and `DELETED` states; deletion removes the file from private storage idempotently and fails explicitly if storage cleanup fails.
- **Candidate Ownership Checks & Access Restrictions:** Enforces candidate ownership on listing, metadata access, activation, extraction, evidence review, corrections, and deletion to prevent cross-candidate IDOR access.
- **PDF & DOCX Text Extraction & Evidence Preservation:** Extracts PDF text with real 1-indexed page boundaries (`pypdf`, BSD-3-Clause) and DOCX paragraphs/tables in document order (`python-docx`, MIT) without inventing physical page numbers. Detects image-only/scanned PDFs (`NO_EXTRACTABLE_TEXT`), versions extraction runs (`resume_extractions`), preserves immutable original text (`resume_evidence_blocks`), stores candidate corrections separately (`resume_evidence_corrections`), and purges extracted PII upon resume deletion.
- **Evidence-Linked Structured Candidate Profiles:** Deterministically extracts skills (with controlled O\*NET/alias normalization), work experience, education, projects, and certifications into versioned `profile_extractions`, `candidate_skills`, and `candidate_profile_entries` records anchored to `resume_evidence_blocks`. Uses explicit review statuses (`EXTRACTED`, `UNCERTAIN`, `CORRECTED`, `CONFIRMED`) instead of fabricated confidence scores, leaves missing dates unknown (`null`), and preserves append-only `profile_field_corrections` history.
- **Hybrid Candidate Search & Evidence-Backed Ranking:** Enables recruiters, reviewers, and administrators (`/search`, `POST /api/v1/search/candidates`) to search candidate profiles using natural-language role descriptions and structured filters (`required_skills`, `preferred_skills`, `education_keyword`, `certification_keyword`). Combines PostgreSQL weighted full-text search (`tsvector` + GIN index) and `pgvector` `VECTOR(384)` cosine similarity (HNSW index, populated by a deterministic 384-dimensional feature-hashing baseline rather than a transformer or language model) via deterministic Reciprocal Rank Fusion (`RRF k=60`), gracefully falls back to lexical search if the embedding provider is unavailable, and grounds every match explanation in traceable `evidence_references`.
- **Evidence-Based Candidate Assessment & Human Review:** Enables recruiters, reviewers, and administrators (`/assessments`, `POST /api/v1/assessments/evaluate`) to run deterministic, versioned requirement checks against published `job_versions` (`ELIGIBLE`, `NOT_ELIGIBLE`, `INSUFFICIENT_EVIDENCE`). Missing, incomplete, or contradictory evidence produces `INSUFFICIENT_EVIDENCE` rather than automatic rejection; related skills are never silently promoted to exact matches; historical evidence snapshots are preserved and redacted on resume deletion; and human review (`APPROVED`, `HOLD`, `OVERRIDDEN`) uses optimistic concurrency with append-only `assessment_reviews` and candidate-safe read views (`/assessments/me`).
- **Durable PostgreSQL Background Queue & Privacy Lifecycle:** Uses `background_jobs` (`FOR UPDATE SKIP LOCKED`, worker leases with expiry crash recovery, exponential backoff, active `idempotency_key` deduplication, and `DEAD_LETTER` retry) via a dedicated `worker` service for asynchronous resume extraction, dataset imports/exports, storage retry cleanup, and expired session pruning. Candidates can export their structured data (`GET /api/v1/privacy/export`) or anonymize their account (`POST /api/v1/privacy/anonymize`) while preserving audit/assessment history with redacted snippets.
- **Consent-Gated Voice Assessment & Private Audio Storage:** Enforces explicit timestamped consent (`voice_consent_records`, returning `403 VOICE_CONSENT_REQUIRED` without active consent), magic-byte validated private audio storage (`LocalPrivateStorage`), access auditing (`audit_events`), candidate transcript corrections preserving original STT output, content-only rubric scoring citing transcript timestamps (no emotion, accent, or personality inference), mandatory human review, and consent-revocation audio deletion.
- **Universal File Ingestion & 100,000-Row ETL Pipeline:** Supports streaming upload, structure preview, column mapping, validation, duplicate/conflict detection, cancellation, rejection reports, and failed-row retry across **CSV, TSV, XLSX, XLS, JSON, JSONL/NDJSON, PDF, and DOCX** (`openpyxl`, `xlrd`, plus existing `pypdf`/`python-docx` extraction), using chunked bulk PostgreSQL operations capable of importing 100,000 tabular rows with bounded memory.
- **Manual Data Editing Workspace & Streaming Exports:** Provides a server-side paginated spreadsheet workspace (`/data-workspace`, up to 100,000 rows without client-side full dataset loading) with search, sorting, filtering, column visibility, inline cell editing, optimistic concurrency (`version` -> `409` on conflict), copy/paste import, bulk updates, find & replace, confirmation-gated bulk delete, and background exports (`CSV`, `XLSX`, `JSON`, `JSONL`) enforcing role-based sensitive-field controls.
- **PostgreSQL Talent Graph & Data Intelligence:** Models provenance-tagged relationships (`VERIFIED`, `EXPLICITLY_PROVIDED`, `EXTRACTED`, `INFERRED`) in `talent_graph_nodes` and `talent_graph_edges` across candidates, workspace records, skills, qualifications, experience, employers, projects, certifications, and job requirements (`/talent-graph`), powering explainable candidate-to-role matching, skill-gap analysis, related-skill discovery, and skill-demand analytics.
- **Credential Verification & Consent Lifecycle:** Connects extracted resume evidence to structured `candidate_credentials` (`/credentials`) with candidate verification consent tracking, optimistic review locking, and append-only `credential_verification_events` history (`pending`, `evidence_received`, `under_review`, `verified`, `rejected`, `expired`, `unable_to_verify`).
- **Persistent Agentic Talent Workflows & MCP Server:** Executes resumable, auditable multi-step recruitment pipelines (`/workflows`) pausing for human approval decisions before shortlisting/outreach, alongside a role-gated MCP server (`/api/v1/mcp/*`) logging `mcp_tool_invocations`.
- **Versioned Data Contracts, Lineage Observability & Signed Integrations:** Manages schema-versioned contracts (`candidate`, `job`, `application`, `skill`, `credential`, `evidence`) with `BACKWARD`/`STRICT` compatibility checks, per-import `schema_overrides`, end-to-end `data_lineage_events`, reusable retry/pagination adapters (`ResilientHttpAdapter`) using environment-variable secret references only, and HMAC-SHA256 signed inbound webhooks with 300-second replay protection and delivery idempotency (`/data-workspace` Contracts, Lineage & Integrations tabs).
- **AI Evaluation & MLOps Observability:** Provides reproducible benchmarks for retrieval (`Precision@K`, `Recall@K`, `MRR`, `nDCG@5/10`, mode comparisons), RAG evidence grounding (faithfulness, citation correctness, unsupported claims, prompt-injection/attribute guardrails), and agentic workflows/MCP (checkpoint correctness, approval enforcement, fallback recovery) over versioned datasets explicitly labeled `synthetic` vs `real`, alongside PII-free model invocation telemetry, timeout/retry fallback routing (`ModelRouter`), and human-curated feedback that never auto-trains models (`/evaluations`).
- **Automated Backend, Frontend & Playwright Testing:** Automated unit, integration, contract, lint, typecheck, production build, and browser end-to-end tests.

---

## 3. Recruitment Workflow

1. **Skill Taxonomy & Job Setup:** Administrators import canonical skills from the O\*NET v29.0 dataset. Recruiters create draft jobs, attach required and preferred qualifications, edit drafts, and publish immutable job versions.
2. **Candidate Registration & Resume Management:** Candidates register an account (automatically provisioning a separate candidate profile), upload PDF or DOCX resumes through streaming validation, switch their active resume, or delete uploads.
3. **Candidate Search, Eligibility Assessment & Human Review:** Recruiters and reviewers search structured candidate profiles with hybrid retrieval, evaluate candidates deterministically against published job versions (`ELIGIBLE`, `NOT_ELIGIBLE`, `INSUFFICIENT_EVIDENCE`), inspect snapshotted evidence, and record human review decisions (`APPROVED`, `HOLD`, `OVERRIDDEN`) with mandatory reason codes and rationale. Search relevance ranking is kept strictly separate from eligibility assessment.

---

## 4. Architecture

RoleBridge is implemented as a modular monolith with a single relational database and private file storage:

- **Frontend:** Next.js, React, TypeScript.
- **Backend:** Python, FastAPI, Pydantic.
- **Database:** PostgreSQL 16 with `pgvector` extension.
- **Migrations:** Alembic.
- **Authentication:** Server-side sessions, `HttpOnly` cookies, and CSRF protection.
- **Storage:** Private local storage (`LocalPrivateStorage`) behind a `StorageBackend` abstraction.
- **Testing:** `pytest`, `Ruff`, TypeScript (`tsc`), `ESLint`, and `Playwright`.
- **CI:** GitHub Actions.

Detailed technical specifications are available in [System Architecture](docs/SYSTEM_ARCHITECTURE.md), [Database Design](docs/DATABASE_DESIGN.md), and [API Contracts](docs/API_CONTRACTS.md).

---

## 5. Technology Stack

| Component | Technology |
|---|---|
| Frontend | Next.js 15, React 19, TypeScript |
| Backend API | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x |
| Database & Migrations | PostgreSQL 16 (`pgvector`), Alembic |
| Password Hashing | Argon2id (`argon2-cffi`) |
| Testing & Quality | `pytest`, `httpx`, `Ruff`, `tsc`, `ESLint`, `Playwright` |
| Containers & CI | Docker, Docker Compose, GitHub Actions |

---

## 6. Data Sources & Provenance

- **O\*NET Database v29.0:** Canonical skill taxonomy records are seeded from O\*NET v29.0 (`backend/data/onet_v29_sample.tsv`) under the **Creative Commons Attribution 4.0 International (CC BY 4.0)** license. Attribution is maintained in [NOTICE.md](NOTICE.md).
- **Test Fixtures:** All automated backend and Playwright tests use synthetic data generated in-memory or sample O\*NET v29.0 records. No real candidate documents are stored in the repository.

---

## 7. Security & Responsible Design

- **Authentication & CSRF:** Sessions are stored server-side (`user_sessions`) using keyed SHA-256 token digests. State-changing requests require an `X-CSRF-Token` header matching the session CSRF token.
- **Cookie & CORS Configuration:**

| Setting | Local Development (`http://localhost`) | Production (`https://...`) |
|---|---|---|
| `COOKIE_SECURE` | `false` *(required for plain HTTP localhost)* | **`true`** *(enforced when `APP_ENV=production`)* |
| `COOKIE_SAMESITE` | `lax` | `lax` or `strict` |
| `CORS_ORIGINS` | `http://localhost:3000` | Exact production origin (`*` rejected in production) |

- **Upload Isolation:** Uploaded documents are treated strictly as untrusted data. Storage keys and physical paths are never returned in API responses or written to audit logs.

---

## 8. Local Setup

### Prerequisites
- Docker and Docker Compose (recommended), or Python 3.12+ and Node.js 20+.

### Quick Start with Docker Compose

1. Copy the environment template and configure `APP_SECRET_KEY` and `POSTGRES_PASSWORD`:
   ```bash
   cp .env.example .env
   ```

2. Start PostgreSQL 16 (`pgvector`), the FastAPI backend (runs `alembic upgrade head` automatically), and the Next.js frontend:
   ```bash
   docker compose up --build
   ```

3. Import the O\*NET v29.0 skill taxonomy sample (idempotent):
   ```bash
   docker compose exec api python -m scripts.import_onet --input data/onet_v29_sample.tsv
   ```

4. Access the running services:
   - **Frontend:** `http://localhost:3000`
   - **OpenAPI Docs:** `http://localhost:8000/api/v1/docs`
   - **Readiness Endpoint:** `http://localhost:8000/api/v1/health/ready`

### Troubleshooting
- **`403 CSRF_FAILED` on mutating requests:** Ensure requests send `credentials: "include"` and the `X-CSRF-Token` header matching the `rb_csrf` cookie.
- **Session cookie not persisted on `http://localhost`:** Verify `COOKIE_SECURE=false` in `.env` for local HTTP development.

---

## 9. Testing & Verification

### Backend
```bash
cd backend
ruff check app tests scripts evals
pytest -v
python -m evals.run_search_eval
python -m evals.run_assessment_eval
```
To run PostgreSQL-specific trigger and `pgvector` tests locally:
```bash
TEST_DATABASE_URL=postgresql+psycopg://rolebridge:test_password@localhost:5432/rolebridge_test pytest -v
```

### Frontend
```bash
cd frontend
npm run typecheck
npm run lint
npm run build
npm run test:e2e
```

- **CI Verification Note:** Verified GitHub Actions run [`50683075211`](https://github.com/Parvinder10/RoleBridge/actions/runs/50683075211) (commit `d4e8768`) passed all three jobs (`backend` PG16 + `pgvector`, `frontend`, `e2e`) prior to the AI Evaluation + MLOps additions; local verification of the new additions ran against SQLite/`TestClient` while PG16 + Docker Compose CI verification runs upon push.

> **Note:** CI verification confirms automated test execution in GitHub Actions only; it does **not** mean production deployment.

---

## 10. Current Limitations

The following capabilities are **not yet implemented** or operate with documented baseline scope:

- OCR for scanned/image-only PDFs.
- Live speech-to-text inference model deployment (`LocalBaselineSTTProvider` provides the deterministic local baseline and replaceable `STTProvider` interface; `faster-whisper` or external GPU STT is not bundled by default).
- External transformer/LLM embedding providers (the current semantic baseline uses `HashingEmbeddingProvider`, a deterministic 384-dimensional feature-hashing baseline rather than a neural transformer or language model; on the synthetic benchmark, lexical search currently achieves higher `nDCG@10` than hybrid).
- Work authorization attestation collection (if a job includes a `work_auth` requirement, it currently evaluates to `INSUFFICIENT_EVIDENCE` until explicit attestation collection is added).
- Production malware scanning (relies on container/file-signature/macro/XXE structural checks rather than ClamAV daemon integration).
- Cloud object storage (uses `LocalPrivateStorage` behind `StorageBackend`).
- Live third-party ATS credentials and external LLM inference endpoints (external connectors and optional `http_json_compat` LLM endpoints operate only when explicit runtime URLs/API-key env vars and optional token pricing are configured, falling back safely to deterministic local components without fabricating live calls or prices; automated tests exercise HTTP retries and timeouts with `httpx.MockTransport`).
- Single-process in-memory rate limiter (`SlidingWindowRateLimiter`); multi-replica deployments require edge/reverse-proxy or shared rate-limit state.
- Production deployment.

Uploaded resumes undergo structural validation, deterministic text/block extraction, rule-based structured profile extraction, and evidence-grounded hybrid indexing; search relevance scores do not make automated hiring or rejection decisions.

---

## 11. Roadmap

Planned engineering milestones and design specifications are documented in:
- [Implementation Roadmap](docs/IMPLEMENTATION_ROADMAP.md)
- [Product Requirements](docs/PRODUCT_REQUIREMENTS.md)
- [Feature Truth Ledger](FEATURE_TRUTH_LEDGER.md)
- [Claim Verification Ledger](CLAIM_VERIFICATION.md)
- [Test Strategy](docs/TEST_STRATEGY.md)
