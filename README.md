# RoleBridge — Evidence-Based Recruitment & Candidate Assessment Platform

RoleBridge is a recruitment and candidate assessment platform designed to help hiring teams evaluate applicant pools transparently—without treating missing resume details as proof of ineligibility or allowing opaque AI scores to make hiring decisions.

RoleBridge is **not** an autonomous hiring or auto-rejection system. Every decision-support workflow is built around verifiable source evidence, strict role-based access control, and human review.

---

## Overview

Traditional applicant tracking and automated screening tools often suffer from two failure modes:
1. **False exclusion:** Candidates are silently rejected when a resume omits a date, uses a skill alias, or formats sections unconventionally.
2. **Opaque scoring:** Black-box scores rank or filter applicants without showing what evidence supports a match.

RoleBridge addresses this by separating authentication identities from candidate profiles, maintaining immutable job requirement versions, validating candidate documents securely, and anchoring future eligibility and retrieval workflows to explicit source evidence.

### Who Uses RoleBridge
- **Candidates:** Register, upload and validate PDF/DOCX resumes, manage their active resume, and view published job openings.
- **Recruiters:** Create draft jobs, attach O\*NET-canonicalized skill requirements, publish immutable job versions, and manage version history.
- **Reviewers:** Inspect published jobs and version history under read-only review permissions.
- **Administrators:** Manage role assignments (`ADMIN`, `RECRUITER`, `REVIEWER`, `CANDIDATE`) and inspect system audit events.

---

## Key Capabilities

### Available Functionality
- **Authentication & Role-Based Access Control (RBAC):** Argon2id password hashing, server-side `HttpOnly` cookie sessions (`rb_session`), CSRF protection (`X-CSRF-Token`), session revocation on logout, and strict backend role enforcement.
- **Separated Identity & Candidate Profiles:** Authentication credentials (`users`) are stored separately from recruitment profiles (`candidates`). Self-registration always assigns the `CANDIDATE` role and provisions an isolated candidate profile.
- **O\*NET v29.0 Skill Taxonomy:** Reproducible, idempotent importer for O\*NET v29.0 skills and technology skills with provenance metadata (`source_dataset`, `source_version`, `onet_element_id`) and CC BY 4.0 attribution.
- **Job Management & Immutable Versioning:** Draft creation and editing, transactional publishing, full version history, and database-enforced immutability (`trg_job_versions_immutable`, `trg_job_requirements_immutable`) so published versions cannot be silently modified.
- **Secure Resume Upload & Private Storage:** Authenticated PDF and DOCX uploads with streaming 10 MB size enforcement, multi-layer signature/container/XML validation (rejecting spoofed MIME types, encrypted files, macros, and malformed archives), duplicate SHA-256 detection, configurable active upload limits (5 per candidate), opaque UUID storage keys outside the web root, active-resume switching, and idempotent deletion.
- **Audit Logging:** Append-only `audit_events` recording authentication, role assignments, job lifecycle changes, and resume upload/activation/deletion events with automatic redaction of sensitive keys.

### Planned Functionality (Not Yet Implemented)
- **Evidence-Linked Extraction:** Page-level PDF/DOCX text extraction and structured profile parsing with candidate correction workflows.
- **Deterministic Eligibility Engine:** Three-state rule evaluation (`ELIGIBLE`, `NOT_ELIGIBLE`, `INSUFFICIENT_EVIDENCE`) separated from ranking.
- **Hybrid Retrieval & Ranking:** PostgreSQL full-text search + `pgvector` semantic search with explainable, evidence-linked ranking.
- **Consent-Based Voice Assessment:** Explicit-consent structured interviews with Speech-to-Text transcription, candidate transcript correction, content-only rubric assessment, and retention sweeps.
- **Evaluation & Fairness Harness:** Extraction F1, retrieval `Recall@10` / `nDCG@10`, paraphrase stability, and counterfactual fairness suites.

---

## Recruitment Workflow

1. **Taxonomy & Job Setup (Available):** Administrators seed canonical skills from O\*NET v29.0. Recruiters create draft jobs with required/preferred skills, edit drafts, and publish immutable job versions.
2. **Candidate Onboarding & Resume Validation (Available):** Candidates register, upload PDF or DOCX resumes, and manage their active resume. Invalid, encrypted, macro-enabled, or oversized files are rejected before storage.
3. **Extraction, Eligibility & Retrieval (Planned):** Future milestones will extract page-anchored evidence from validated resumes, evaluate deterministic eligibility rules, and support hybrid search with human review.

---

## Architecture

RoleBridge is built as a **modular monolith** backed by a single **PostgreSQL 16 (`pgvector`)** database and a **Next.js** web frontend:

- **Backend (`backend/`):** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic. Domain modules (`auth`, `jobs`, `resumes`, `audit`, `health`) share core database, error handling, RBAC, and `StorageBackend` abstractions.
- **Frontend (`frontend/`):** Next.js 15 (App Router), React 19, TypeScript, communicating directly with the FastAPI REST API via cookie + CSRF credentials.
- **Private Storage:** `StorageBackend` protocol implemented by `LocalPrivateStorage` (mounted to a private Docker volume in development and excluded from Git). No public file download URLs are exposed.

For full architectural details, see [System Architecture](docs/SYSTEM_ARCHITECTURE.md) and [Database Design](docs/DATABASE_DESIGN.md).

---

## Technology Stack

| Layer | Technology |
|---|---|
| **Frontend** | Next.js 15, React 19, TypeScript |
| **Backend API** | Python, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic |
| **Database** | PostgreSQL 16 with `pgvector` |
| **Security** | Argon2id (`argon2-cffi`), `HttpOnly` server-side sessions, CSRF tokens |
| **Testing & Lint** | `pytest`, `httpx`, `ruff`, `Playwright`, `tsc`, `eslint` |
| **Infrastructure** | Docker, Docker Compose, GitHub Actions |

---

## Data & Evidence

- **O\*NET Database v29.0:** Used to seed canonical skill records under the **Creative Commons Attribution 4.0 International (CC BY 4.0)** license. See [NOTICE.md](NOTICE.md) for required attribution.
- **Test Data:** All automated tests use synthetic fixtures generated in-memory or sample O\*NET v29.0 rows. No real applicant data is stored or committed.

---

## Security & Responsible AI

- **Authentication & RBAC:** Server-side `user_sessions` with keyed SHA-256 token digests; role checks enforced on every protected endpoint.
- **Cookie Settings (Local Dev vs. Production):**

| Setting | Local Development (`http://localhost`) | Production (`https://...`) |
|---|---|---|
| `COOKIE_SECURE` | `false` *(required for plain HTTP localhost)* | **`true`** *(enforced at startup when `APP_ENV=production`)* |
| `COOKIE_SAMESITE` | `lax` | `lax` or `strict` |
| `CORS_ORIGINS` | `http://localhost:3000` | Exact production origin (`*` rejected in production) |

- **Upload Security:** Files are validated while streaming in 64 KB chunks against a configurable 10 MB limit, checked for extension, declared MIME type, binary signatures, ZIP/XML safety, macros, and encryption, and persisted under opaque UUID keys.

---

## Getting Started

### Prerequisites
- Docker and Docker Compose (recommended), or Python 3.12+ and Node.js 20+ for local development.

### Run with Docker Compose

1. Copy the environment template and set a strong secret key and database password:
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

4. Open the application:
   - **Frontend:** `http://localhost:3000`
   - **API Docs (OpenAPI):** `http://localhost:8000/api/v1/docs`
   - **Readiness Check:** `http://localhost:8000/api/v1/health/ready`

---

## Testing

### Backend (`ruff` + `pytest`)
```bash
cd backend
ruff check app tests scripts
pytest -v
```
To run PostgreSQL-specific trigger and `pgvector` tests locally:
```bash
TEST_DATABASE_URL=postgresql+psycopg://rolebridge:test_password@localhost:5432/rolebridge_test pytest -v
```

### Frontend (`tsc`, `eslint`, `next build`, `Playwright`)
```bash
cd frontend
npm run typecheck
npm run lint
npm run build
npm run test:e2e
```

### Continuous Integration
GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) verifies `backend` (`pgvector/pgvector:pg16`, Alembic upgrade/downgrade/re-upgrade, O\*NET idempotency, `ruff`, `pytest`), `frontend` (`typecheck`, `lint`, `build`), and `e2e` (Docker Compose + Playwright).
- **Latest Verified CI Run:** [Run 50529754237](https://github.com/Parvinder10/RoleBridge/actions/runs/50529754237) (`completed / success`). Passing CI establishes CI verification only, not production deployment.

---

## Current Limitations

- Resume parsing, OCR, text extraction, and structured candidate profile generation are **not yet implemented**.
- Deterministic eligibility evaluation, hybrid retrieval/ranking, and voice assessments are **not yet implemented**.
- Uploaded files are validated for format, size, and structural safety, **not** scanned by an external antivirus/malware engine.
- Local file storage (`LocalPrivateStorage`) does not provide cloud KMS encryption at rest; a cloud `StorageBackend` implementation is planned for production deployments.
- RoleBridge has **not** been deployed to production or audited for legal compliance (e.g., NYC Local Law 144, EU AI Act, GDPR, EEOC).

---

## Roadmap

Engineering milestones and detailed specifications are maintained in:
- [Implementation Roadmap](docs/IMPLEMENTATION_ROADMAP.md)
- [Product Requirements](docs/PRODUCT_REQUIREMENTS.md)
- [API Contracts](docs/API_CONTRACTS.md)
- [Feature Truth Ledger](FEATURE_TRUTH_LEDGER.md)
- [Claim Verification Ledger](CLAIM_VERIFICATION.md)
