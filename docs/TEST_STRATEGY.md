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
| **GitHub Actions CI (`ubuntu-latest`)** | Repeatable `pip-audit` & `npm audit --omit=dev`, PostgreSQL 16 (`16.16`) + `pgvector` migrations (clean upgrade/downgrade/re-upgrade through `0015_ai_eval_mlops`), O\*NET + ESCO + NYC idempotency, real `db_backup.py` `backup` + `restore-verify`, unskipped `pytest` (`test_migrations_pg.py`), full Docker Compose stack (`postgres`, `migrate`, `api`, `worker`, `frontend`), `worker --once`, and full Playwright browser E2E (`13` specs). | Uses seeded/public-excerpt fixtures only (`data/experiments/`). |
| **Isolated Staging** | Full authenticated workflows executed against ephemeral isolated DB/storage/URLs without touching production user data. | No dedicated persistent cloud staging environment is provisioned on Free-tier hosting; see the [Reproducible Staging Plan](DEPLOYMENT_RUNBOOK.md#8-reproducible-isolated-staging-verification-plan). |
| **Live Production (Free Tier)** | Non-mutating HTTPS and read-only Chromium checks against Vercel (`rolebridge-orcin.vercel.app`) and Render (`rolebridge-api.onrender.com`): readiness/liveness, `14` frontend routes, CSP/HSTS/security headers, disabled `/docs`/`/redoc`/`/openapi.json` (`404`), unauthenticated `401` enforcement (including `/background-jobs/drain`), `X-Tenant-Key` `403`, CORS allowlist/rejection, and `demo-login` admin validation rejection (`400`). | No persistent `rolebridge-worker` container on Render Free; live authenticated demo-login, RBAC role matrix, and `/health/metrics` writes are omitted on prod to keep Supabase DB unmodified. |

---

## 5. Latest Recorded Verification Runs

- **Deployed Release (`4e6034fe7b5603591526ec4a45593d5a57ebed87`, GitHub Actions Run [`50822605184`](https://github.com/Parvinder10/RoleBridge/actions/runs/50822605184)):** **`completed / success`**:
  - `backend`: `pgvector/pgvector:pg16`, `pip-audit -r requirements.txt` (`0` vulnerabilities), `ruff check`, Alembic upgrade/downgrade/re-upgrade (`0015_ai_eval_mlops`), O\*NET (`18` sample repeat idempotency + `82` excerpt skills / `8` occupations), ESCO (`13` skills, `2` aliases merged, `4` links), NYC (`10` jobs, `38` requirements), `db_backup.py` `backup` (`pg_dump 16.16`, `197,147` B) + `restore-verify` (`VERIFIED`, `has_pgvector=true`, `has_immutability_trigger=true`), and `pytest -v` (**93 passed, 0 failed, 0 skipped** in `83.13s`, including all `6` tests in `tests/test_migrations_pg.py`).
  - `frontend`: `npm ci`, `npm audit --omit=dev` (`0` vulnerabilities), `typecheck`, `lint`, and Next.js `16.5.3` Turbopack production build (`19/19` static tasks across `20` routes).
  - `e2e`: Docker Compose startup, `worker --once` start/stop check, and Playwright browser E2E (**13 passed in 18.5s**, `0` failed, `0` skipped).
- **Local Verification (`e52d267` / `4e6034f`, Windows host without local PG16/Docker):**
  - `ruff`, `pip-audit -r requirements.txt` (`0`), SQLite `pytest -v` (**88 passed, 5 PostgreSQL tests skipped**), `scripts.run_real_data_experiments` (full O\*NET 29.0 `db_29_0_text.zip` `15-*` archive + excerpts), `evals.run_search_eval`, `evals.run_assessment_eval`, `evals.run_profile_extraction_eval`, `evals.run_workflow_eval`, `npm audit` (`0`), `typecheck`, `lint`, and `next build`.
- **Live Production Deployment & Verification (`4e6034fe7b5603591526ec4a45593d5a57ebed87`):**
  - Vercel (`rolebridge-orcin.vercel.app`) `Ready` (`0` build errors) and Render `rolebridge-api` (`rolebridge-api.onrender.com`) `Live` (`dep-dckjp0m1egvs73f04pq0`), both verified on commit `4e6034fe7b5603591526ec4a45593d5a57ebed87` with non-destructive live smoke tests passing across read-only routes, headers, CORS, disabled OpenAPI, tenant isolation, and Chromium render checks (with authenticated DB-writing smoke checks omitted by policy).
