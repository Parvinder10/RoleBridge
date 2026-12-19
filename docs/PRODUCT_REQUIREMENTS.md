# RoleBridge — Product Requirements Document (PRD)

**Status:** Phase 0 Blueprint (Design Only — Not Implemented)  
**Target Team:** Small student engineering team (3–5 engineers)  
**Product Stance:** Decision-support & evidence-linking platform. **Not** an autonomous hiring, auto-rejection, or black-box scoring system.

---

## 1. Product Objective & Core Philosophy

RoleBridge helps recruiters and hiring managers process large applicant pools without:
1. **Treating missing resume information as proof of ineligibility** (e.g., an unstated graduation year or omitted tool version triggers `INSUFFICIENT_EVIDENCE`, not `NOT_ELIGIBLE`).
2. **Allowing opaque AI scores to make hiring decisions** (every rank, eligibility outcome, skill match, and voice rubric evaluation links back to exact source evidence and requires human review for final decisions).

### Key Principles
- **Separation of Concerns:** Deterministic eligibility checks (`ELIGIBLE` / `NOT_ELIGIBLE` / `INSUFFICIENT_EVIDENCE`) are strictly separated from relevance retrieval and ranking.
- **Evidence First:** Every extracted field, skill, eligibility outcome, ranking explanation, and voice assessment criterion must cite a specific document, page number, character/section span, or transcript timestamp.
- **Human-in-the-Loop:** Candidates can review and correct extracted profile fields and voice transcripts; recruiters can override eligibility or ranking outcomes with mandatory reason capture and full audit trails.
- **Zero Paid API Lock-in:** All AI capabilities (embeddings, LLM extraction/explanation, STT) must work with local/open-weights models or swappable provider interfaces.

---

## 2. User Personas & Roles

| Role | Primary Responsibilities | Data Access Boundary |
|---|---|---|
| `candidate` | Upload resumes, review/correct extracted profile & skills, grant/revoke voice consent, complete structured voice assessment, review/correct transcripts. | Own profile, own resumes, own consent records, own interview sessions/transcripts, own application status. Cannot view internal recruiter notes, ranking scores, or other candidates. |
| `recruiter` | Create/version jobs & eligibility rules, trigger candidate retrieval/ranking, review evidence, record overrides/decisions, view fairness/evaluation dashboards (aggregated). | Assigned/org jobs, applicants to those jobs, extracted profiles, evidence, eligibility & ranking explanations, voice rubric assessments. Cannot alter system-wide audit logs. |
| `hiring_manager` | Review shortlisted candidates, inspect evidence and voice assessments, submit structured feedback/decisions. | Assigned jobs and shortlisted/submitted candidates for those jobs. |
| `admin` | Manage users/roles, configure skill taxonomy, inspect audit logs, run evaluation suites, manage retention/deletion jobs. | System configuration, audit logs, anonymized evaluation datasets. |

---

## 3. Functional Requirements

### FR-1: Job Requirement Creation & Versioning
- **FR-1.1:** Recruiters create jobs with title, description, location/work-mode, and structured requirements (`required` vs. `preferred`, experience years, education/certifications, canonical skills).
- **FR-1.2:** Every substantive edit to requirements or eligibility rules creates an immutable `job_version` (e.g., `v1`, `v2`).
- **FR-1.3:** Historical eligibility evaluations, retrieval runs, and interviews remain pinned to the exact `job_version_id` under which they were executed.
- **Acceptance Criterion:** Editing a job's required skill from Python to Go creates `v2` without mutating or invalidating `v1` eligibility results.

### FR-2: Resume Ingestion & Structured Extraction
- **FR-2.1:** Accept PDF and DOCX resumes up to a configurable size limit (default 10 MB).
- **FR-2.2:** Validate file magic bytes, MIME type, size, and structural integrity before storage; reject malformed, encrypted/password-locked, or unsafe uploads (e.g., macro-enabled `.docm`, embedded scripts).
- **FR-2.3:** Extract raw text preserving **page-level** and **block/line** locations (`page_number`, `char_start`, `char_end`, `raw_snippet`).
- **FR-2.4:** Extract structured fields: contact info (isolated from ranking), work experience (title, company, start/end dates), education (degree, institution, dates), certifications, and skills.
- **FR-2.5:** Store per-field `extraction_confidence` (0.0–1.0) and link each field to a `candidate_evidence` record.
- **FR-2.6:** Candidates and recruiters can submit corrections to extracted fields; original extracted values are preserved in history/audit logs while the active profile reflects the verified value (`source = 'human_corrected'`).
- **Acceptance Criterion:** A 3-page PDF resume produces page-indexed evidence records for >=95% of extracted skills/experiences, and a candidate correction updates the active profile while logging the prior value.

### FR-3: Skill Intelligence & Taxonomy
- **FR-3.1:** Maintain a curated `skill_taxonomy` with `canonical_name`, `aliases`/`synonyms` (e.g., `k8s` -> `Kubernetes`), `category`, and explicit `related_skills` edges (e.g., `PostgreSQL` related_to `MySQL`).
- **FR-3.2:** Classify every `candidate_skill` as `direct` (explicitly evidenced in resume/transcript) or `inferred` (derived via taxonomy or context, with lower weight and explicit label).
- **FR-3.3:** Never silently treat a related skill as equivalent to a required skill (e.g., `MySQL` cannot silently satisfy a strict `PostgreSQL` requirement without explicit rule configuration).
- **Acceptance Criterion:** Searching or checking eligibility for `Kubernetes` matches a resume stating `k8s` as an alias (`direct`), whereas `Docker` is surfaced only as `related` and never silently satisfies a strict `Kubernetes` rule.

### FR-4: Deterministic Eligibility Engine
- **FR-4.1:** Evaluate candidates against configurable deterministic rules (e.g., minimum years of experience, required degree/certification, required canonical skills, work authorization).
- **FR-4.2:** Return **exactly one** status per evaluation: `ELIGIBLE`, `NOT_ELIGIBLE`, or `INSUFFICIENT_EVIDENCE`.
- **FR-4.3:** Missing or ambiguous information (e.g., missing end dates, unstated degree) **must** yield `INSUFFICIENT_EVIDENCE` rather than `NOT_ELIGIBLE`, unless an explicit negative constraint is contradicted by evidence (e.g., candidate explicitly states "No work authorization" when required).
- **FR-4.4:** Every `eligibility_result` must persist: `rule_id`, `rule_version`, `job_version_id`, `evidence_ids_used`, `missing_information` (structured list), and human-readable `explanation`.
- **FR-4.5:** Eligibility is computed independently of retrieval/ranking scores.
- **Acceptance Criterion:** Given a job requiring 3+ years of Python and a resume listing Python without dates, the engine deterministically returns `INSUFFICIENT_EVIDENCE` with `missing_information: ["experience_duration_for_python"]`.

### FR-5: Hybrid Candidate Retrieval & Explainable Ranking
- **FR-5.1:** Support PostgreSQL full-text search (tsvector/BM25-style ranking), `pgvector` dense semantic search, hybrid fusion (Reciprocal Rank Fusion or configurable weighted combination), and optional cross-encoder reranking.
- **FR-5.2:** Support metadata pre-filtering (e.g., `eligibility_status = 'ELIGIBLE'`, location, job_version).
- **FR-5.3:** Ranking weights (`w_bm25`, `w_vector`, `w_rerank`, `w_skill_match`) must be explicitly stored per `retrieval_run`—no arbitrary opaque percentages.
- **FR-5.4:** Every ranked result must include an evidence-linked explanation showing matched keywords, semantic/skill matches, and direct `candidate_evidence` references.
- **Acceptance Criterion:** Every `ranking_result` row references a `retrieval_run_id` with explicit weights and returns >=1 verifiable `evidence_id` explaining the match.

### FR-6: Consent-Based Structured Voice Assessment
- **FR-6.1:** Candidates must record explicit, timestamped `consent_record` (`granted = true`) before any audio recording or upload begins. Candidates may decline without automatic rejection (routed to alternative/text or human review).
- **FR-6.2:** Present standardized, job-version-specific questions (`interview_questions`) with defined scoring rubrics.
- **FR-6.3:** Transcribe audio via replaceable Speech-to-Text (STT) provider; store word/segment timestamps.
- **FR-6.4:** Allow candidates to review and submit corrections to the transcript before or alongside rubric evaluation.
- **FR-6.5:** Assess **only job-related answer content** strictly against transparent, job-specific rubrics (`assessment_results`), linking each rubric score to verbatim transcript quotes/timestamps.
- **FR-6.6:** **Prohibited:** Do not score, extract, or infer personality, emotion, confidence, honesty, accent, speaking style, appearance, or voice-based suitability. Do not automatically reject applicants based on voice results.
- **FR-6.7:** **Mandatory Human Review:** Voice rubric assessments are advisory only and require explicit human review (`recruiter_reviews`) before any downstream shortlisting or hiring action.
- **FR-6.8:** Store audio in private storage with access auditing (`audit_events` on read/stream/delete) and enforce configurable retention/deletion rules (`retention_until`, hard-delete on withdrawal/expiry).
- **Acceptance Criterion:** Attempting to upload audio without an active `consent_record` returns `403 Forbidden`; rubric outputs contain zero prosody/emotion fields and cite transcript spans.

### FR-7: Human Review, Overrides & Auditability
- **FR-7.1:** Recruiters can override `eligibility_results` or flag/adjust candidate shortlist status via `recruiter_reviews`, requiring a non-empty `reason_code` and `rationale`.
- **FR-7.2:** All sensitive actions (uploads, extractions, corrections, eligibility runs, ranking runs, consent changes, reviews, deletions) emit immutable `audit_events`.
- **Acceptance Criterion:** Every recruiter override creates both a `recruiter_reviews` row and an `audit_events` row with actor, timestamp, before/after state, and rationale.

---

## 4. Non-Functional Requirements

- **NFR-1 (Cost & Deployability):** Deployable on a single VM or PaaS via Docker Compose (`frontend`, `api`, `worker`, `postgres` with `pgvector`). No mandatory paid external APIs.
- **NFR-2 (Latency):** Synchronous API endpoints (auth, profile read, eligibility check, search/retrieval up to 1,000 candidates) < 500 ms p95 (excluding optional heavy cross-encoder reranking). Async tasks (PDF parsing, embedding, STT) return `202 Accepted` with job status polling.
- **NFR-3 (Security & Privacy):** Simple initial RBAC enforced at API & DB query level; authentication identities (`users`) kept strictly separate from `candidates`/`candidate_profiles`; protected attributes excluded from ranking features; resume text treated as untrusted data with schema + evidence validation (not relying on prompt delimiters alone).
- **NFR-4 (Reproducibility):** Every AI/retrieval run logs model name, version, prompt template version, and weights.

---

## 5. Explicit Non-Goals

- Autonomous hiring, auto-rejection, or automated offer generation.
- Psychometric, personality, emotion, facial, or accent analysis.
- Scraping private LinkedIn/social profiles or real-person PII without consent.
- Multi-region active-active microservices or Kubernetes orchestration in Phase 1.
