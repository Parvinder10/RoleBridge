# RoleBridge — Production Deployment & Operations Runbook

## 1. Production Architecture

RoleBridge separates public edge traffic, stateless application services, asynchronous background jobs, relational/vector persistence, and private document storage.

**Current Live Free-Tier Production Topology:**
- **Frontend Web:** [https://rolebridge-orcin.vercel.app](https://rolebridge-orcin.vercel.app) (Vercel)
- **Backend API:** [https://rolebridge-api.onrender.com/api/v1](https://rolebridge-api.onrender.com/api/v1) (`rolebridge-api`, Render Free Docker Web Service)
- **Database & Private Storage:** Supabase Free Plan (`rolebridge-prod`, PostgreSQL 16 + `pgvector` and private bucket `rolebridge-private`)
- **Background Worker:** Not provisioned on the current Render Free workspace (paid Starter tier required for Render `worker` services); interactive endpoints run safely through synchronous fallbacks (`run_immediately=true`, `async_mode=false`, `/resumes/{id}/extract`).

```mermaid
flowchart LR
    U["Users (Recruiters, Reviewers, Candidates)"] --> V["Vercel (Next.js App)"]
    V -->|"HTTPS + Credentials + X-CSRF-Token"| RAPI["Render Web Service (FastAPI API)"]
    RAPI --> SUPADB["Supabase PostgreSQL 16 + pgvector"]
    RAPI --> SUPASTOR["Supabase Private Storage Bucket"]
    RW["Render Background Worker"] --> SUPADB
    RW --> SUPASTOR
```

| Layer | Target Service | Responsibility |
|---|---|---|
| Frontend Web | Vercel (`frontend/` Root Directory) | Server/static UI delivery, strict `Content-Security-Policy` and security headers (`frontend/next.config.ts`, `frontend/vercel.json`) |
| Backend API | Render Web (`render.yaml`) | Auth, RBAC, REST API, deterministic assessment, search, workflows, MCP tools, MLOps routes |
| Background Worker | Render Worker (`render.yaml`) | Leases and executes `background_jobs` (async extraction, 100k ingestion/exports, deletions, session pruning) |
| Database & Vector Index | Supabase PostgreSQL 16 + `pgvector` | System-of-record relational tables, immutability triggers, FTS GIN index, HNSW `VECTOR(384)` index |
| Private Binary Storage | Supabase Storage (`STORAGE_BACKEND=supabase`) | Private bucket storage for PDF/DOCX resumes and voice recordings; never exposes public URLs |

> **Vercel Deployment Note:** Set Vercel Project **Root Directory** to `frontend` so Vercel builds the Next.js workspace and applies `frontend/vercel.json` headers (`Content-Security-Policy`, `X-Frame-Options`, `Referrer-Policy`) together with `frontend/next.config.ts`.

> **Important:** Container filesystems on Render are ephemeral unless a persistent disk is explicitly mounted. Always set `STORAGE_BACKEND=supabase` (with a private bucket) or mount a persistent volume with `ALLOW_LOCAL_EPHEMERAL_STORAGE=true`. All private artifact domains (`resumes`, `voice`, `imports`, and `exports`) route through the configured `StorageBackend`.

---

## 2. Environment Variable Reference

### Required in Production (`APP_ENV=production`)
| Variable | Service | Purpose / Constraint |
|---|---|---|
| `APP_ENV` | API, Worker | Must be `production` |
| `APP_SECRET_KEY` | API, Worker | Random string >= 32 bytes; placeholders are rejected |
| `DATABASE_URL` | API, Worker | PostgreSQL 16 (`postgresql+psycopg://...`) with `pgvector` enabled; SQLite and default passwords are rejected |
| `COOKIE_SECURE` | API | Must be `true` (HTTPS required) |
| `COOKIE_SAMESITE` | API | Use `none` when Vercel frontend and Render API are on different top-level domains, or `lax` when sharing a subdomain |
| `CORS_ORIGINS` | API | Exact `https://` origin(s), e.g. `https://app.rolebridge.example`; `*` and `http://` are rejected |
| `ALLOWED_HOSTS` | API | Comma-separated API hostnames (e.g. `api.rolebridge.example,rolebridge-api.onrender.com`); `*` is rejected |
| `STORAGE_BACKEND` | API, Worker | Set to `supabase` (or explicitly set `ALLOW_LOCAL_EPHEMERAL_STORAGE=true` only with a mounted disk) |
| `SUPABASE_URL` | API, Worker | `https://<project-ref>.supabase.co` |
| `SUPABASE_STORAGE_BUCKET` | API, Worker | Name of private Supabase Storage bucket (default `rolebridge-private`) |
| `SUPABASE_SERVICE_ROLE_KEY` | API, Worker | Secret key scoped only to backend/worker containers (never exposed to browser) |
| `NEXT_PUBLIC_API_BASE_URL` | Vercel | Public HTTPS URL of the API (e.g. `https://api.rolebridge.example/api/v1`) |

### Optional Configuration
| Variable | Default | Purpose |
|---|---|---|
| `RATE_LIMIT_ENABLED` | `true` | Enables per-IP sliding-window limits (`auth`, `upload`, `search`, `webhook`, `ai_ops`) |
| `TRUSTED_PROXY_IPS` | empty | Trusted reverse proxy IPs or CIDRs allowed to forward `X-Forwarded-For` (e.g., `10.0.0.0/8,172.16.0.0/12,127.0.0.1/32` on Render); overly broad CIDRs (`< /8` IPv4, `< /32` IPv6, `0.0.0.0/0`) are rejected at startup |
| `ORGANIZATION_TENANT_KEY` | `default` | Server-authoritative single-organization scope enforced on authenticated endpoints; mismatched client `X-Tenant-Key` headers return `403 CROSS_TENANT_ACCESS_DENIED` |
| `DEMO_LOGIN_ENABLED` | `false` | Enables `/api/v1/auth/demo-login` in development for non-admin evaluation (`RECRUITER`/`REVIEWER` or `CANDIDATE`); refuses `ADMIN` |
| `ALLOW_DEMO_LOGIN_IN_PRODUCTION` | `false` | Explicit guard required in `APP_ENV=production` before `DEMO_LOGIN_ENABLED=true` is permitted; only enable against isolated synthetic-only databases |
| `EXPOSE_API_DOCS_IN_PRODUCTION` | `false` | Keeps `/docs`, `/redoc`, and `/openapi.json` disabled (`404`) when `APP_ENV=production` unless explicitly enabled |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `5` / `10` | SQLAlchemy connection pool sizing (use session/transaction compatible pooler URL if needed; `alembic` requires direct session/port 5432 DDL connection) |
| `LLM_PROVIDER` | `deterministic_local` | Set `http_json_compat` alongside `LLM_ENDPOINT_URL` and `LLM_API_KEY_ENV` for external JSON model routing |
| `LLM_INPUT_COST_PER_1K_USD` / `LLM_OUTPUT_COST_PER_1K_USD` | unset | Enables cost estimation in `model_invocation_logs` |

---

## 3. Background Processing & Worker Options

### Operations Requiring a Background Worker

The following paths enqueue records into PostgreSQL `background_jobs` (`FOR UPDATE SKIP LOCKED` with lease recovery, retries, and DLQ). When no dedicated `worker` daemon is running, jobs stay `PENDING` unless `WORKER_INLINE_FALLBACK_ENABLED=true`, a caller passes a synchronous execution parameter, or an administrator invokes `POST /api/v1/background-jobs/drain`:

| Operation / Endpoint | Queue `job_type` | Synchronous / Single-Service Fallback |
|---|---|---|
| `POST /api/v1/resumes/{id}/extract-async` | `resume.extract_and_index` | Pass `?run_immediately=true`, set `WORKER_INLINE_FALLBACK_ENABLED=true`, or call `POST /api/v1/resumes/{id}/extract` + `/profile/extract` |
| `POST /api/v1/imports/{id}/execute` (`run_immediately=false`) | `data.import_execute` | Pass `run_immediately=true` (or enable `WORKER_INLINE_FALLBACK_ENABLED=true`) |
| `POST /api/v1/workspace/exports` (`run_immediately=false`) | `data.export_execute` | Pass `run_immediately=true` (or enable `WORKER_INLINE_FALLBACK_ENABLED=true`) |
| `POST /api/v1/workflows/{id}/run?async_mode=true` (or `auto_enqueue=true`) | `workflow.advance` | Use default `async_mode=false` / `auto_enqueue=false` (or enable `WORKER_INLINE_FALLBACK_ENABLED=true`) |
| Post-import full graph refresh / reindex / expired-session cleanup / async blob delete retries | `talent_graph.sync_full`, `search.reindex_candidate`, `lifecycle.cleanup_expired_sessions`, `storage.delete_blob` | Small imports (`<=5000` rows) sync synchronously; `WORKER_INLINE_FALLBACK_ENABLED=true` runs graph sync inline; `ADMIN` can trigger `POST /api/v1/background-jobs/drain`; `GET /api/v1/health/metrics` reports `stale_pending_count` |

### Worker Deployment Options

1. **Render Background Worker (`render.yaml` `rolebridge-worker`):** Upgrade the Render workspace from Free to Starter ($7/mo per service) and deploy the worker service defined in [render.yaml](../render.yaml) (`python -m app.modules.background_jobs.worker`).
2. **External Container Host / Cron Runner:** Run `backend/Dockerfile` with the same `DATABASE_URL`, `APP_SECRET_KEY`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `STORAGE_BACKEND=supabase` on any Docker host or scheduler:
   - Continuous daemon: `python -m app.modules.background_jobs.worker`
   - Single-batch scheduled drain: `python -m app.modules.background_jobs.worker --once`
3. **Single-Service Free-Tier Safeguards (No Extra Paid Infrastructure):** Keep `WORKER_INLINE_FALLBACK_ENABLED=true` only when short synchronous execution fits request timeouts, monitor `stale_pending_count` on `GET /api/v1/health/metrics`, and invoke `ADMIN`-gated `POST /api/v1/background-jobs/drain` after maintenance windows or scheduled jobs. Note: without a separate worker, long-running queued tasks execute synchronously within API worker limits.

---

## 4. Migration, Seeding & Privilege Hygiene Procedure

1. **Enable `pgvector` in Supabase SQL Editor (first deploy):**
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ```
2. **Run Database Migrations:**
   Paid Render plans execute `alembic upgrade head` automatically via `preDeployCommand` in [render.yaml](../render.yaml). On Render Free tier (where `Pre-Deploy Command` is disabled), generate or execute SQL migrations against PostgreSQL **before** rolling out API changes:
   ```bash
   cd backend
   alembic upgrade head
   ```
3. **Seed O\*NET v29.0 Taxonomy (idempotent):**
   ```bash
   python -m scripts.import_onet --input data/onet_v29_sample.tsv
   ```
4. **Provision and Scope Privileges Carefully:** Public `/auth/register` always creates `CANDIDATE` users only. Never assign `ADMIN` or `CANDIDATE` unnecessarily to synthetic QA accounts (`@example.com`). Promote a verified operator account via controlled SQL only when needed:
   ```sql
   INSERT INTO user_roles (user_id, role_id)
   SELECT u.id, r.id
   FROM users u, roles r
   WHERE u.email = 'operator@your-domain.com' AND r.name = 'ADMIN'
   ON CONFLICT DO NOTHING;
   ```

---

## 5. Health Checks, Logging & Security Controls

| Endpoint | Auth | Response / Purpose |
|---|---|---|
| `GET /api/v1/health/live` | Public | `{"status": "ok"}` — process liveness probe |
| `GET /api/v1/health/ready` | Public | `200 {"status": "ready"}` or `503 {"status": "unavailable"}` — database connectivity probe without exposing internals |
| `GET /api/v1/health/metrics` | `ADMIN` or `RECRUITER` | Returns aggregated API request counts, 4xx/5xx/429 counts, avg/p95 latency, database health, and `background_jobs` counts (`PENDING`, `RUNNING`, `FAILED`, `DEAD_LETTER`) |

- **Unified Access Logging & PII Redaction:** `uvicorn.access` is disabled (`--no-access-log` and logger suppression in `core/logging.py`) so every request emits a single structured JSON `rolebridge.access` record with `request_id`, `method`, `path`, sanitized `query` (redacting `token`, `secret`, `password`, `email`, `search`, `q`, `code`, `cookie`, and `signature` values to `[REDACTED]`), `status_code`, `latency_ms`, and `client_ip`.
- **Trusted Proxy IP Resolution:** `TRUSTED_PROXY_IPS` supports exact IPs and CIDRs (set to `10.0.0.0/8,172.16.0.0/12,127.0.0.1/32` for Render ingress in `render.yaml`), validates bounded prefixes at startup (`>= /8` IPv4, `>= /32` IPv6; rejects `0.0.0.0/0`), unwraps IPv4-mapped IPv6 addresses, and ignores `X-Forwarded-For` from untrusted peers.
- **Browser & OpenAPI Exposure Controls:** `frontend/next.config.ts` and `frontend/vercel.json` emit strict `Content-Security-Policy` headers (`frame-ancestors 'none'`, `object-src 'none'`, `connect-src 'self' <API_ORIGIN>`). In `APP_ENV=production`, `/docs`, `/redoc`, and `/openapi.json` remain disabled (`404`) unless `EXPOSE_API_DOCS_IN_PRODUCTION=true`, and workspace/ingestion CSV/XLSX exports neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`, `\n`).

---

## 6. Backup, Restore & Rollback

### Verified Supabase Backup State

Inspection of the live `rolebridge-prod` Supabase project confirms:
- **Plan:** Supabase **Free Plan**.
- **Scheduled Backups:** **Not active** (`Free Plan does not include project backups. Upgrade to the Pro Plan for up to 7 days of scheduled backups.`).
- **Point-in-Time Recovery (PITR):** **Not active** (Pro Plan add-on starting at $100/month).

### Logical Backup & Restoration Procedure

Until the database is upgraded to Supabase Pro, operators can run the repeatable automation in `backend/scripts/db_backup.py` before schema upgrades or bulk administrative edits and retain the encrypted artifacts off-host:

```bash
cd backend

# 1. Pre-release snapshot: creates .dump, .dump.sha256, and redacted .manifest.json,
#    pruning older dumps via --retain-count / --retain-days
python -m scripts.db_backup backup --output-dir /var/backups/rolebridge --retain-count 7 --retain-days 30

# 2. Verify checksum & restore into a dedicated non-production PostgreSQL 16 + pgvector DB
#    (script explicitly refuses when target URL matches source DATABASE_URL)
python -m scripts.db_backup restore-verify --backup-file /var/backups/rolebridge/rolebridge_backup_YYYYMMDD_HHMMSS.dump --target-url "$STAGING_DATABASE_URL"
```

`restore-verify` validates the `.sha256` checksum, runs `pg_restore --clean --if-exists --no-owner --no-privileges`, and verifies `pg_extension` (`vector`), `alembic_version`, and `trg_job_versions_immutable` triggers on the staging target. Note that `rolebridge-private` objects stored in Supabase Storage are separate from PostgreSQL dumps; export or mirror bucket objects independently if cross-region storage backups are required.

### Application & Schema Rollback

- **Vercel Frontend:** Instant alias rollback via `vercel rollback` or Vercel Dashboard Deployments -> Promote Previous Production Deployment.
- **Render Backend:** Deploy a prior verified Git commit / Docker image in Render Dashboard before rolling back database revisions.
- **Database Migrations:** Only downgrade when no production rows rely on newly added columns or constraints (`cd backend && alembic downgrade -1`), and verify `pg_dump` backup exists first.

---

## 7. Known Operational Constraints & Rate Limiting

- **Single-Process Rate Limiting Assessment:** `SlidingWindowRateLimiter` and `LoginBackoffTracker` (`core/rate_limit.py`) store sliding-window buckets and lockout counters in bounded in-memory dictionaries (`10,000` max tracked keys). Neither Redis nor Kafka is deployed in the RoleBridge stack. This design is safe for single-process deployments (`WEB_CONCURRENCY=1`, including Render Free tier); scaling to multiple API instances requires adding rate limiting at the reverse proxy/CDN (Cloudflare/Vercel/Render edge) or introducing a shared store.
- **Render Free-Tier Constraints & Auto-Deploy:** Inactive Free services sleep after ~15 minutes and incur a ~50+ second cold start on the next HTTP request; Free tier also lacks `Pre-Deploy Command` execution and dedicated `worker` instances. Inspection of GitHub repository settings (`github.com/Parvinder10/RoleBridge/settings/hooks` and `github.com/settings/installations`) further confirmed **0** webhooks and no installed Render GitHub App on `@Parvinder10`, which explains why pushes to `main` do not trigger Render `Auto-Deploy: On Commit` automatically until the repository owner installs/authorizes the Render GitHub App (manual dashboard deploy works without resetting env vars).
- **Unconfigured Optional External Providers:** No commercial LLM API (`LLM_PROVIDER=deterministic_local`), paid OCR service, GPU `faster-whisper` host, ClamAV scanner, or external issuer credential verification registry API is configured in the live environment.
- **Demo Login Isolation Boundary:** Instant UI demo login (`/api/v1/auth/demo-login`, currently enabled on the live synthetic sandbox via `DEMO_LOGIN_ENABLED=true` and `ALLOW_DEMO_LOGIN_IN_PRODUCTION=true`) enforces `auth` IP rate limits, `HttpOnly`/`Secure` cookies, CSRF validation, logout revocation, and hard exclusion of `ADMIN`. Because demo users share `ORGANIZATION_TENANT_KEY` and relational tables (`candidates`, `resumes`, `jobs`) within the configured PostgreSQL database, keep both demo flags **`false`** on any deployment holding real applicant or employer data.

---

## 8. Reproducible Isolated Staging Verification Plan

When dedicated cloud staging infrastructure is not provisioned, run full authenticated staging verification in an isolated ephemeral Docker Compose (or dedicated staging Supabase project) using synthetic seed data only:

1. **Provision Isolated Environment:**
   ```bash
   cp .env.example .env
   # Set fresh APP_SECRET_KEY (>=32 chars), TEST DB credentials, and optional STORAGE_BACKEND=supabase targeting a staging-only bucket
   docker compose up -d --build
   docker compose exec -T api python -m scripts.import_onet --input data/onet_v29_sample.tsv
   ```
2. **Seed Synthetic Staff & Verify Readiness:**
   - Create synthetic `RECRUITER`/`REVIEWER` account in the isolated database (never using production credentials or PII).
   - Confirm `GET /api/v1/health/ready` returns `200`, `rolebridge-worker` is running (`docker compose ps`), and `docker compose exec -T worker python -m app.modules.background_jobs.worker --once` drains cleanly.
3. **Execute Complete Authenticated E2E & Eval Gate:**
   ```bash
   cd frontend
   npx playwright test
   cd ../backend
   python -m evals.run_search_eval
   python -m evals.run_assessment_eval
   ```
4. **Teardown:** Destroy ephemeral staging state cleanly (`docker compose down -v`).
