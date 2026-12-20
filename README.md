# RoleBridge
### Evidence-Based Recruitment & Candidate Assessment Platform

RoleBridge is a recruitment platform designed to make candidate evaluation structured, evidence-based, traceable, and accountable. It combines recruitment workflow governance, validated candidate document ingestion, occupational skill taxonomy, hybrid candidate retrieval, explainable eligibility evaluation, human-in-the-loop review, and operational MLOps telemetry without allowing opaque AI scores to make autonomous hiring decisions.

---

## 1. Product Overview

Hiring teams need to review large applicant pools without treating missing resume fields as proof of ineligibility or delegating consequential hiring decisions to black-box automation. RoleBridge addresses this by separating authentication identities from candidate profiles, grounding extracted profile claims in original document blocks, isolating deterministic eligibility (`ELIGIBLE`, `NOT_ELIGIBLE`, `INSUFFICIENT_EVIDENCE`) from relevance search ranking, and recording auditable review history across every step.

---

## 2. Architecture

RoleBridge is structured as a modular monolith with stateless HTTP/worker processes backed by PostgreSQL 16 (`pgvector`) and private document storage:

```mermaid
flowchart TB
    FE["Next.js 15 Frontend (Vercel / Docker)"] -->|"HTTPS + Cookie Session + X-CSRF-Token"| API["FastAPI Backend (Render / Docker)"]
    API --> PG["PostgreSQL 16 + pgvector (Supabase / Local)"]
    API --> STOR["Private Storage (Supabase Storage / Local Volume)"]
    WRK["Background Worker (Render / Docker)"] --> PG
    WRK --> STOR
```

- **Frontend:** Next.js 15, React 19, TypeScript (`frontend/`).
- **Backend API & Worker:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic (`backend/`).
- **Database:** PostgreSQL 16 with `pgvector` extension (`VECTOR(384)` HNSW index and PostgreSQL `tsvector` GIN full-text index).
- **Authentication & Security:** Argon2id password hashing, server-side sessions (`HttpOnly` cookies), `X-CSRF-Token` validation, trusted host enforcement, SSRF URL validation, per-IP sliding-window rate limiting, login brute-force backoff, and append-only `audit_events`.
- **Storage:** Pluggable `StorageBackend` supporting `LocalPrivateStorage` (development) and `SupabasePrivateStorage` (private REST object storage, zero public URLs).

Detailed technical references:
- [System Architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Database Design](docs/DATABASE_DESIGN.md)
- [API Contracts](docs/API_CONTRACTS.md)
- [Deployment & Operations Runbook](docs/DEPLOYMENT_RUNBOOK.md)

---

## 3. Core Capabilities

- **Authentication, Sessions & RBAC:** Argon2id authentication, server-side session revocation, CSRF protection, and four backend-enforced roles (`ADMIN`, `RECRUITER`, `REVIEWER`, `CANDIDATE`) keeping auth credentials (`users`) separate from recruitment records (`candidates`).
- **Job Lifecycle & Immutable Versioning:** Draft job editing, O\*NET v29.0 canonical skill taxonomy mapping (`scripts/import_onet.py`, CC BY 4.0 attribution in [NOTICE.md](NOTICE.md)), transactional publishing, and PostgreSQL immutability triggers (`trg_job_versions_immutable`, `trg_job_requirements_immutable`).
- **Validated Resume Upload, Extraction & Structured Profiles:** Streaming size/extension/signature/macro/XXE checks for PDF and DOCX uploads, opaque UUID private storage, page/block-level text extraction (`pypdf`, `python-docx`), scanned-PDF detection (`NO_EXTRACTABLE_TEXT`), separate candidate correction tracking, PII purge on resume deletion, and evidence-linked profiles.
- **Hybrid Candidate Search & Evidence-Backed Ranking:** Weighted PostgreSQL full-text search and `pgvector` `VECTOR(384)` cosine similarity (`HashingEmbeddingProvider` baseline) combined with Reciprocal Rank Fusion (`RRF k=60`), traceable `evidence_references`, and safe lexical fallback.
- **Deterministic Eligibility Assessment & Human Review:** Versioned deterministic rule engine (`ELIGIBLE`, `NOT_ELIGIBLE`, `INSUFFICIENT_EVIDENCE`) where missing evidence yields `INSUFFICIENT_EVIDENCE`, related skills never promote silently to exact matches, historical evidence snapshots redact upon resume deletion, and human decisions (`APPROVED`, `HOLD`, `OVERRIDDEN`) enforce optimistic locking.
- **Durable Background Queue, Privacy Export & Anonymization:** PostgreSQL `FOR UPDATE SKIP LOCKED` job queue (`background_jobs`) with lease-expiry recovery, exponential backoff, active idempotency deduplication, dead-letter retries, candidate data export (`GET /api/v1/privacy/export`), and account anonymization (`POST /api/v1/privacy/anonymize`).
- **Consent-Gated Voice Assessment:** Timestamped consent enforcement (`403` without consent), private audio validation/storage with access auditing, candidate transcript corrections, content-only rubric evaluation citing transcript timestamps, and consent-revocation audio deletion.
- **Universal File Ingestion, 100k Data Workspace & Talent Graph:** Streaming preview/validation/chunked bulk ingestion across `CSV`, `TSV`, `XLSX`, `XLS`, `JSON`, `JSONL/NDJSON`, `PDF`, and `DOCX` up to 100,000 rows, server-paginated inline editing workspace (`/data-workspace`), background exports, and provenance-tagged PostgreSQL `talent_graph` matching (`/talent-graph`).
- **Credential Verification, Agentic Workflows & MCP Server:** Consent-gated credential verification (`/credentials`), resumable 8-step recruitment workflows with human approval gates (`/workflows`), and an audited, role-restricted MCP tool server (`/api/v1/mcp/*`).
- **Data Contracts, Lineage & Signed Integrations:** Schema-versioned entity contracts (`BACKWARD`/`STRICT`), ingestion `schema_overrides`, end-to-end `data_lineage_events`, SSRF-guarded `ResilientHttpAdapter` (retry/backoff/pagination using environment-variable secret references), and HMAC-SHA256 inbound webhooks with 300-second replay protection.
- **AI Evaluation & MLOps Observability:** Reproducible retrieval (`Precision@K`, `Recall@K`, `MRR`, `nDCG`), RAG grounding/guardrail, and agentic/MCP evaluation benchmarks labeled `synthetic` vs `real`, regression checks, timeout/retry fallback routing (`ModelRouter`), PII-free invocation telemetry, and human-curated feedback (`auto_training_enabled=false`, `/evaluations`).

---

## 4. Technology Stack

| Component | Technology |
|---|---|
| Frontend | Next.js 15, React 19, TypeScript |
| Backend & Worker | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x |
| Database & Search | PostgreSQL 16 (`pgvector`), Alembic, GIN FTS, HNSW |
| Security | Argon2id (`argon2-cffi`), CSRF tokens, TrustedHost, Rate Limiting |
| Testing & Tooling | `pytest`, `httpx`, `Ruff`, `tsc`, `ESLint`, `Playwright` |
| Deployment Targets | Docker Compose (dev), Supabase (DB/Storage), Render (API/Worker), Vercel (Web) |

---

## 5. Local Setup

### Prerequisites
- Docker and Docker Compose (recommended), or Python 3.12+ and Node.js 20+.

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

RoleBridge ships deployment templates for **Supabase** (PostgreSQL + `pgvector` and private object storage), **Render** ([render.yaml](render.yaml)), and **Vercel** ([frontend/vercel.json](frontend/vercel.json)). Full environment requirements, storage configuration, migration release steps, health monitoring, and backup/restore/rollback procedures are documented in [Deployment & Operations Runbook](docs/DEPLOYMENT_RUNBOOK.md).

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

## 8. Data Sources & Current Limitations

- **O\*NET Database v29.0:** Sample taxonomy records (`backend/data/onet_v29_sample.tsv`) are distributed under CC BY 4.0 ([NOTICE.md](NOTICE.md)). Automated benchmarks use synthetic fixtures rather than production hiring outcomes.
- **Document & Voice Processing:** OCR for image-only PDFs, GPU `faster-whisper` STT inference, and production ClamAV malware scanning are not bundled in the base runtime; structural validation and deterministic local baselines operate safely out of the box.
- **External AI, Embeddings & Connectors:** Semantic retrieval defaults to the 384-dimensional `HashingEmbeddingProvider` baseline (`evals/run_search_eval.py` shows lexical currently outperforms hybrid on `nDCG@10`), external `http_json_compat` LLM endpoints and pricing remain unconfigured until supplied at runtime, and external ATS connectors require customer-provided runtime secrets.
- **Rate Limiting:** `SlidingWindowRateLimiter` uses single-process memory; multi-replica production deployments should enforce edge rate limiting alongside application controls.
- **Engineering Verification:** Verified in GitHub Actions CI prior to final platform hardening commits ([Run 50686642119](https://github.com/Parvinder10/RoleBridge/actions/runs/50686642119): `backend` PG16, `frontend`, `e2e`). Not yet deployed to live production environments.

Engineering matrices: [Feature Truth Ledger](FEATURE_TRUTH_LEDGER.md) · [Claim Verification Ledger](CLAIM_VERIFICATION.md) · [Architecture Roadmap](docs/IMPLEMENTATION_ROADMAP.md) · [Security & Responsible AI](docs/SECURITY_AND_RESPONSIBLE_AI.md)
