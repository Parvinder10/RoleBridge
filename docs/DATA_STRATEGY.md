# RoleBridge — Data Strategy

**Document Scope:** Data Provenance & Synthetic Benchmark Strategy

---

## 1. Data Sources & Licensing

| Dataset | Purpose | Provenance & Licensing | Attribution & Storage |
|---|---|---|---|
| **O\*NET Database (Pinned: v29.0)** | Seed `skill_taxonomy` (canonical skills, technology skills, knowledge/abilities, occupation mappings). | **Provenance:** U.S. Department of Labor / Employment and Training Administration (O\*NET Resource Center, `onetcenter.org`). **Licence:** **Creative Commons Attribution 4.0 International (CC BY 4.0)**. | Store required CC BY 4.0 attribution in `NOTICE.md`, `skill_taxonomy.source_dataset = 'onet'`, and `skill_taxonomy.source_version = '29.0'`. Include licence link and modification notice if aliases are added. |
| **Public Job Announcements** | Realistic `jobs` and `job_requirements` test fixtures (e.g., USAJOBS API or open public-sector job postings). | Official public APIs / open data portals; adhere to API rate limits and terms of use. | Store source URL and retrieval timestamp in job metadata; exclude any recruiter PII. |
| **Synthetic Candidate Profiles & Resumes** | Resume parsing, eligibility testing, retrieval benchmarking, and fairness counterfactual testing. | Generated programmatically via controlled templates + open-weight LLM variations (PDF & DOCX). | **Mandatory:** `candidates.is_synthetic = true`; watermarked in metadata (`"synthetic_dataset_v1"`). Never represented as real applicants. |
| **Synthetic Interview Audio & Transcripts** | STT and rubric assessment testing without collecting real biometric voice data during development. | Generated via open TTS (e.g., Piper / Coqui) or consented team-member recordings. | Stored with `is_synthetic = true` and deleted on test teardown or retention expiry. |

---

## 2. Strict Prohibitions

1. **No Scraping of Private Candidate Data:** Do not scrape LinkedIn, GitHub user profiles, Indeed resumes, or any non-public personal data.
2. **No Synthetic-as-Real Misrepresentation:** Every synthetic record must carry `is_synthetic = true` in the database and benchmark manifests.
3. **No Protected Attributes in Training/Ranking Features:** Synthetic fairness test fixtures include controlled demographic proxies (e.g., name sets, university names, career-gap patterns) *solely* in `protected_attributes_isolated` for counterfactual evaluation—never in `candidate_profiles.search_tsv` or `profile_embedding`.

---

## 3. Data Provenance, Reproducibility & Limitations

- **Reproducibility:** All seed scripts (`scripts/seed_onet.py`, `scripts/generate_synthetic_pool.py`) use fixed random seeds (`seed=42`), pinned O\*NET release versions, and versioned prompt templates committed to Git.
- **Data Limitations:**
  - O\*NET technology skills lag behind brand-new frameworks (e.g., recent AI/JS libraries); mitigated by allowing admin-curated `skill_taxonomy` additions with `source_dataset = 'custom'`.
  - Synthetic resumes may under-represent messy real-world PDF layouts (multi-column tables, scanned images, headers/footers); mitigated by including adversarial layout templates (2-column, tables, missing dates, non-standard section headers) in the synthetic generator.
  - TTS-generated audio lacks natural disfluencies ("um", background noise); mitigated by adding controlled noise/disfluency augmentation in STT evaluation sets.
