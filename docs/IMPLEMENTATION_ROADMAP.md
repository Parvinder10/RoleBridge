# RoleBridge — Architecture & Release Roadmap

**Document Scope:** Architectural dependencies and release track overview. See [Feature Truth Ledger](../FEATURE_TRUTH_LEDGER.md) for current implementation and CI verification status.

```mermaid
flowchart LR
    CORE["Core Platform, Auth, Jobs & Audit"] --> DOCS["Document Ingestion, Profiles & Eligibility"]
    DOCS --> SEARCH["Hybrid Search, Workflows & MCP"]
    DOCS --> VOICE["Consent Voice Assessment"]
    CORE --> WORKSPACE["Data Workspace, Talent Graph, Contracts & Webhooks"]
    SEARCH & VOICE & WORKSPACE --> HARDEN["MLOps Evaluation, Security Hardening & Deployment Readiness"]
```

## Platform Modules & Dependencies

1. **Foundation, Identity & Immutable Jobs**
   - Separate `users` authentication table from `candidates` profiles, Argon2id hashing, `HttpOnly` sessions, and CSRF validation.
   - Job creation, O\*NET v29.0 skill taxonomy import, and PostgreSQL immutability triggers (`trg_job_versions_immutable`, `trg_job_requirements_immutable`).
   - PostgreSQL `background_jobs` worker (`FOR UPDATE SKIP LOCKED`, leases, crash recovery, backoff, dead-letter queue).

2. **Resume Processing, Profiles & Deterministic Eligibility**
   - Streaming PDF/DOCX validation, opaque UUID storage (`StorageBackend`), block/page evidence preservation, and structured profile extraction.
   - Deterministic rule engine returning `ELIGIBLE`, `NOT_ELIGIBLE`, or `INSUFFICIENT_EVIDENCE` with snapshotted evidence and optimistic human review overrides.

3. **Hybrid Search, Workflows, Voice & Data Intelligence**
   - Weighted PostgreSQL FTS + `pgvector` HNSW cosine retrieval (`HashingEmbeddingProvider` baseline) with RRF fusion and evidence citations.
   - Consent-gated voice assessment with private audio auditing, transcript corrections, and rubric scoring.
   - Universal dataset ingestion (up to 100,000 rows), paginated spreadsheet editing workspace, Talent Graph matching, versioned data contracts, lineage events, and signed webhooks.
   - Resumable agentic workflows with human approvals, audited MCP tool execution, MLOps evaluation suites, provider fallback routing, and feedback curation.

4. **Deployed Topology & Optional Commercial Extensions**
   - Current sandbox deployment runs on Vercel (frontend), Render Free single-instance API (`rolebridge-api`), and Supabase Free PostgreSQL + `pgvector` + private storage ([Deployment Runbook](DEPLOYMENT_RUNBOOK.md)).
   - Optional upgrades for commercial multi-tenant production: dedicated `rolebridge-worker` service (Render Starter+), Supabase Pro automated daily backups/PITR, external GPU STT / OCR / ClamAV / LLM provider APIs, and reverse-proxy WAF rate limiting.
