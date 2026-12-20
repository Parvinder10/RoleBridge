# RoleBridge — Release Gap & Claim Verification Audit

This document records the engineering verification status of RoleBridge capabilities, security/reliability controls, and remaining gaps prior to release.

## Classification Criteria

- **IMPLEMENTED + VERIFIED:** Code exists and has been executed and verified in the target runtime (PostgreSQL 16 + `pgvector`, Docker Compose, Playwright, or synthetic evaluation harness).
- **IMPLEMENTED BUT NOT VERIFIED:** Code and unit/API tests exist locally (SQLite/TestClient), but PostgreSQL 16 / Docker Compose / live CI execution is still pending or requires a live deployment environment.
- **PARTIALLY IMPLEMENTED:** Core mechanism is implemented, with explicit remaining scope documented.
- **NOT IMPLEMENTED:** Designed or planned, not present in the codebase.
- **DEFERRED WITH REASON:** Intentionally scoped out for the current modular monolith release.

## Capability & Control Matrix

| Area | Status | Evidence / Implementation | Remaining Gap / Limitation |
|---|---|---|---|
| Auth, Sessions, CSRF & RBAC (`users` separate from `candidates`) | `IMPLEMENTED + VERIFIED` | `app/modules/auth/`, `tests/test_auth_rbac.py`, [CI Run 50545797514](https://github.com/Parvinder10/RoleBridge/actions/runs/50545797514) | Single-process in-memory rate limiter (`SlidingWindowRateLimiter`); multi-replica deployments would require shared rate-limit state. |
| Job Creation, Publishing & Immutable `job_versions` (PG Triggers) | `IMPLEMENTED + VERIFIED` | `app/modules/jobs/`, `0001_phase1_foundation`, `tests/test_migrations_pg.py`, CI Run `50545797514` | None within current scope. |
| O*NET v29.0 Skill Taxonomy Sample Import | `IMPLEMENTED + VERIFIED` | `scripts/import_onet.py`, `tests/test_onet_import.py`, CI Run `50545797514` | Sample taxonomy subset (`18` core skills) rather than full O*NET catalog. |
| Secure Resume Upload, Validation & Private Storage | `IMPLEMENTED + VERIFIED` | `app/modules/resumes/`, `app/core/storage.py`, `tests/test_resumes.py`, CI Run `50545797514` | Format/structural validation only; no external ClamAV/malware scanner in local dev. |
| PDF/DOCX Extraction, Evidence Preservation & Structured Profiles | `IMPLEMENTED + VERIFIED` | `app/modules/extraction/`, `app/modules/profiles/`, `tests/test_extraction.py`, `tests/test_profiles.py`, [CI Run 50664843370](https://github.com/Parvinder10/RoleBridge/actions/runs/50664843370) | Rule-based extraction only; 4-sample synthetic eval (`evals/run_profile_extraction_eval.py`). |
| Hybrid Candidate Search (PG FTS + `pgvector` HNSW + RRF `k=60`) | `IMPLEMENTED + VERIFIED` | `app/modules/search/`, `0005_candidate_search_index`, `evals/run_search_eval.py`, CI Run `50664843370` | Uses deterministic `HashingEmbeddingProvider` (384-dim baseline). Lexical FTS currently outperforms Hybrid on `nDCG@10` on the synthetic benchmark. |
| Evidence-Based Candidate Assessment & Human Review | `IMPLEMENTED + VERIFIED` | `app/modules/assessments/`, `0006_candidate_assessments`, `tests/test_assessments.py`, `tests/test_migrations_pg.py`, CI Run `50664843370` | Evaluated on 10-case synthetic benchmark (`evals/run_assessment_eval.py`); real-world clinical/production validation not yet performed. |
| P0 Reliability & Security Hardening (request IDs, rate limiting, login backoff, non-root Docker, separate `migrate`, DB pool/timeouts) | `IMPLEMENTED + VERIFIED` | `app/core/rate_limit.py`, `app/core/errors.py`, `backend/Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml`, `tests/test_reliability_security.py`, CI Run `50664843370` | Single-process in-memory limiter (`SlidingWindowRateLimiter`). |
| Durable PostgreSQL Background Job Queue (`background_jobs` + `worker`) | `IMPLEMENTED + VERIFIED` | `0007_jobs_queue_and_lifecycle`, `app/modules/background_jobs/`, `docker-compose.yml` (`worker`), `tests/test_background_jobs_lifecycle.py`, CI Run `50664843370` | None within single-region modular monolith scope. |
| Candidate Data Export & Account Anonymization | `IMPLEMENTED + VERIFIED` | `app/modules/privacy/`, `tests/test_background_jobs_lifecycle.py`, CI Run `50664843370` | None within current scope. |
| Consent-Gated Voice Assessment & Private Audio Storage | `IMPLEMENTED + VERIFIED` | `0008_voice_assessments`, `app/modules/voice/`, `frontend/src/app/voice/page.tsx`, `tests/test_voice_assessment.py` | Verified in [CI Run 50664843370](https://github.com/Parvinder10/RoleBridge/actions/runs/50664843370). Uses `LocalBaselineSTTProvider` baseline rather than bundled `faster-whisper` GPU model. |
| Universal Ingestion & 100k ETL Pipeline | `IMPLEMENTED BUT NOT VERIFIED (PG16 Pending)` | `0009_data_workspace`, `app/modules/ingestion/`, `tests/test_universal_ingestion_and_100k.py` | Verified locally on SQLite (`CSV`, `TSV`, `XLSX`, `XLS`, `JSON`, `JSONL`, `PDF`, `DOCX`, 100k-row synthetic import). PostgreSQL 16 CI execution pending commit/push authorization. |
| Manual Data Workspace (100k Grid, Bulk Edit, Exports) | `IMPLEMENTED BUT NOT VERIFIED (PG16 & E2E Pending)` | `app/modules/workspace/`, `frontend/src/app/data-workspace/page.tsx`, `tests/test_workspace_and_talent_graph.py` | Verified locally on SQLite + `next build`. PostgreSQL 16 GIN FTS & Playwright E2E execution pending commit/push authorization. |
| PostgreSQL Talent Graph & Data Intelligence | `IMPLEMENTED BUT NOT VERIFIED (PG16 & E2E Pending)` | `0010_talent_graph`, `app/modules/talent_graph/`, `frontend/src/app/talent-graph/page.tsx`, `tests/test_workspace_and_talent_graph.py` | Verified locally on SQLite + `next build`. PostgreSQL 16 `ON CONFLICT` & Playwright E2E execution pending commit/push authorization. |
| Adversarial LLM Prompt-Injection Suite (`C-04`) | `PARTIALLY IMPLEMENTED` | Adversarial DOCX/PDF upload tests in `tests/test_resumes.py` | No external LLM extraction provider is active; prompt-injection tests for LLM-based extractors remain deferred until an LLM provider is wired. |
| Cloud Object Storage (S3/GCS) & Production Deployment | `NOT IMPLEMENTED` | `StorageBackend` protocol in `app/core/storage.py` | Only `LocalPrivateStorage` is implemented; production cloud storage and live deployment are not configured. |
