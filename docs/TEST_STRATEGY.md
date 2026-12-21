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
| **Local Host (Windows)** | Backend `ruff`, `pip-audit -r requirements.txt`, unit + SQLite integration `pytest` (including real-data O\*NET/ESCO/NYC importers, `db_backup.py` safety/retention checks, worker drain/inline fallback, and demo-login boundaries), `run_real_data_experiments`, synthetic evals (`run_search_eval`, `run_assessment_eval`), frontend `npm audit --omit=dev`, `typecheck`, `lint`, `next build`, and `playwright test --list`. | No local Docker daemon, `pg_dump`/`psql`, or PostgreSQL 16 engine; PostgreSQL trigger/concurrency/`pgvector` and real `pg_dump`/`pg_restore` tests skip when `TEST_DATABASE_URL` / Postgres tools are unavailable locally and execute in GitHub Actions CI. |
| **GitHub Actions CI (`ubuntu-latest`)** | Repeatable `pip-audit` & `npm audit --omit=dev`, PostgreSQL 16 + `pgvector` migrations (clean upgrade/downgrade/re-upgrade through `0015_ai_eval_mlops`), O\*NET + ESCO + NYC idempotency, real `db_backup.py` `backup` + `restore-verify`, unskipped `pytest` (`test_migrations_pg.py`), full Docker Compose stack (`postgres`, `migrate`, `api`, `worker`, `frontend`), `worker --once`, and full Playwright browser E2E (`13` specs). | Uses seeded/public-excerpt fixtures only (`data/experiments/`). |
| **Isolated Staging** | Full authenticated workflows executed against ephemeral isolated DB/storage/URLs without touching production user data. | No dedicated persistent cloud staging environment is provisioned on Free-tier hosting; see the [Reproducible Staging Plan](DEPLOYMENT_RUNBOOK.md#8-reproducible-isolated-staging-verification-plan). |
| **Live Production (Free Tier)** | Non-mutating HTTPS checks against Vercel (`rolebridge-orcin.vercel.app`) and Render (`rolebridge-api.onrender.com`): readiness/liveness, CSP/HSTS/security headers, disabled `/docs`/`/openapi.json` (`404`), unauthenticated `401` enforcement, CORS origin checks, and synthetic demo-login RBAC/tenant/logout revocation checks. | No persistent `rolebridge-worker` container on Render Free; interactive flows use synchronous fallbacks. Real-applicant data is never used for testing. |

---

## 5. Latest Recorded Verification Runs

- **Production Release Baseline (`5f298ec`, `5f298ece692f2fa9220f6ecb664633f597b43bce`):** Passed GitHub Actions CI (`pip-audit` `0`, `npm audit --omit=dev` `0`, PostgreSQL 16 migrations + triggers + `pgvector`, Docker Compose `worker --once`, and `13` Playwright E2E scenarios) and deployed live to [Vercel](https://rolebridge-orcin.vercel.app), [Render](https://rolebridge-api.onrender.com/api/v1/health/ready), and Supabase (`rolebridge-prod`).
- **Local Verification (Current Readiness, Real-Data & Backup Automation Commit):** Local Windows run covers `ruff`, `pip-audit -r requirements.txt` (`0` vulnerabilities), full SQLite unit/integration `pytest` (including `tests/test_backup_and_real_data.py`), `python -m scripts.run_real_data_experiments` against official O\*NET 29.0 (`db_29_0_text.zip` + repo excerpts), ESCO v1.2, and NYC Open Data `kpav-sd4t`, synthetic search/assessment evals, `npm audit`, `typecheck`, `lint`, and `next build`. PostgreSQL 16 `pg_dump` / `restore-verify` execution and updated Docker/E2E CI checks await authorization to push to `origin/main`.
