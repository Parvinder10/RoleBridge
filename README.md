# RoleBridge — Phase 1 Foundation

Evidence-based recruitment and candidate assessment platform.  
**Current Phase:** Phase 1 (Foundation: Auth, RBAC, Separate Candidate Profiles, O\*NET v29.0 Taxonomy, Immutable Job Versioning, Audit Events, and Essential Frontend).

> **Note:** Resume parsing, AI extraction, candidate ranking, and voice assessment are intentionally **not** implemented in Phase 1 (scheduled for Phases 2–4).

---

## 1. Quick Start (Docker Compose)

1. Copy the environment template:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` to set a strong `APP_SECRET_KEY` (at least 32 bytes) and `POSTGRES_PASSWORD`.

2. Start PostgreSQL 16 (`pgvector`), FastAPI backend (runs `alembic upgrade head` on startup), and Next.js frontend:
   ```bash
   docker compose up --build
   ```

3. Import the O\*NET v29.0 skill taxonomy sample (idempotent):
   ```bash
   docker compose exec api python -m scripts.import_onet --input data/onet_v29_sample.tsv
   ```

4. Access:
   - Frontend: `http://localhost:3000`
   - Backend OpenAPI Docs: `http://localhost:8000/api/v1/docs`
   - Health: `http://localhost:8000/api/v1/health/ready`

---

## 2. Cookie & Session Configuration (Local Dev vs. Production)

RoleBridge uses server-side sessions (`user_sessions` table) with an `HttpOnly` session cookie (`rb_session`) and a CSRF token (`rb_csrf` + `X-CSRF-Token` header on mutating requests):

| Setting | Local Development (`http://localhost`) | Production (`https://...`) |
|---|---|---|
| `COOKIE_SECURE` | `false` *(browsers will not send `Secure` cookies over plain HTTP)* | **`true`** *(mandatory over HTTPS)* |
| `COOKIE_SAMESITE` | `lax` | `lax` or `strict` |
| `CORS_ORIGINS` | `http://localhost:3000` | Exact production frontend origin |

---

## 3. Running Tests

### Backend (`pytest` + `ruff`)
```bash
cd backend
ruff check app tests scripts
pytest -v
```
To run against PostgreSQL 16 (including PostgreSQL immutability trigger verification):
```bash
TEST_DATABASE_URL=postgresql+psycopg://rolebridge:test_password@localhost:5432/rolebridge_test pytest -v
```

### Frontend (`tsc`, `eslint`, `next build`, Playwright E2E)
```bash
cd frontend
npm run typecheck
npm run lint
npm run build
npm run test:e2e
```

---

## 4. Troubleshooting
- **403 `CSRF_FAILED` on POST/PATCH/DELETE:** Ensure requests include `credentials: "include"` and the `X-CSRF-Token` header matching the `rb_csrf` cookie.
- **Session cookie not saved in local browser:** Verify `COOKIE_SECURE=false` in `.env` when accessing over `http://localhost`.
- **O\*NET Attribution:** See [NOTICE.md](NOTICE.md) for CC BY 4.0 attribution.

## 5. CI Verification Gate (`.github/workflows/ci.yml`)

GitHub Actions CI is configured with three jobs (`backend`, `frontend`, `e2e`) covering:
- `pgvector/pgvector:pg16` service provisioning
- Alembic `upgrade head` -> `downgrade base` -> `upgrade head`
- O\*NET v29.0 import and repeat-import idempotency against PostgreSQL 16
- `pytest` including PostgreSQL immutability trigger tests (`trg_job_versions_immutable`, `trg_job_requirements_immutable`)
- `tsc --noEmit`, `eslint .`, `next build`, and full Docker Compose + Playwright E2E

> **Latest CI Verification:** Passed on GitHub Actions (`Run ID: 50527791042`, commit `d789baa`) — [View Workflow Run](https://github.com/Parvinder10/RoleBridge/actions/runs/50527791042). Passing CI establishes CI verification only, not production deployment.
- **403 `CSRF_FAILED` on POST/PATCH/DELETE:** Ensure requests include `credentials: "include"` and the `X-CSRF-Token` header matching the `rb_csrf` cookie.
- **Session cookie not saved in local browser:** Verify `COOKIE_SECURE=false` in `.env` when accessing over `http://localhost`.
- **O\*NET Attribution:** See [NOTICE.md](NOTICE.md) for CC BY 4.0 attribution.
