# RoleBridge — Test Strategy

**Document Scope:** Verification & Test Strategy

---

## 1. Testing Pyramid & Tooling

| Level | Tooling | Scope | Target |
|---|---|---|---|
| **Unit Tests** | `pytest` | Deterministic eligibility rules, skill taxonomy alias/related logic, schema & evidence-anchoring validator, file magic-byte validator, score fusion math. | Fast (<10s), zero DB/network required. |
| **Integration Tests** | `pytest` + Test PostgreSQL (`pgvector`) | SQLAlchemy/SQL queries, FTS + `pgvector` retrieval, job queue leases/expiry/crash recovery/dead-letter handling, RBAC & user/candidate isolation, audit event emission. | Runs in Docker Compose / GitHub Actions. |
| **Contract & Security Tests** | `pytest` + FastAPI `TestClient` | Every endpoint request/response/error schema, `403` on missing voice consent, audio access audit logging, `400` on malformed PDF/DOCX, adversarial prompt-injection PDFs/DOCX (hidden text, embedded instructions), `Idempotency-Key` deduplication. | 100% of `/api/v1` endpoints covered. |
| **End-to-End (E2E) Tests** | `Playwright` (TypeScript) | Critical user journeys in real browser against full Docker stack. | Headless Chromium in CI. |
| **AI & Fairness Evals** | `evals/*.py` | Extraction F1, Recall@10/nDCG@10, paraphrase stability, counterfactual parity, STT WER. | Run on benchmark updates & release gates. |

---

## 2. Critical E2E Test Scenarios (Playwright)

1. **Candidate Resume Upload & Correction Flow:**
   - Upload synthetic PDF -> poll until `completed` -> verify page-linked evidence renders -> submit field correction -> verify `human_corrected` badge and audit log entry.
2. **Missing Info -> `INSUFFICIENT_EVIDENCE` Flow:**
   - Candidate uploads resume missing Python duration dates -> recruiter runs eligibility -> UI displays `INSUFFICIENT_EVIDENCE` (not `NOT_ELIGIBLE`) with missing field explanation.
3. **Consent-Gated Voice Assessment & Human Review Flow:**
   - Attempt to start session without consent -> blocked -> grant consent -> submit mock audio -> verify audio access audit event -> review/correct transcript -> verify rubric assessment cites transcript quotes -> submit mandatory human review -> revoke/delete session -> verify `deleted` state.
4. **Recruiter Override & Audit Trail:**
   - Recruiter overrides `INSUFFICIENT_EVIDENCE` to `ELIGIBLE` with rationale -> verify `recruiter_reviews` and `audit_events` reflect the change.

---

## 3. CI Pipeline (GitHub Actions)

On every PR to `main`:
1. Lint & Typecheck: `ruff` + `mypy` (backend), `eslint` + `tsc --noEmit` (frontend).
2. Unit + Integration tests (`pytest` with `pgvector/pgvector:pg16` service container).
3. Build Docker images (`frontend`, `api`, `worker`) and run Playwright smoke E2E suite.

---

## 4. Local Host Verification Record (Windows)

- **Environment:** Windows, Python 3.14.10, Node v20.20.2, `C:` 6.61 GB free, `D:` 157.72 GB free. Docker and PostgreSQL 16 are **not** installed on this host.
- **Executed & Passed:**
  - `ruff check app tests scripts evals` → Exit 0 (`All checks passed!`)
  - `pytest -v` → Exit 0 (**39 passed, 4 skipped** in `test_assessments.py`, `test_auth_rbac.py`, `test_extraction.py`, `test_health.py`, `test_jobs_versioning.py`, `test_migrations_pg.py`, `test_onet_import.py`, `test_profiles.py`, `test_reliability_security.py`, `test_resumes.py`, `test_search.py`, using SQLite + FastAPI `TestClient`)
  - `python -m evals.run_search_eval` → Exit 0 (`protected_attribute_invariance_passed: true`)
  - `python -m evals.run_assessment_eval` → Exit 0 (`decision_accuracy: 1.0`, `false_exclusion_rate: 0.0`)
  - `npm run typecheck` (`tsc --noEmit`), `npm run lint` (`eslint .`), & `npm run build` (`next build`) → Exit 0 (`12/12` routes generated including `/search`, `/assessments`, `/assessments/[id]`)
- **Environment-Blocked / Not Executed Locally:**
  - `test_postgresql_pgvector_and_immutability_triggers`, `test_postgresql_concurrency_resume_activation_and_job_versioning`, `test_postgresql_search_fts_pgvector_and_explain`, and `test_postgresql_concurrent_assessment_evaluation` (skipped because `TEST_DATABASE_URL` PostgreSQL 16 is unavailable locally)
  - `docker compose up --build` (Docker not installed on host)
## 5. GitHub Actions CI Verification Record

- **Latest Workflow Run:** [50529754237](https://github.com/Parvinder10/RoleBridge/actions/runs/50529754237) (commit `168e63f`, branch `main`) — **Status: `completed / success`**
  - **`backend` job (`success`):** `pgvector/pgvector:pg16`, `ruff check`, `alembic upgrade head` -> `downgrade base` -> `upgrade head`, `scripts.import_onet` idempotency check (`inserted=0, skipped_existing=18`), and `pytest -v` (17 tests including `test_postgresql_pgvector_and_immutability_triggers` and `test_resumes.py`).
  - **`frontend` job (`success`):** `npm ci`, `npm run typecheck`, `npm run lint`, `npm run build` (9/9 routes including `/resumes`).
  - **`e2e` job (`success`):** `docker compose up -d --build`, `/api/v1/health/ready` + `http://localhost:3000` health, O\*NET + recruiter seed, Playwright E2E (4 tests covering unauthenticated redirect, recruiter job lifecycle, candidate permission denial, and candidate resume upload/activate/delete), and `docker compose down -v`.
