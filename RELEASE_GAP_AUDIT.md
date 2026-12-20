# RoleBridge — Engineering & Release Readiness Ledger

This document records verified engineering controls alongside remaining external-environment dependencies before production cutover.

## Verification Summary

| Capability / Control | Status | Implementation & Verification Evidence | External Dependencies / Scope Boundaries |
|---|---|---|---|
| Auth, Sessions, CSRF & RBAC (`users` separate from `candidates`) | `VERIFIED (CI + PG16 + E2E)` | `app/modules/auth/`, `tests/test_auth_rbac.py`, [CI Run 50686642119](https://github.com/Parvinder10/RoleBridge/actions/runs/50686642119) | In-memory per-IP rate limiter (`SlidingWindowRateLimiter`); multi-replica hosting requires edge rate limits. |
| Job Publishing & Immutable `job_versions` (PG Triggers) | `VERIFIED (CI + PG16 + E2E)` | `app/modules/jobs/`, `tests/test_migrations_pg.py`, CI Run `50686642119` | Sample O\*NET v29.0 subset (`18` core skills) via `scripts/import_onet.py`. |
| Resume Upload, Extraction & Structured Profiles | `VERIFIED (CI + PG16 + E2E)` | `app/modules/resumes/`, `app/modules/extraction/`, `app/modules/profiles/` | Rule-based PDF/DOCX extraction; image-only PDFs return `NO_EXTRACTABLE_TEXT` (no bundled OCR). |
| Hybrid Candidate Search & Assessments | `VERIFIED (CI + PG16 + E2E)` | `app/modules/search/`, `app/modules/assessments/` | `HashingEmbeddingProvider` baseline; benchmarks use synthetic data. |
| Background Queue, Voice Consent & Data Privacy | `VERIFIED (CI + PG16)` | `app/modules/background_jobs/`, `app/modules/voice/`, `app/modules/privacy/` | Uses `LocalBaselineSTTProvider` baseline unless external STT service configured. |
| Universal Ingestion, 100k Workspace & Talent Graph | `VERIFIED (CI + PG16 + E2E)` | `app/modules/ingestion/`, `app/modules/workspace/`, `app/modules/talent_graph/` | Benchmarks reflect synthetic datasets up to 100,000 rows. |
| Credentials, Agentic Workflows, MCP, Data Contracts & Webhooks | `VERIFIED (CI + PG16 + E2E)` | `app/modules/credentials/`, `app/modules/workflows/`, `app/modules/mcp_server/`, `app/modules/integrations/` | External ATS endpoints operate only when customer credentials are supplied via environment variables. |
| AI Evaluation, Model Routing & MLOps Observability | `VERIFIED (CI + PG16 + E2E)` | `app/modules/mlops/`, `tests/test_ai_evaluation_mlops.py`, CI Run `50686642119` | Seeded datasets are synthetic; external `http_json_compat` LLM endpoint/pricing require runtime secrets. |
| Security Hardening, SSRF Guard, Supabase Storage & Ops Metrics | `VERIFIED (Local Test Suite)` | `app/core/network.py`, `app/core/storage.py`, `app/core/metrics.py`, `app/core/config.py`, `tests/test_platform_readiness.py` | Cloud object storage validated via `httpx.MockTransport`; live Supabase/Render/Vercel cutover awaits environment provisioning. |
