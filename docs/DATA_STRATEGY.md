# RoleBridge — Data Strategy

**Document Scope:** Data Provenance & Synthetic Benchmark Strategy

---

## 1. Data Sources & Licensing

| Dataset | Purpose | Provenance & Licensing | Attribution & Storage |
|---|---|---|---|
| **O\*NET Database (Pinned: v29.0)** | Seed `skill_taxonomy` (canonical skills, technology skills, knowledge/abilities, occupation mappings). | **Provenance:** U.S. Department of Labor / Employment and Training Administration (O\*NET Resource Center, `onetcenter.org`). **Licence:** **Creative Commons Attribution 4.0 International (CC BY 4.0)**. | Store required CC BY 4.0 attribution in `NOTICE.md`, `skill_taxonomy.source_dataset = 'onet'`, and `skill_taxonomy.source_version = '29.0'`. Include licence link and modification notice if aliases are added. |
| **ESCO v1.2 Classification** | Supplement `skill_taxonomy` aliases (e.g., `Py3K -> Python`) and broader skill links. | **Provenance:** European Commission ESCO API (`https://ec.europa.eu/esco/api`, v1.2). **Licence:** **CC BY 4.0 / EU Open Data**. | Store attribution in `NOTICE.md`; merge aliases safely into existing O\*NET rows without duplication (`scripts/import_esco.py`). |
| **Public Job Announcements** | Realistic `jobs` and `job_requirements` test fixtures using authorized public municipal data (`NYC Open Data kpav-sd4t`). | Official NYC Open Data Socrata portal (`Public Domain`); boards restricting third-party listing (e.g., Remotive) excluded. | Import via `scripts/import_public_jobs.py` with `[NYC Job ID: ...]` idempotency markers and zero candidate PII. |
| **Synthetic Candidate Profiles & Resumes** | Resume parsing, eligibility testing, retrieval benchmarking, and fairness counterfactual testing. | Generated programmatically via controlled templates + open-weight LLM variations (PDF & DOCX). | **Mandatory:** `candidates.is_synthetic = true`; watermarked in metadata (`"synthetic_dataset_v1"`). Never represented as real applicants. |
| **Synthetic Interview Audio & Transcripts** | STT and rubric assessment testing without collecting real biometric voice data during development. | Generated via open TTS (e.g., Piper / Coqui) or consented team-member recordings. | Stored with `is_synthetic = true` and deleted on test teardown or retention expiry. |

---

## 2. Strict Prohibitions

1. **No Scraping of Private Candidate Data:** Do not scrape LinkedIn, GitHub user profiles, Indeed resumes, or any non-public personal data.
2. **No Synthetic-as-Real Misrepresentation:** Every synthetic record must carry `is_synthetic = true` in the database and benchmark manifests.
3. **No Protected Attributes in Training/Ranking Features:** Synthetic fairness test fixtures include controlled demographic proxies (e.g., name sets, university names, career-gap patterns) *solely* in `protected_attributes_isolated` for counterfactual evaluation—never in `candidate_profiles.search_tsv` or `profile_embedding`.

---

## 3. Data Provenance, Reproducibility & Limitations

- **Reproducibility:** Importers (`scripts/import_onet.py`, `scripts/import_esco.py`, `scripts/import_public_jobs.py`), real-data probes (`scripts/run_real_data_experiments.py`), and synthetic evaluation benchmarks (`evals/*.py`, fixed datasets/seeds) are idempotent and versioned in Git. Large upstream O\*NET archives remain external (`docs/REAL_DATA_EXPERIMENTS.md`); only small excerpts (`backend/data/experiments/`) live in the repository.
- **Data Limitations:**
  - O\*NET technology skills lag behind brand-new frameworks (e.g., recent AI/JS libraries); mitigated by allowing admin-curated `skill_taxonomy` additions with `source_dataset = 'custom'`.
  - Synthetic resumes may under-represent messy real-world PDF layouts (multi-column tables, scanned images, headers/footers); mitigated by including adversarial layout templates (2-column, tables, missing dates, non-standard section headers) in the synthetic generator.
  - TTS-generated audio lacks natural disfluencies ("um", background noise); mitigated by adding controlled noise/disfluency augmentation in STT evaluation sets.
