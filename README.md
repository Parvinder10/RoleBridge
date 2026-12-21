# RoleBridge
### Evidence-Based Recruitment & Candidate Assessment Platform

RoleBridge is a recruitment platform designed to make candidate evaluation structured, evidence-based, traceable, and accountable. It combines recruitment workflow governance, validated candidate document ingestion, occupational skill taxonomy, hybrid candidate retrieval, explainable eligibility evaluation, human-in-the-loop review, and operational MLOps telemetry without allowing opaque AI scores to make autonomous hiring decisions.

## Live Deployment

- **Web Application (Vercel):** [https://rolebridge-orcin.vercel.app](https://rolebridge-orcin.vercel.app)
- **Backend API Readiness (Render):** [https://rolebridge-api.onrender.com/api/v1/health/ready](https://rolebridge-api.onrender.com/api/v1/health/ready)
- **Interactive API Docs (Swagger/OpenAPI):** Disabled by default in production (`EXPOSE_API_DOCS_IN_PRODUCTION=false`); available locally at `http://localhost:8000/api/v1/docs` in development.

> **Live Environment Topology:** The live deployment runs the Next.js frontend on **Vercel** (Root Directory `frontend`), the FastAPI service (`rolebridge-api`) as a single-instance **Render Free Docker Web Service**, and **Supabase Free Plan** for PostgreSQL 16 + `pgvector` and private object storage (`rolebridge-private`). Non-admin **Demo Login** (`Recruiter & Reviewer` or `Candidate`) is disabled by default in production templates (`DEMO_LOGIN_ENABLED=false`, `ALLOW_DEMO_LOGIN_IN_PRODUCTION=false`) and is explicitly opted in on this synthetic sandbox (`DEMO_LOGIN_ENABLED=true`, `ALLOW_DEMO_LOGIN_IN_PRODUCTION=true`, never granting `ADMIN`) for `/login` and `/register`. No dedicated Render background worker service is running on the free tier; synchronous API fallbacks handle interactive workflows while async queue jobs require a separate worker process (see [Current Limitations & Constraints](#8-data-sources-operational-constraints--known-limitations)).

---

## 1. Product Overview

Hiring teams need to review large applicant pools without treating missing resume fields as proof of ineligibility or delegating consequential hiring decisions to black-box automation. RoleBridge addresses this by separating authentication identities from candidate profiles, grounding extracted profile claims in original document blocks, isolating deterministic eligibility (`ELIGIBLE`, `NOT_ELIGIBLE`, `INSUFFICIENT_EVIDENCE`) from relevance search ranking, and recording auditable review history across every step.

---

## 2. Architecture

RoleBridge is structured as a modular monolith with stateless HTTP/worker processes backed by PostgreSQL 16 (`pgvector`) and private document storage:

```mermaid
flowchart TB
    FE["Next.js 16 Frontend (Vercel / Docker)"] -->|"HTTPS + Cookie Session + X-CSRF-Token"| API["FastAPI Backend (Render / Docker)"]
    API --> PG["PostgreSQL 16 + pgvector (Supabase / Local)"]
    API --> STOR["Private Storage (Supabase Storage / Local Volume)"]
    WRK["Background Worker (Render / Docker)"] --> PG
    WRK --> STOR
```

- **Frontend:** Next.js 16, React 19, TypeScript (`frontend/`).
- **Backend API & Worker:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic (`backend/`).
- **Database:** PostgreSQL 16 with `pgvector` extension (`VECTOR(384)` HNSW index and PostgreSQL `tsvector` GIN full-text index).
- **Authentication, Security & Dependency Auditing:** Argon2id password hashing, server-side sessions (`HttpOnly` cookies), `X-CSRF-Token` validation, strict server-authoritative single-organization scope (`ORGANIZATION_TENANT_KEY`, rejecting cross-tenant `X-Tenant-Key` switching), production OpenAPI/Swagger gating (`EXPOSE_API_DOCS_IN_PRODUCTION=false`), browser `Content-Security-Policy` headers, CSV/XLSX formula-injection neutralization across workspace and rejection-report exports, trusted host enforcement, SSRF URL validation, per-IP sliding-window rate limiting, login brute-force backoff, repeatable CI `pip-audit` + `npm audit --omit=dev` vulnerability scanning, and append-only `audit_events`. Note: instant Demo Login requires an isolated synthetic database when `ALLOW_DEMO_LOGIN_IN_PRODUCTION=true` and must remain disabled (`false`) on any database holding real applicant PII.
- **Storage:** Pluggable `StorageBackend` supporting `LocalPrivateStorage` (development) and `SupabasePrivateStorage` (private REST object storage, zero public URLs) across resumes, voice audio, bulk dataset imports, and generated workspace exports.

Detailed technical references:
- [System Architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Database Design](docs/DATABASE_DESIGN.md)
- [API Contracts](docs/API_CONTRACTS.md)
- [Deployment & Operations Runbook](docs/DEPLOYMENT_RUNBOOK.md)

---

## 3. Core Capabilities

- **Authentication, Sessions & RBAC:** Argon2id authentication, server-side session revocation, CSRF protection, and four backend-enforced roles (`ADMIN`, `RECRUITER`, `REVIEWER`, `CANDIDATE`) keeping auth credentials (`users`) separate from recruitment records (`candidates`).
- **Job Lifecycle & Immutable Versioning:** Draft job editing, O\*NET v29.0 + ESCO v1.2 canonical skill taxonomy mapping (`scripts/import_onet.py`, `scripts/import_esco.py`), authorized NYC Open Data public posting ingestion (`scripts/import_public_jobs.py`), CC BY 4.0 / public-domain attributions in [NOTICE.md](NOTICE.md), transactional publishing, and PostgreSQL immutability triggers (`trg_job_versions_immutable`, `trg_job_requirements_immutable`). Real-world taxonomy & matching experiments are documented in [Real-Data Experiments](docs/REAL_DATA_EXPERIMENTS.md).
- **Validated Resume Upload, Extraction & Structured Profiles:** Streaming size/extension/signature/macro/XXE checks for PDF and DOCX uploads, opaque UUID private storage, page/block-level text extraction (`pypdf`, `python-docx`), scanned-PDF detection (`NO_EXTRACTABLE_TEXT`), separate candidate correction tracking, PII purge on resume deletion, and evidence-linked profiles.
- **Hybrid Candidate Search & Evidence-Backed Ranking:** Weighted PostgreSQL full-text search and `pgvector` `VECTOR(384)` cosine similarity (`HashingEmbeddingProvider` baseline) combined with Reciprocal Rank Fusion (`RRF k=60`), traceable `evidence_references`, and safe lexical fallback.
- **Deterministic Eligibility Assessment & Human Review:** Versioned deterministic rule engine (`ELIGIBLE`, `NOT_ELIGIBLE`, `INSUFFICIENT_EVIDENCE`) where missing evidence yields `INSUFFICIENT_EVIDENCE`, related skills never promote silently to exact matches, historical evidence snapshots redact upon resume deletion, and human decisions (`APPROVED`, `HOLD`, `OVERRIDDEN`) enforce optimistic locking.
- **Durable Background Queue, Worker Fallback, Privacy Export & Anonymization:** PostgreSQL `FOR UPDATE SKIP LOCKED` job queue (`background_jobs`) with lease-expiry recovery, exponential backoff, active idempotency deduplication, stale-pending observability (`/health/metrics`), configurable `WORKER_INLINE_FALLBACK_ENABLED` for single-service deployments without a dedicated worker, admin-only queue drain (`POST /api/v1/background-jobs/drain`), dead-letter retries, candidate data export (`GET /api/v1/privacy/export`), and account anonymization (`POST /api/v1/privacy/anonymize`).
- **Consent-Gated Voice Assessment:** Timestamped consent enforcement (`403` without consent), private audio validation/storage with access auditing, candidate transcript corrections, content-only rubric evaluation citing transcript timestamps, and consent-revocation audio deletion.
- **Universal File Ingestion, 100k Data Workspace & Talent Graph:** Streaming preview/validation/chunked bulk ingestion across `CSV`, `TSV`, `XLSX`, `XLS`, `JSON`, `JSONL/NDJSON`, `PDF`, and `DOCX` up to 100,000 rows, server-paginated inline editing workspace (`/data-workspace`), background exports, and provenance-tagged PostgreSQL `talent_graph` matching (`/talent-graph`).
- **Credential Verification, Agentic Workflows & MCP Server:** Consent-gated credential verification (`/credentials`), resumable 8-step recruitment workflows with human approval gates (`/workflows`), and an audited, role-restricted MCP tool server (`/api/v1/mcp/*`).
- **Data Contracts, Lineage & Signed Integrations:** Schema-versioned entity contracts (`BACKWARD`/`STRICT`), ingestion `schema_overrides`, end-to-end `data_lineage_events`, SSRF-guarded `ResilientHttpAdapter` (retry/backoff/pagination using environment-variable secret references), and HMAC-SHA256 inbound webhooks with 300-second replay protection.
- **AI Evaluation & MLOps Observability:** Reproducible retrieval (`Precision@K`, `Recall@K`, `MRR`, `nDCG`), RAG grounding/guardrail, and agentic/MCP evaluation benchmarks labeled `synthetic` vs `real`, regression checks, timeout/retry fallback routing (`ModelRouter`), PII-free invocation telemetry, and human-curated feedback (`auto_training_enabled=false`, `/evaluations`).

---

## 4. Technology Stack

| Component | Technology |
|---|---|
| Frontend | Next.js 16, React 19, TypeScript |
| Backend & Worker | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x |
| Database & Search | PostgreSQL 16 (`pgvector`), Alembic, GIN FTS, HNSW |
| Security | Argon2id (`argon2-cffi`), CSRF tokens, TrustedHost, Rate Limiting |
| Testing & Tooling | `pytest`, `httpx`, `Ruff`, `tsc`, `ESLint`, `Playwright` |
| Deployment Targets | Docker Compose (dev), Supabase (DB/Storage), Render (API/Worker), Vercel (Web) |

---

## 5. Local Setup

### Prerequisites
- Docker and Docker Compose (recommended), or Python 3.12+ and Node.js 20.9+ (Node.js 22 recommended).

### Quick Start with Docker Compose
1. Create a local environment file from the template:
   ```bash
   cp .env.example .env
   ```
2. Start PostgreSQL 16 (`pgvector`), database migrations (`migrate`), API (`api`), background worker (`worker`), and frontend (`frontend`):
   ```bash
   docker compose up --build
   ```
3. Seed the O\*NET v29.0 skill taxonomy sample (idempotent):
   ```bash
   docker compose exec api python -m scripts.import_onet --input data/onet_v29_sample.tsv
   ```
4. Local endpoints:
   - **Frontend:** `http://localhost:3000`
   - **OpenAPI Docs:** `http://localhost:8000/api/v1/docs`
   - **Health / Readiness:** `http://localhost:8000/api/v1/health/live` & `http://localhost:8000/api/v1/health/ready`

See [.env.example](.env.example) for configuration defaults (`COOKIE_SECURE=false` is required for plain HTTP `http://localhost`, and must be `true` over HTTPS in production).

---

## 6. Deployment & Operations

RoleBridge ships deployment templates for **Supabase** (PostgreSQL + `pgvector` and private object storage), **Render** ([render.yaml](render.yaml)), and **Vercel** ([frontend/vercel.json](frontend/vercel.json), configured with Vercel Root Directory set to `frontend`). Full environment requirements, storage configuration, production demo/OpenAPI safety guards, migration release steps, health monitoring, and backup/restore/rollback procedures are documented in [Deployment & Operations Runbook](docs/DEPLOYMENT_RUNBOOK.md).

---

## 7. Testing & Verification

### Backend
```bash
cd backend
ruff check app tests scripts
pytest -v
python -m evals.run_search_eval
python -m evals.run_assessment_eval
```
Run PostgreSQL-specific trigger, concurrency, and `pgvector` tests against a PostgreSQL 16 + `pgvector` database:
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

---

## 8. Data Sources, Operational Constraints & Known Limitations

- **Background Processing & Worker Requirement:** `background_jobs` provides PostgreSQL `FOR UPDATE SKIP LOCKED` leasing, crash recovery, retries, stale-pending monitoring (`GET /api/v1/health/metrics`), and dead-letter handling when a worker runs (`python -m app.modules.background_jobs.worker`, or `--once` / `POST /api/v1/background-jobs/drain`). Because the current Render Free deployment runs only `rolebridge-api` without a paid worker service, async operations (`POST /api/v1/resumes/{id}/extract-async`, `POST /api/v1/imports/{id}/execute` with `run_immediately=false`, `POST /api/v1/workspace/exports` with `run_immediately=false`, `POST /api/v1/workflows/{id}/run?async_mode=true`, `talent_graph.sync_full`, `search.reindex_candidate`, `lifecycle.cleanup_expired_sessions`, and failed `storage.delete_blob` retries) stay `PENDING` unless `WORKER_INLINE_FALLBACK_ENABLED=true`, an admin invokes `/api/v1/background-jobs/drain`, or a worker daemon runs. Interactive workflows default to synchronous execution paths (`POST /api/v1/resumes/{id}/extract` + `/profile/extract`, `run_immediately=true`, `async_mode=false`, and `POST /api/v1/talent-graph/sync`). See [Deployment & Operations Runbook](docs/DEPLOYMENT_RUNBOOK.md) for worker and backup automation (`scripts/db_backup.py`).
- **Rate Limiting & Single-Instance Deployment:** `SlidingWindowRateLimiter` and `LoginBackoffTracker` use thread-safe in-memory sliding windows bounded to 10,000 keys rather than an external Redis cluster (keeping zero Redis dependencies across local and free-tier cloud environments). On single-instance hosts (`WEB_CONCURRENCY=1`), client IPs resolve through `TRUSTED_PROXY_IPS` CIDRs; horizontal multi-replica scaling requires enforcing rate limits at the reverse proxy/WAF layer.
- **Render Free-Tier Cold Starts, Auto-Deploy & Manual Migrations:** Inactive Render Free instances spin down after ~15 minutes of inactivity and take ~50 seconds to wake on the next request. Render `Pre-Deploy Command` is also unavailable on the Free plan, so Alembic migrations must run manually against PostgreSQL before releasing schema-dependent API changes. In addition, the GitHub repository currently has Vercel installed as a GitHub App (`github.com/Parvinder10/RoleBridge/settings/installations`) but no Render GitHub App or repository webhook (`github.com/Parvinder10/RoleBridge/settings/hooks`), so pushes to `main` automatically trigger GitHub Actions and Vercel while Render `rolebridge-api` requires a manual dashboard deploy (or installing/authorizing the Render GitHub App for `Parvinder10/RoleBridge`).
- **Supabase Free-Plan Backup Coverage:** Live verification confirmed that `rolebridge-prod` runs on Supabase Free Plan, which does **not** include daily automated backups or Point-in-Time Recovery (PITR). Repeatable pre-release `pg_dump` backups with SHA-256 checksums, retention pruning, secret-redacted manifests, and non-destructive `restore-verify` automation are provided in `backend/scripts/db_backup.py` and documented in [Deployment & Operations Runbook](docs/DEPLOYMENT_RUNBOOK.md); Pro Plan is required for provider-managed automated backups.
- **Public Occupational & Job Datasets:** Taxonomies and public job experiments combine O\*NET Database v29.0 (CC BY 4.0), European Commission ESCO v1.2 (CC BY 4.0 / EU Open Data), and NYC Open Data Jobs NYC Postings (`kpav-sd4t`, Public Domain), with notices in [NOTICE.md](NOTICE.md) and methodology/metrics in [Real-Data Experiments](docs/REAL_DATA_EXPERIMENTS.md). Retrieval and fairness benchmarks (`evals/`) still rely on isolated synthetic fixtures rather than production hiring outcomes.
- **Document & Voice Processing:** OCR for image-only PDFs, GPU `faster-whisper` STT inference, and production ClamAV malware scanning are not bundled in the base runtime; structural validation and deterministic local baselines operate safely out of the box.
- **External AI, Embeddings & Connectors:** Semantic retrieval defaults to the 384-dimensional `HashingEmbeddingProvider` baseline (`evals/run_search_eval.py` shows lexical currently outperforms hybrid on `nDCG@10`). External `http_json_compat` LLM endpoints, external issuer verification registries, and ATS connector secrets remain unconfigured and explicitly report unavailable status until supplied at runtime.
- **Verification Status:** Automated CI ([GitHub Actions Workflow](.github/workflows/ci.yml)) covers Ruff, repeatable `pip-audit -r requirements.txt` and `npm audit --omit=dev` checks, PostgreSQL 16 migrations + triggers + `pgvector` tests, O\*NET + ESCO + NYC public-data importers, PostgreSQL `db_backup.py` backup/restore-verify checks, frontend lint/typecheck/build, Docker Compose startup with `worker --once`, and 13 Playwright E2E scenarios. Deployed production release `5f298ec` (`5f298ece692f2fa9220f6ecb664633f597b43bce`) is live on [Vercel](https://rolebridge-orcin.vercel.app), [Render](https://rolebridge-api.onrender.com/api/v1/health/ready), and Supabase (`rolebridge-prod`); see [Test Strategy](docs/TEST_STRATEGY.md) to distinguish local, CI, staging, and live smoke coverage.

Engineering matrices: [Feature Truth Ledger](FEATURE_TRUTH_LEDGER.md) · [Claim Verification Ledger](CLAIM_VERIFICATION.md) · [Architecture Roadmap](docs/IMPLEMENTATION_ROADMAP.md) · [Security & Responsible AI](docs/SECURITY_AND_RESPONSIBLE_AI.md)
