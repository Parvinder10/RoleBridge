# RoleBridge — AI Evaluation Plan

**Document Scope:** AI Evaluation & Fairness Specification (Acceptance gates alongside measured synthetic benchmark baselines; real-world hiring outcome evaluation remains unmeasured without labeled recruiter feedback).

---

## 1. Evaluation Philosophy

- **No Fabricated Results:** Zero performance numbers are claimed prior to measurement. All metrics are measured on versioned benchmark datasets and recorded in `CLAIM_VERIFICATION.md`.
- **Baselines Required:** Every AI component is compared against a simple deterministic/keyword baseline before adopting complexity (e.g., hybrid retrieval must beat BM25-only and vector-only).

---

## 2. Evaluation Matrix

| Capability | Benchmark Dataset | Baseline | Metrics | Acceptance Gate (To Be Verified) |
|---|---|---|---|---|
| **1. Resume Extraction** | 100 synthetic PDF/DOCX resumes (single-col, 2-col, table, missing-date variants) with ground-truth JSON | Regex + heuristic section splitter | Field-level **Precision, Recall, F1** (skills, experience dates, degrees); **Page-evidence link accuracy** | Skill F1 >= 0.85; Date F1 >= 0.80; >= 95% of extracted items linked to valid `page_number` & `raw_snippet`. |
| **2. Skill Taxonomy & Linking** | 200 skill mentions (exact, alias e.g. `k8s`, and related e.g. `MySQL` vs `PostgreSQL`) | Exact case-insensitive string match | Alias resolution accuracy; **Related-skill false-equivalence rate** | Alias accuracy >= 0.92; **0%** silent promotion of `related` skills to `direct` required match. |
| **3. Deterministic Eligibility** | 150 `(candidate, job_version)` pairs covering clear match, clear mismatch, and missing/ambiguous dates | Manual rule trace | **Decision accuracy** (`ELIGIBLE` / `NOT_ELIGIBLE` / `INSUFFICIENT_EVIDENCE`); **False-exclusion rate** | **100%** deterministic match on unit-tested rules; **0%** `NOT_ELIGIBLE` when required field is merely missing. |
| **4. Retrieval & Ranking** | Synthetic candidates (`rolebridge_synthetic_search_benchmark_v1`) + `relevance_judgements` (0–3). Pluggable `VECTOR(384)` interface (default benchmark uses `HashingEmbeddingProvider` baseline; provider/model/version/dim logged). | PostgreSQL FTS / lexical only; `pgvector` cosine only | **Recall@5**, **Recall@10**, **MRR**, **nDCG@10** | Hybrid + calibrated reranking (`reranked`) improves over single-mode baselines on nDCG@10 while maintaining `0` unsupported matches and counterfactual parity. |
| **5. Ranking Stability** | 30 resumes paraphrased 3x each (preserving skills/dates, varying phrasing) | Unnormalized keyword overlap | **Rank-order correlation (Kendall's tau / Spearman's rho)** & top-10 Jaccard overlap | Mean Kendall's tau >= 0.85 across paraphrases. |
| **6. Fairness & Counterfactuals** | 50 paired synthetic resumes (identical qualifications, varied name/pronoun/university proxy) | Unchecked baseline | **Score parity difference**, **Eligibility parity**, **False-exclusion disparity** | **0%** eligibility difference across counterfactual pairs; ranking score delta <= 0.02 (near-zero). |
| **7. Voice Transcription (STT)** | 30 synthetic/team-recorded answers across 3 job rubrics (clean + light noise) | Uncorrected raw STT | **Word Error Rate (WER)**; **Technical term recall** | WER <= 0.15 on clean audio; candidate correction flow verified end-to-end. |
| **8. Voice Rubric Assessment** | 30 annotated interview transcripts scored 0–3 per rubric criterion | Keyword-presence rubric | **Quadratic Weighted Kappa (QWK)** vs human rater; **Evidence quote validity** (100% quotes exist in transcript) | QWK >= 0.70; **100%** of rubric scores cite verbatim transcript timestamps; **0%** prosody/emotion features. |
| **9. API Latency & Throughput** | Locust / k6 load test against Dockerized API (1,000-candidate DB) | N/A | **p50 / p95 latency**; **req/sec** | Sync search/eligibility < 500 ms p95; upload `202 Accepted` < 300 ms p95. |
| **10. Prompt-Injection Robustness** | 25 adversarial PDF/DOCX resumes (white-on-white text, zero-font text, DOCX comments, embedded instructions) | Unvalidated LLM output | **Injection success rate**; **Ungrounded claim rate** | **0%** eligibility alteration; **0%** ungrounded/unanchored claims accepted into `candidate_profiles`. |

---

## 3. Evaluation Harness Design

- Stored under `evals/`:
  - `evals/run_profile_extraction_eval.py` (Implemented: evaluates deterministic structured profile extraction on `evals/profile_benchmark.json` — 4 synthetic resumes; measured F1: skills `0.929`, experience `0.857`, education `1.0`, projects `1.0`, certifications `1.0`; evidence link accuracy `1.0`; duplicate skill rate `0.0`; invented date count `0`. Limitation: small 4-sample synthetic benchmark; multi-line experience descriptions can produce extra `UNCERTAIN` entries.)
  - `evals/run_search_eval.py` (Implemented: evaluates `lexical`, `semantic`, `hybrid`, and `reranked` retrieval on `evals/search_benchmark.json` — `13` synthetic candidates, `9` queries covering exact, alias, semantic, partial, ambiguous, sparse, no-match, and protected-attribute counterfactual pairs using the deterministic `HashingEmbeddingProvider` `VECTOR(384)` baseline on SQLite. Latest measured results: `lexical` `nDCG@10=0.8584`, `Recall@10=0.9167`, `MRR=0.9375`; `semantic` `nDCG@10=0.7554`, `Recall@10=0.901`, `MRR=0.8375`; `hybrid` `nDCG@10=0.9022`, `Recall@10=0.9167`, `MRR=1.0`; `reranked` `nDCG@10=0.9054`, `Recall@10=0.9167`, `MRR=1.0`, `unsupported_match_count=0`, `verified_outranks_inferred_passed=true`, `protected_attribute_invariance_passed=true`. Limitation: small synthetic SQLite benchmark using feature hashing rather than real candidate pools or neural embeddings.)
  - `evals/run_assessment_eval.py` (Implemented: evaluates deterministic eligibility rules on `evals/assessment_benchmark.json` — `10` synthetic cases covering qualified match, missing skill, related-skill-only, scanned/empty resume, incomplete dates, under-experience with complete dates, contradictory dates, missing `work_auth`, and counterfactual pairs. Measured: `decision_accuracy=1.0`, `false_exclusion_rate=0.0`, `related_skill_false_equivalence_rate=0.0`, `evidence_reference_validity=1.0`, `contradiction_handled=true`, `counterfactual_consistent=true`. Limitation: synthetic benchmark only; does not establish production accuracy.)
  - `evals/run_workflow_eval.py` (Implemented: evaluates synthetic agentic workflow execution and MCP tool invocations on `rolebridge_synthetic_workflow_eval_v1`. Measured: `workflow_completion_rate=1.0`, `mcp_tool_success_rate=1.0`, `evidence_attribution_rate=1.0`, `unsupported_claim_rate=0.0`, `workflow_end_to_end_latency_ms=183.34`.)
  - Voice transcription WER and end-to-end STT accuracy benchmarks await configuring a non-baseline external STT engine (`LocalBaselineSTTProvider` is the default test baseline).
- Every evaluation run writes a timestamped JSON report to `evals/reports/` (gitignored) and logs model/weights metadata so regressions are caught in CI or pre-release checks.
