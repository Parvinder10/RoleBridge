# RoleBridge — Production Deployment & Operations Runbook

## 1. Production Architecture

RoleBridge separates public edge traffic, stateless application services, asynchronous background jobs, relational/vector persistence, and private document storage:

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
| Frontend Web | Vercel (`frontend/`) | Server/static UI delivery, CSP/security headers (`frontend/next.config.ts`, `frontend/vercel.json`) |
| Backend API | Render Web (`render.yaml`) | Auth, RBAC, REST API, deterministic assessment, search, workflows, MCP tools, MLOps routes |
| Background Worker | Render Worker (`render.yaml`) | Leases and executes `background_jobs` (async extraction, 100k ingestion/exports, deletions, session pruning) |
| Database & Vector Index | Supabase PostgreSQL 16 + `pgvector` | System-of-record relational tables, immutability triggers, FTS GIN index, HNSW `VECTOR(384)` index |
| Private Binary Storage | Supabase Storage (`STORAGE_BACKEND=supabase`) | Private bucket storage for PDF/DOCX resumes and voice recordings; never exposes public URLs |

> **Important:** Container filesystems on Render are ephemeral unless a persistent disk is explicitly mounted. Always set `STORAGE_BACKEND=supabase` (with a private bucket) or mount a persistent volume with `ALLOW_LOCAL_EPHEMERAL_STORAGE=true`.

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
| `TRUSTED_PROXY_IPS` | empty | Trusted reverse proxy peer IPs allowed to forward `X-Forwarded-For` |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `5` / `10` | SQLAlchemy connection pool sizing (use session/transaction compatible pooler URL if needed; `alembic` requires direct session/port 5432 DDL connection) |
| `LLM_PROVIDER` | `deterministic_local` | Set `http_json_compat` alongside `LLM_ENDPOINT_URL` and `LLM_API_KEY_ENV` for external JSON model routing |
| `LLM_INPUT_COST_PER_1K_USD` / `LLM_OUTPUT_COST_PER_1K_USD` | unset | Enables cost estimation in `model_invocation_logs` |

---

## 3. Migration & Release Procedure

1. **Enable `pgvector` in Supabase SQL Editor (first deploy):**
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ```
2. **Run Database Migrations (pre-deploy step):**
   Render executes `alembic upgrade head` via `preDeployCommand` in `render.yaml` before routing traffic to new API instances, or run manually against a direct PostgreSQL URL:
   ```bash
   cd backend
   alembic upgrade head
   ```
3. **Seed O\*NET v29.0 Taxonomy (idempotent):**
   ```bash
   python -m scripts.import_onet --input data/onet_v29_sample.tsv
   ```
4. **Provision Initial Admin User:** Create initial privileged accounts via controlled operational scripts or bootstrap procedures; public registration only grants `CANDIDATE`.

---

## 4. Health Checks & Monitoring

| Endpoint | Auth | Response / Purpose |
|---|---|---|
| `GET /api/v1/health/live` | Public | `{"status": "ok"}` — process liveness probe |
| `GET /api/v1/health/ready` | Public | `200 {"status": "ready"}` or `503 {"status": "unavailable"}` — database connectivity probe without exposing internals |
| `GET /api/v1/health/metrics` | `ADMIN` or `RECRUITER` | Returns aggregated API request counts, 4xx/5xx/429 counts, avg/p95 latency, database health, and `background_jobs` counts (`PENDING`, `RUNNING`, `FAILED`, `DEAD_LETTER`) |

---

## 5. Backup, Restore & Rollback

- **Backups:** Enable automated daily backups and Point-in-Time Recovery (PITR) on Supabase PostgreSQL. Take a logical snapshot prior to schema migrations:
  ```bash
  pg_dump --format=custom --no-owner "$DIRECT_DATABASE_URL" > rolebridge_pre_release.dump
  ```
- **Restore Verification:** Restore into a staging Postgres 16 + `pgvector` instance with `pg_restore --clean --if-exists` and run `GET /api/v1/health/ready` + smoke checks.
- **Application Rollback:** Redeploy the previous healthy container revision on Render and Vercel before downgrading schema migrations.
- **Migration Rollback:** Only downgrade migrations if no irreversible production data writes depend on the new revision:
  ```bash
  cd backend
  alembic downgrade -1
  ```

---

## 6. Known Operational Limitations

- **Single-Process Rate Limiting:** `SlidingWindowRateLimiter` stores per-IP sliding windows in process memory. Multi-instance API deployments should additionally configure rate limiting at Cloudflare/Render/reverse-proxy edge layers.
- **External Providers:** No external commercial LLM, OCR engine, or third-party ATS webhook secrets are pre-provisioned; deterministic local baselines remain active unless configured via environment variables.
