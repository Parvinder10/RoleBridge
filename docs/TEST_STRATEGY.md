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

## 4. Verification Environment Separation (Local, CI, Staging, Production)

| Tier | Scope Verified | Limitations |
|---|---|---|
| **Local Host (Windows)** | Backend `ruff`, `pip-audit -r requirements.txt`, unit + SQLite integration `pytest`, synthetic evals (`run_search_eval`, `run_assessment_eval`), frontend `npm audit --omit=dev`, `typecheck`, `lint`, `next build`, and `playwright test --list`. | No local Docker daemon or PostgreSQL 16 engine; PostgreSQL trigger/concurrency/`pgvector` tests skip when `TEST_DATABASE_URL` is unset. |
| **GitHub Actions CI (`ubuntu-latest`)** | Repeatable `pip-audit` & `npm audit --omit=dev`, PostgreSQL 16 + `pgvector` migrations (clean upgrade/downgrade/re-upgrade through `0015_ai_eval_mlops`), O\*NET idempotency, unskipped `pytest` (`test_migrations_pg.py`), full Docker Compose stack (`postgres`, `migrate`, `api`, `worker`, `frontend`), `worker --once`, and full Playwright browser E2E (`13` specs). | Uses synthetic seeded fixtures only. |
| **Isolated Staging** | Full authenticated workflows executed against ephemeral isolated DB/storage/URLs without touching production user data. | No dedicated persistent cloud staging environment is provisioned on Free-tier hosting; see the [Reproducible Staging Plan](DEPLOYMENT_RUNBOOK.md#8-reproducible-isolated-staging-verification-plan). |
| **Live Production (Free Tier)** | Non-mutating HTTPS checks against Vercel (`rolebridge-orcin.vercel.app`) and Render (`rolebridge-api.onrender.com`): readiness/liveness, CSP/HSTS/security headers, disabled `/docs`/`/openapi.json` (`404`), unauthenticated `401` enforcement, CORS origin checks, and synthetic demo-login RBAC/tenant/logout revocation checks. | No persistent `rolebridge-worker` container on Render Free; interactive flows use synchronous fallbacks. Real-applicant data is never used for testing. |

---

## 5. Latest Recorded Verification Runs

- **GitHub Actions CI (`220c895`, Run [`50777186267`](https://github.com/Parvinder10/RoleBridge/actions/runs/50777186267)):** `completed / success` (`5m 31s`):
  - `backend` (`2m 11s`): `pgvector/pgvector:pg16`, `ruff`, Alembic upgrade/downgrade/re-upgrade, O\*NET idempotency (`inserted=0, skipped_existing=18`), and `pytest -v` (**89 passed, 0 skipped**).
  - `frontend` (`30s`): `npm ci`, `typecheck`, `lint`, and Next.js `16.5.3` production build (`19/19` routes).
  - `e2e` (`2m 50s`): Docker Compose startup, `worker --once` check, and Playwright browser E2E (**13 passed** covering auth, jobs/versioning, resumes/profiles, hybrid search/evidence, assessments/reviews, credentials, 100k workspace/CSV import/async worker export/Talent Graph, workflows/MCP, data contracts/lineage/integrations, AI eval/MLOps, cross-tenant `403`, and RBAC boundaries).
- **Local Verification (Latest Security & Audit Updates After `220c895`):**
  - `pip-audit -r requirements.txt` (`0` vulnerabilities after pinning `fastapi==0.168.3`, `pydantic-settings==2.14.2`, `python-multipart==0.0.31`, `pypdf==6.21.4`, `pytest==9.0.3`), `npm audit --omit=dev` & `npm audit` (`0` vulnerabilities), `ruff`, `pytest`, evals, `typecheck`, `lint`, and `next build` run locally; CI re-verification pending push to `origin/main`.
