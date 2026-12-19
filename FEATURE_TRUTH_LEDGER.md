# RoleBridge — Feature Truth Ledger

**Lifecycle Stages Tracked:** `Designed` | `Implemented` | `Tested` | `Measured` | `Production deployed`  
**Rule:** A stage may be marked `Yes` only when verifiable code, test logs, evaluation reports, or deployment records exist in this repository.

| Feature ID | Feature Name | Target Phase | Designed | Implemented | Tested | Measured | Production deployed | Verification Notes |
|---|---|---|---|---|---|---|---|---|
| `F-01` | Auth & Simple Initial RBAC (`ADMIN`, `RECRUITER`, `REVIEWER`, `CANDIDATE`; `users` separate from `candidates`; Argon2id + HTTP-only cookies + CSRF) | Phase 1 | `Yes` | `Yes` | `Yes (SQLite/TestClient)` | `No` | `No` | Verified in `tests/test_auth_rbac.py` (7 tests passed: Argon2id, prod config validation, duplicate registration, role escalation prevention, cookie attributes, CSRF missing/invalid/valid, session expiry/tampering, reviewer/recruiter/admin boundaries, log/audit redaction). PG + Playwright E2E pending Docker/CI. |
| `F-02` | Job Creation, Draft Editing, Publishing & Immutable `job_versions` | Phase 1 | `Yes` | `Yes` | `Yes (SQLite/TestClient)` | `No` | `No` | App-level immutability & versioning verified in `tests/test_jobs_versioning.py` (1 passed). PG triggers (`trg_job_versions_immutable`, `trg_job_requirements_immutable`) implemented in Alembic `0001`, skipped locally (`No PostgreSQL on host`). |
| `F-03` | O\*NET v29.0 Skill Taxonomy Import & CC BY 4.0 Attribution | Phase 1 | `Yes` | `Yes` | `Yes (SQLite)` | `No` | `No` | Reproducible & idempotent import verified in `tests/test_onet_import.py` (2 passed). Attribution in `NOTICE.md`. |
| `F-04` | PostgreSQL Job Queue (leases, crash recovery, idempotency, backoff, DLQ) | Phase 2 | `Yes` | `No` | `No` | `No` | `No` | Preserved in blueprint for Phase 2; intentionally omitted in Phase 1. |
| `F-05` | Secure Resume Upload & Validation (PDF/DOCX) | Phase 2 | `Yes` | `No` | `No` | `No` | `No` | Deferred to Phase 2. |
| `F-06` | Page-Level Evidence Extraction, Schema/Evidence Validation & Corrections | Phase 2 | `Yes` | `No` | `No` | `No` | `No` | Deferred to Phase 2. |
| `F-07` | Deterministic Eligibility (`ELIGIBLE` / `NOT_ELIGIBLE` / `INSUFFICIENT_EVIDENCE`) | Phase 2 | `Yes` | `No` | `No` | `No` | `No` | Deferred to Phase 2. |
| `F-08` | Hybrid Retrieval & Replaceable 384-dim Embeddings | Phase 3 | `Yes` | `No` | `No` | `No` | `No` | Deferred to Phase 3. |
| `F-09` | Consent-Gated Voice Assessment (content-only rubric, transcript correction, human review) | Phase 4 | `Yes` | `No` | `No` | `No` | `No` | Deferred to Phase 4. |
| `F-10` | Private Audio Storage, Access Auditing & Retention Deletion | Phase 4 | `Yes` | `No` | `No` | `No` | `No` | Deferred to Phase 4. |
| `F-11` | Audit Events (`audit_events`) for Auth, Roles & Job Lifecycle | Phase 1 | `Yes` | `Yes` | `Yes (SQLite/TestClient)` | `No` | `No` | Verified in `test_auth_rbac.py` and `test_jobs_versioning.py`. |
| `F-12` | Fairness, Paraphrase Stability & Adversarial Injection Suite | Phase 5 | `Yes` | `No` | `No` | `No` | `No` | Deferred to Phase 5. |
