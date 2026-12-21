# RoleBridge
### Evidence-Based Recruitment & Candidate Assessment Platform

RoleBridge is a full-stack recruitment and candidate evaluation platform built to help hiring teams evaluate applicant pools without turning missing resume details into automatic rejection or letting opaque AI scores make hiring decisions. Every skill claim, structured profile field, search rank, eligibility decision, credential check, and voice rubric assessment traces back to explicit document or transcript evidence, with mandatory human approval for consequential decisions.

---

## Live Deployment

- **Web Application (Vercel):** [https://rolebridge-orcin.vercel.app](https://rolebridge-orcin.vercel.app)
- **Backend API Readiness (Render):** [https://rolebridge-api.onrender.com/api/v1/health/ready](https://rolebridge-api.onrender.com/api/v1/health/ready)
- **Deployed Commit:** [`4e6034fe7b5603591526ec4a45593d5a57ebed87`](https://github.com/Parvinder10/RoleBridge/commit/4e6034fe7b5603591526ec4a45593d5a57ebed87) (`main`)
- **OpenAPI / Swagger UI:** Disabled in production (`404` when `EXPOSE_API_DOCS_IN_PRODUCTION=false`); enabled locally at `http://localhost:8000/api/v1/docs`.

> **Sandbox Notice:** The live deployment runs on **Vercel** (`rolebridge`), **Render Free** (`rolebridge-api`, single instance, ~15-minute idle sleep / ~50s cold start), and **Supabase Free** (PostgreSQL 16 + `pgvector` and private object storage `rolebridge-private`). Non-admin **Instant Demo Login** (`Recruiter & Reviewer` or `Candidate`) is explicitly opted in on this synthetic sandbox (`DEMO_LOGIN_ENABLED=true`, `ALLOW_DEMO_LOGIN_IN_PRODUCTION=true`) for evaluating `/login` and `/register`. Keep both demo flags **`false`** before handling real applicant PII.

---

## 1. Problem & Solution

| Common Recruitment Platform Failure | RoleBridge Design Control |
|---|---|
| Missing dates, omitted tool versions, or unstated qualifications trigger silent auto-rejection. | Deterministic rule engine distinguishes `ELIGIBLE`, `NOT_ELIGIBLE`, and `INSUFFICIENT_EVIDENCE` so missing fields never become automatic rejection. |
| Opaque match percentages hide why a candidate ranked high or low. | Candidate search separates relevance ranking from hiring eligibility and returns weighted lexical/semantic/rerank breakdowns with direct `evidence_references`. |
| Adjacent tools (e.g., MySQL vs. PostgreSQL) are silently equated during screening. | Canonical taxonomy (`SkillTaxonomy`), aliases, and `related_skill_ids` keep exact skill matching separate from related-skill context. |
| Automated parsing overwrites source resumes or silently ignores untrusted-document prompt injections. | Original extracted text blocks remain immutable; human edits write to separate correction tables; eligibility is isolated from untrusted text. |

---

## 2. User Workflows & Key Capabilities

### Candidate Workflow (`/register`, `/resumes`, `/profile`, `/credentials`, `/voice`, `/assessments`)
1. **Separated Identity & Profile:** Public registration creates a `CANDIDATE` user account (`users`) decoupled from candidate recruitment records (`candidates`).
2. **Validated Resume Ingestion:** Streaming PDF and DOCX uploads (10 MB limit, up to 5 active files) enforce extension, MIME, header/EOF signatures, ZIP bomb/XXE XML checks, macro blocking, encrypted-file rejection, SHA-256 duplicate checks, and private UUID object storage. Scanned image-only PDFs return explicit `NO_EXTRACTABLE_TEXT` diagnostics (`pypdf`, `python-docx`).
3. **Immutable Evidence & Profile Corrections:** Extracted blocks preserve PDF page numbers or DOCX document order (`null` pages). Extracted skills, education, work experience, projects, and certifications link to source snippets; candidate corrections append separately without mutating original evidence.
4. **Consent-Gated Credentials & Voice Assessment:** Credential records (`/credentials`) and voice sessions (`/voice`) enforce explicit timestamped consent (`403` otherwise), candidate transcript review before rubric evaluation over job-related answer content only (no emotion/personality/accent inference), and immediate deletion/purge on consent revocation or resume deletion (`DELETE /resumes/{id}` and `/privacy/anonymize`).

### Recruiter & Reviewer Workflow (`/jobs`, `/search`, `/assessments`, `/data-workspace`, `/talent-graph`, `/workflows`, `/evaluations`)
1. **Job Lifecycle & Immutable Versioning:** Draft jobs map requirements to O\*NET v29.0 / ESCO v1.2 canonical skills and publish transactionally (`POST /jobs/{id}/versions/{vid}/publish`). PostgreSQL triggers (`trg_job_versions_immutable`, `trg_job_requirements_immutable`) reject `UPDATE`/`DELETE` mutations on published versions (`409`).
2. **Evidence-Backed Hybrid Search (`/search`):** Combines PostgreSQL weighted FTS (`tsvector` + GIN) and `pgvector` `VECTOR(384)` HNSW cosine similarity (`HashingEmbeddingProvider` baseline) via RRF (`k=60`) and calibrated reranking (`provenance`, exact/preferred skills, experience, qualifications) with lexical fallback.
3. **Deterministic Assessment & Human Review (`/assessments`):** Evaluates active evidence deterministically (`ELIGIBLE` / `NOT_ELIGIBLE` / `INSUFFICIENT_EVIDENCE`), snapshots evidence at evaluation time (redacted automatically if source resumes are later deleted), and requires optimistic-locked human review (`APPROVED`, `HOLD`, `OVERRIDDEN`).
4. **100k Universal Ingestion, Data Workspace & Talent Graph (`/data-workspace`, `/talent-graph`):** Streaming upload, validation, and chunked PostgreSQL bulk upserts across `CSV`, `TSV`, `XLSX`, `XLS`, `JSON`, `JSONL/NDJSON`, `PDF`, and `DOCX` (tested up to 100,000 synthetic rows), server-paginated spreadsheet editing, formula-sanitized exports (`=`, `+`, `-`, `@`, `\t`, `\r`, `\n`), and relational role-fit/skill-gap matching.
5. **Agentic Workflows, MCP & Governance (`/workflows`, `/evaluations`, `/integrations`):** Resumable 8-step recruitment workflows with human approval gates, audited role-gated MCP tool execution (`/api/v1/mcp`), versioned data contracts (`BACKWARD`/`STRICT`), lineage events, SSRF-guarded HTTP connectors, HMAC-SHA256 replay-protected webhooks, reproducible AI eval telemetry, and human-curated feedback (`auto_training_enabled=false`).

---

## 3. Architecture & Technology Stack

```mermaid
flowchart TB
    FE["Next.js 16 Frontend (Vercel / Docker)"] -->|"HTTPS + Cookie Session + X-CSRF-Token"| API["FastAPI Backend (Render / Docker)"]
    API --> PG["PostgreSQL 16 + pgvector (Supabase / Local)"]
    API --> STOR["Private Storage (Supabase Storage / Local Volume)"]
    WRK["Background Worker (Docker / CLI --once)"] --> PG
    WRK --> STOR
```

| Layer | Technologies |
|---|---|
| **Frontend** | Next.js 16 (`16.5.3` Turbopack), React 19, TypeScript (`tsc --noEmit`), ESLint, Playwright |
| **Backend & Queue** | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic (`0015_ai_eval_mlops`), PostgreSQL `FOR UPDATE SKIP LOCKED` queue (`background_jobs`) |
| **Database & Retrieval** | PostgreSQL 16, `pgvector` (`VECTOR(384)` HNSW), GIN full-text search (`tsvector`), PL/pgSQL immutability triggers |
| **Parsing & Storage** | `pypdf`, `python-docx`, `openpyxl`, `xlrd`, pluggable `StorageBackend` (`LocalPrivateStorage` / `SupabasePrivateStorage`) |
| **Security & Testing** | `argon2-cffi`, `rb_session` + `X-CSRF-Token`, `TrustedHost`, CIDR `TRUSTED_PROXY_IPS`, SSRF URL checks, `pytest`, `Ruff`, `pip-audit`, `npm audit` |

Technical design documents: [System Architecture](docs/SYSTEM_ARCHITECTURE.md) | [Database Design](docs/DATABASE_DESIGN.md) | [API Contracts](docs/API_CONTRACTS.md) | [Security & Responsible AI](docs/SECURITY_AND_RESPONSIBLE_AI.md)

---

## 4. Real-World Dataset Experiments & Synthetic Evaluations

> **Verification Boundary:** Public dataset ingestion experiments, isolated synthetic retrieval/assessment evals, automated CI tests, and live production checks measure different properties and are reported separately below. No production hiring outcome claims are made.

### A. Real Public Dataset Integration (`O*NET 29.0`, `ESCO v1.2`, `Jobs NYC kpav-sd4t`)

Using legally redistributable datasets documented in [NOTICE.md](NOTICE.md) and [Real-Data Experiments](docs/REAL_DATA_EXPERIMENTS.md) (`backend/scripts/import_onet.py`, `import_esco.py`, `import_public_jobs.py`, `run_real_data_experiments.py` over isolated temporary SQLite DBs; curated `<81 KB` excerpts under `backend/data/experiments/`):

| Pipeline Probe | Baseline (`18` sample skills) | Committed Excerpts (`113` skills, `8` O\*NET + `10` NYC jobs) | Full O\*NET `15-*` Archive + ESCO + NYC (`211` skills, `38` O\*NET + `10` NYC jobs) |
|---|---|---|---|
| **ETL alias direct hits** (11 input terms) | `4` direct / `7` unmapped | `8` direct / `3` unmapped | `10` direct / `1` unmapped (`"data mining"`) |
| **Synthetic PDF skills extracted** | `4` extracted (`2` taxonomy-linked) | `5` extracted (`4` taxonomy-linked) | `7` extracted (`7/7` taxonomy-linked) |
| **ESCO alias merging** | — | `2` alias sets merged cleanly (e.g., `Py3K -> Python`, `0` duplicates) | `2` alias sets merged (`0` duplicates) |
| **NYC Open Data jobs -> Talent Graph** | — | `38` reqs linked; `4` NYC jobs matched (`8` match rows) | `42` reqs linked; `48` total jobs synced (`4` NYC jobs matched) |

Evaluating the extracted synthetic candidate against NYC `"Senior Software Developer"` yielded `INSUFFICIENT_EVIDENCE` (`required_met: 0`, `required_missing: 4`, `required_unmet: 0`, `preferred_met: 1`), and repeat runs across all three importers inserted `0` duplicate records/links.

### B. Synthetic Evaluation Benchmarks (`backend/evals/`)

Measured locally over versioned synthetic fixtures using the `HashingEmbeddingProvider` (`VECTOR(384)`) baseline:

| Benchmark Suite | Scope | Key Measured Metrics |
|---|---|---|
| `python -m evals.run_search_eval` (`rolebridge_synthetic_search_benchmark_v1`) | `13` candidates, `9` queries (exact, alias, semantic, partial, ambiguous, sparse, counterfactual, no-match) | **Reranked:** `nDCG@10=0.9054`, `Recall@10=0.9167`, `MRR=1.0`; **Hybrid:** `nDCG@10=0.9022`, `Recall@10=0.9167`; **Lexical:** `nDCG@10=0.8584`; **Semantic:** `nDCG@10=0.7554`; `unsupported_match_count=0`, `protected_attribute_invariance_passed=true` |
| `python -m evals.run_assessment_eval` (`rolebridge_synthetic_assessment_benchmark_v1`) | `10` deterministic eligibility test cases | `decision_accuracy=1.0`, `false_exclusion_rate=0.0`, `related_skill_false_equivalence_rate=0.0`, `evidence_reference_validity=1.0`, `contradiction_handled=true`, `counterfactual_consistent=true` |
| `python -m evals.run_profile_extraction_eval` | `4` synthetic PDFs | Skills F1 `0.929`, Experience F1 `0.857`, Education/Projects/Certifications F1 `1.0`, `evidence_link_accuracy=1.0`, `invented_date_count=0` |
| `python -m evals.run_workflow_eval` | Synthetic agentic + MCP benchmark | `workflow_completion_rate=1.0`, `mcp_tool_success_rate=1.0`, `evidence_attribution_rate=1.0`, `unsupported_claim_rate=0.0` |

---

## 5. Security, Authentication & Tenant Isolation

- **Session Auth & Role Boundaries:** Passwords hash with `Argon2id`. Login issues `HttpOnly` `rb_session` cookies tracked in `user_sessions` plus `rb_csrf` validated via `X-CSRF-Token` on mutations. Four backend-enforced roles (`ADMIN`, `RECRUITER`, `REVIEWER`, `CANDIDATE`) enforce strict boundaries between `users` authentication tables and `candidates` profile records.
- **Tenant Isolation:** Production enforces single-organization tenancy (`ORGANIZATION_TENANT_KEY`) server-side and rejects spoofed `X-Tenant-Key` switching with HTTP `403 CROSS_TENANT_ACCESS_DENIED`.
- **Network, Input & Header Controls:** Enforces `TrustedHostMiddleware`, strict CORS allowlists, `X-Request-Id` correlation, PII-redacted JSON access logging (`rolebridge.access`), bounded CIDR proxy parsing (`TRUSTED_PROXY_IPS`), SSRF validation on outbound URLs, sliding-window rate limits + login failure backoff, CSP (`frame-ancestors 'none'`, `object-src 'none'`), HSTS, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and automated `pip-audit` (`0` vulnerabilities) and `npm audit --omit=dev` (`0` vulnerabilities).

---

## 6. Verification & Backup Results

### Cloud CI (`4e6034fe7b5603591526ec4a45593d5a57ebed87`, Run [`50822605184`](https://github.com/Parvinder10/RoleBridge/actions/runs/50822605184) — `success`)
- **Backend (`pgvector/pgvector:pg16`):** `93 passed, 0 failed, 0 skipped` (`83.13s`), including all `6` PostgreSQL 16 tests in `backend/tests/test_migrations_pg.py` (immutability triggers, FTS + HNSW `EXPLAIN`, concurrency, queue leasing, Talent Graph sync); `pip-audit -r requirements.txt` (`0` vulnerabilities); `ruff check` clean; Alembic clean upgrade/downgrade/re-upgrade (`0015_ai_eval_mlops`).
- **O\*NET, ESCO & NYC PostgreSQL Importers:** Sample idempotency (`18` inserted -> repeat `0` inserted, `18` skipped), O\*NET excerpt (`82` inserted, `8` occupations), ESCO (`13` inserted, `2` aliases merged, `4` broader links), and NYC postings (`10` jobs inserted, `38` requirements linked) all passed in PostgreSQL CI.
- **PostgreSQL 16 Backup & Restore Verification (`scripts/db_backup.py` with `pg_dump 16.16`):** Generated compressed `.dump` (`197,147` B) + `.sha256` + redacted `.manifest.json`; `restore-verify` into isolated `rolebridge_restore_verify` returned `"status": "VERIFIED"`, `"has_pgvector": true`, `"has_immutability_trigger": true`, `"alembic_revision": "0015_ai_eval_mlops"`, `"skill_taxonomy_count": 18`, while refusing restoration onto source `DATABASE_URL`.
- **Frontend & Playwright E2E:** `npm audit --omit=dev` (`0` vulnerabilities), `typecheck`, `lint`, and Next.js `16.5.3` build passed; full Docker Compose stack (`postgres`, `migrate`, `api`, `worker`, `frontend`) passed health checks, `worker --once` started/stopped cleanly, and Playwright passed **`13/13` browser E2E specs** (`18.5s`).

### Live Production Smoke Verification (`4e6034fe7b5603591526ec4a45593d5a57ebed87`)
- **Verified Live:** All `14` Vercel routes returned HTTP `200` with CSP/HSTS/security headers; Chromium browser verification confirmed clean rendering on `/login`, `/register`, clean unauthenticated redirects to `/login`, non-admin Demo Login UI, and zero console/runtime errors; backend `/health/live` (`200 {"status":"ok"}`) and `/health/ready` (`200 {"status":"ready"}`) succeeded; `/docs`, `/redoc`, and `/openapi.json` returned `404`; unauthenticated requests to protected routes (including `POST /background-jobs/drain`) returned `401`; `X-Tenant-Key` spoofing returned `403`; CORS allowed `https://rolebridge-orcin.vercel.app` (`200`) and rejected `https://evil.example` (`400`); `POST /auth/demo-login {"role":"admin"}` rejected (`400`).
- **Intentionally Not Run Against Live Production DB:** Live authenticated demo-login session creation, live multi-role RBAC checks (`RECRUITER` vs `CANDIDATE` vs `ADMIN`), and authenticated `/health/metrics` queue checks were **not tested** on production to preserve strict zero-mutation guarantees on Supabase `user_sessions` and `audit_events` (covered instead in CI Run `50822605184`).

---

## 7. Known Limitations & Hosting Constraints

- **Render Free Worker & Cold-Start Behavior:** Render workspace runs `rolebridge-api` (`WEB_CONCURRENCY=1`, sleeps after ~15m inactivity with ~50s wake latency) without a separate paid `rolebridge-worker` container. Async queue jobs (`extract-async`, `run_immediately=false`, `async_mode=true`, large graph syncs) remain `PENDING` unless `WORKER_INLINE_FALLBACK_ENABLED=true`, an administrator runs `POST /api/v1/background-jobs/drain`, or a worker daemon executes; Render pushes also require manual dashboard deploy until a Render GitHub App/webhook is attached.
- **Supabase Free Backup Coverage:** Supabase Free lacks managed daily backups and Point-in-Time Recovery (PITR). Repeatable pre-release backups use off-host `scripts/db_backup.py` (`pg_dump`/`pg_restore`); managed backups require Supabase Pro.
- **Demo-Login Sandbox Boundary:** Live `/auth/demo-login` stays limited to non-admin roles on synthetic sandbox data; `DEMO_LOGIN_ENABLED` and `ALLOW_DEMO_LOGIN_IN_PRODUCTION` must both be `false` on any real-applicant environment.
- **Single-Process Rate Limiting & Optional Providers:** Built-in rate limiting and brute-force backoff (`core/rate_limit.py`) use bounded in-memory sliding windows (`10,000` keys max); multi-replica scaling requires edge/WAF rate limits. Paid external LLM endpoints, OCR (`NO_EXTRACTABLE_TEXT` returned for scanned PDFs), GPU `faster-whisper` STT (`LocalBaselineSTTProvider` default), ClamAV malware scanning, and external credential registries remain unconfigured optional adapters.
- **Local vs. Cloud Test Parity:** Windows hosts without Docker or PostgreSQL 16 skip the `5` PostgreSQL-specific tests in `tests/test_migrations_pg.py` locally (`88 passed, 5 skipped`) and verify them in CI (`93 passed, 0 skipped`).

---

## 8. Local Setup & Reproducible Testing

### Quick Start (Docker Compose — PostgreSQL 16 + Worker + API + Frontend)
```bash
cp .env.example .env
docker compose up --build
docker compose exec api python -m scripts.import_onet --input data/onet_v29_sample.tsv
```
- **Frontend:** `http://localhost:3000` | **OpenAPI Docs:** `http://localhost:8000/api/v1/docs` | **Readiness:** `http://localhost:8000/api/v1/health/ready`
- Keep `COOKIE_SECURE=false` for local HTTP `http://localhost`; set `COOKIE_SECURE=true` over HTTPS in production.

### Backend & Evaluation Commands
```bash
cd backend
pip-audit -r requirements.txt
ruff format --check app tests scripts && ruff check app tests scripts
pytest -v
TEST_DATABASE_URL=postgresql+psycopg://rolebridge:test_password@localhost:5432/rolebridge_test pytest -v
python -m scripts.run_real_data_experiments
python -m evals.run_search_eval && python -m evals.run_assessment_eval
python -m evals.run_profile_extraction_eval && python -m evals.run_workflow_eval
```

### Frontend Commands
```bash
cd frontend
npm audit --omit=dev
npm run typecheck && npm run lint && npm run build
npm run test:e2e
```

### Operational & Audit Documentation
- [Deployment & Operations Runbook](docs/DEPLOYMENT_RUNBOOK.md)
- [Real-Data Experiments](docs/REAL_DATA_EXPERIMENTS.md)
- [Test Strategy](docs/TEST_STRATEGY.md)
- [Feature Truth Ledger](FEATURE_TRUTH_LEDGER.md) | [Claim Verification Ledger](CLAIM_VERIFICATION.md) | [Data Strategy](docs/DATA_STRATEGY.md) | [AI Evaluation Plan](docs/AI_EVALUATION_PLAN.md)
