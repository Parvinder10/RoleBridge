# RoleBridge — Feature Truth Ledger

**Status Categories:** `Implemented` | `Partially implemented` | `Planned` | `Not implemented`  
**Lifecycle Stages Tracked:** `Designed` | `Implemented` | `Tested` | `Measured` | `Production deployed`  
**Rule:** A stage may be marked `Yes` only when verifiable code, test logs, evaluation reports, or deployment records exist in this repository.

| Feature ID | Feature Name | Status | Designed | Implemented | Tested | Measured | Production deployed | Verification Notes |
|---|---|---|---|---|---|---|---|---|
| `F-01` | Auth & Simple Initial RBAC (`ADMIN`, `RECRUITER`, `REVIEWER`, `CANDIDATE`; `users` separate from `candidates`; Argon2id + HTTP-only cookies + CSRF) | `Implemented` | `Yes` | `Yes` | `Yes (CI + PG16 + E2E)` | `No` | `No` | Verified in `tests/test_auth_rbac.py` (7 passed) and Playwright E2E (`e2e.spec.ts`) in [CI Run 50529754237](https://github.com/Parvinder10/RoleBridge/actions/runs/50529754237). |
| `F-02` | Job Creation, Draft Editing, Publishing & Immutable `job_versions` | `Implemented` | `Yes` | `Yes` | `Yes (CI + PG16 + E2E)` | `No` | `No` | Verified in `tests/test_jobs_versioning.py`, PostgreSQL 16 triggers (`test_migrations_pg.py`), and Playwright E2E in [CI Run 50529754237](https://github.com/Parvinder10/RoleBridge/actions/runs/50529754237). |
| `F-03` | O\*NET v29.0 Skill Taxonomy Import & CC BY 4.0 Attribution | `Implemented` | `Yes` | `Yes` | `Yes (CI + PG16)` | `No` | `No` | Verified against PostgreSQL 16 in `ci.yml` (`inserted=0, skipped_existing=18` on repeat) and `tests/test_onet_import.py` in [CI Run 50529754237](https://github.com/Parvinder10/RoleBridge/actions/runs/50529754237). |
| `F-04` | PostgreSQL Job Queue (leases, crash recovery, idempotency, backoff, DLQ) | `Planned` | `Yes` | `No` | `No` | `No` | `No` | Designed in architecture; not yet implemented. |
| `F-05` | Secure Resume Upload, Validation, Private Storage & Lifecycle (PDF/DOCX) | `Implemented` | `Yes` | `Yes` | `Yes (CI + PG16 + E2E)` | `No` | `No` | Verified in `tests/test_resumes.py` (4 suites), PostgreSQL 16 `0002_phase2_1_resumes` migration, and Playwright E2E (`e2e.spec.ts`) in [CI Run 50529754237](https://github.com/Parvinder10/RoleBridge/actions/runs/50529754237). |
| `F-06` | Deterministic PDF/DOCX Text Extraction, Evidence Preservation & Structured Candidate Profiles | `Implemented` | `Yes` | `Yes` | `Yes (SQLite/TestClient)` | `Yes (4-sample synthetic)` | `No` | Implemented (`pypdf`, `python-docx`, deterministic profile extractor + `profile_field_corrections`). Verified in `test_extraction.py` and `test_profiles.py`; synthetic eval in `evals/run_profile_extraction_eval.py`. CI PG16 + E2E pending push. |
| `F-07` | Deterministic Eligibility (`ELIGIBLE` / `NOT_ELIGIBLE` / `INSUFFICIENT_EVIDENCE`) | `Planned` | `Yes` | `No` | `No` | `No` | `No` | Planned capability; not yet implemented. |
| `F-08` | Hybrid Retrieval & Replaceable 384-dim Embeddings | `Planned` | `Yes` | `No` | `No` | `No` | `No` | Planned capability; not yet implemented. |
| `F-09` | Consent-Gated Voice Assessment (content-only rubric, transcript correction, human review) | `Planned` | `Yes` | `No` | `No` | `No` | `No` | Planned capability; not yet implemented. |
| `F-10` | Private Audio Storage, Access Auditing & Retention Deletion | `Planned` | `Yes` | `No` | `No` | `No` | `No` | Planned capability; not yet implemented. |
| `F-11` | Audit Events (`audit_events`) for Auth, Roles, Jobs & Resumes | `Implemented` | `Yes` | `Yes` | `Yes (CI + PG16)` | `No` | `No` | Verified in `test_auth_rbac.py`, `test_jobs_versioning.py`, and `test_resumes.py` in [CI Run 50529754237](https://github.com/Parvinder10/RoleBridge/actions/runs/50529754237). |
| `F-12` | Fairness, Paraphrase Stability & Adversarial Injection Suite | `Planned` | `Yes` | `No` | `No` | `No` | `No` | Planned capability; not yet implemented. |
