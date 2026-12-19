# RoleBridge — Engineering Milestones

**Document Scope:** Internal engineering milestones and dependency plan. See [Feature Truth Ledger](../FEATURE_TRUTH_LEDGER.md) for current implementation and verification status.

---

## Phase Overview & Dependencies

```mermaid
flowchart LR
    P0["Phase 0: Architecture & Blueprint"] --> P1["Phase 1: Core Platform, DB, Auth & Jobs"]
    P1 --> P2["Phase 2: Ingestion, Taxonomy & Eligibility"]
    P2 --> P3["Phase 3: Hybrid Retrieval, Ranking & Evals"]
    P2 --> P4["Phase 4: Consent Voice Assessment & UI"]
    P3 & P4 --> P5["Phase 5: Fairness, Security Hardening & E2E"]
```

---

## Phase 1: Foundation, Auth, DB & Job Versioning
- **Dependencies:** Phase 0 approval.
- **Work:**
  - Docker Compose (`frontend`, `api`, `worker`, `postgres:pg16+pgvector`).
  - Alembic migrations for core schema (`users`, `jobs`, `job_versions`, `job_requirements`, `skill_taxonomy`, `audit_events`, `background_jobs`).
  - Auth/RBAC middleware (separating `users` from `candidates`) + O\*NET v29.0 `skill_taxonomy` seed script + `NOTICE.md` CC BY 4.0 attribution.
  - PostgreSQL `background_jobs` worker with leases, crash recovery, retry backoff, and dead-letter handling.
  - Next.js shell + Recruiter Job Creation/Versioning UI.
- **Phase Gate 1:** `pytest` integration tests pass for auth, RBAC boundaries, and immutable `job_versions`; CI pipeline green.

## Phase 2: Resume Ingestion, Evidence Linking & Deterministic Eligibility
- **Dependencies:** Phase 1.
- **Work:**
  - File validation (magic bytes, size, zip-bomb checks) + replaceable `StorageBackend` (private Docker volume in dev).
  - Async worker with PyMuPDF & `python-docx` page-level extraction.
  - Replaceable `LLMProvider` structured extraction + strict Pydantic schema & evidence-anchoring validation (not relying on delimiters alone) + candidate field correction API/UI.
  - Deterministic Eligibility Engine (`ELIGIBLE` / `NOT_ELIGIBLE` / `INSUFFICIENT_EVIDENCE`) + `recruiter_reviews` override & audit trail.
- **Phase Gate 2:** Extraction F1 >= 0.85 on synthetic benchmark; 100% unit test pass on deterministic eligibility (0% false exclusion on missing dates).

## Phase 3: Hybrid Retrieval, Explainable Ranking & Benchmarks
- **Dependencies:** Phase 2.
- **Work:**
  - `EmbeddingProvider` (384-dim `all-MiniLM-L6-v2` initial benchmark, provider/model/version/dim recorded) + `pgvector` HNSW index + re-embedding migration script + PostgreSQL FTS `tsvector`.
  - Hybrid fusion (`bm25 + vector + skill_match`) + optional cross-encoder reranker.
  - Evidence-linked ranking explanations UI.
  - Retrieval evaluation harness (`Recall@5`, `Recall@10`, `MRR`, `nDCG@10`) comparing `bm25` vs `vector` vs `hybrid` vs `hybrid_rerank`.
- **Phase Gate 3:** Hybrid retrieval outperforms single-mode baselines on synthetic `relevance_judgements` benchmark; sync search < 500 ms p95.

## Phase 4: Consent-Based Voice Assessment
- **Dependencies:** Phase 2 (can run in parallel with Phase 3).
- **Work:**
  - `consent_records` API/UI gate (`403` without consent).
  - Standardized `interview_questions` + browser audio recording/upload.
  - `STTProvider` (`faster-whisper` local default) + candidate transcript correction UI + private audio access auditing.
  - Content-only rubric `assessment_results` citing verbatim transcript timestamps + mandatory human review gate + retention/deletion sweeper.
- **Phase Gate 4:** STT WER <= 0.15 on clean test audio; 100% of rubric scores cite transcript quotes; deletion removes audio & logs `audit_events`.

## Phase 5: Fairness, Security Hardening & Full E2E Verification
- **Dependencies:** Phases 3 & 4.
- **Work:**
  - Counterfactual fairness & paraphrase stability evaluation suite + adversarial prompt-injection tests (hidden text, embedded instructions).
  - Rate limiting, backup/restore drill, prompt-injection adversarial tests.
  - Full Playwright E2E suite covering all 4 critical journeys.
  - Populate `CLAIM_VERIFICATION.md` and `FEATURE_TRUTH_LEDGER.md` with measured evidence.
- **Phase Gate 5:** All CI, E2E, security, and fairness gates pass with recorded evidence.
