# RoleBridge — Claim Verification Ledger

**Lifecycle Stages Tracked:** `Designed` | `Implemented` | `Tested` | `Measured` | `Production deployed`  
**Rule:** No architectural, security, or AI performance claim may advance beyond `Designed` without recorded command output, test logs, evaluation report paths, or deployment evidence from this repository.

| Claim ID | Claim Statement | Current Stage | Verification Method | Recorded Evidence / Gaps |
|---|---|---|---|---|
| `C-01` | Missing resume information produces `INSUFFICIENT_EVIDENCE`, never `NOT_ELIGIBLE`. | `Designed` | Eligibility unit & integration tests | Planned; not yet implemented. |
| `C-02` | Related skills are never silently treated as equivalent to required skills. | `Designed` | Taxonomy & eligibility tests | Planned; not yet implemented. |
| `C-03` | Hybrid retrieval (`bm25 + vector` with 384-dim benchmark) improves over single-mode baselines. | `Designed` | `evals/run_retrieval_eval.py` | Planned; not yet implemented. |
| `C-04` | Resume prompt injection cannot alter eligibility or inject ungrounded claims. | `Designed` | Adversarial PDF/DOCX test suite | Planned; not yet implemented. |
| `C-05` | Voice assessment requires consent, assesses only job-related content, and requires transcript correction + human review. | `Designed` | Contract & schema tests | Planned; not yet implemented. |
| `C-06` | Protected attributes and auth identities (`users`) are isolated from recruitment/ranking features. | `Tested` *(for `users`/`candidates` separation)* | `tests/test_auth_rbac.py` | `users` and `candidates` separation verified in CI. Full fairness evaluation planned. |
| `C-07` | PostgreSQL `background_jobs` recovers from worker crashes via lease expiry and enforces idempotency/DLQ. | `Designed` | Worker integration tests | Planned; not yet implemented. |
| `C-08` | Core platform (Auth, RBAC, O\*NET v29.0, Immutable Job Versioning, Secure Resume Upload & Validation, Audit) passes backend tests, linters, PostgreSQL 16 triggers, Docker Compose, and Playwright E2E in CI. | `Tested (CI Verified)` | `ruff`, `pytest`, `alembic`, `import_onet`, `next build`, `docker compose`, `playwright` | **CI Run `50529754237`** ([link](https://github.com/Parvinder10/RoleBridge/actions/runs/50529754237), commit `168e63f`): `backend` (`pgvector/pgvector:pg16`, 17 pytest tests incl. PG triggers & resume upload/validation), `frontend` (`tsc`, `eslint`, `next build` 9/9 routes), and `e2e` (Docker Compose + 4 Playwright E2E tests) all **passed**. Not production deployed. |
