# RoleBridge — Real-World Public Dataset Experiments & Taxonomy Integration

This document records the datasets, licensing provenance, ingestion commands, empirical observations, module integration findings, and limitations from running RoleBridge against legitimate, publicly redistributable occupational and hiring datasets.

---

## 1. Authorized Public Datasets & Legal Provenance

Only open-licensed or public-domain datasets permitting derivative use and attribution without scraping, gating, or restrictive commercial-traffic clauses are included in RoleBridge experiments. Large vendor archives are never committed to Git; small representative excerpts (`<80 KB` total) live under [`backend/data/experiments/`](../backend/data/experiments/), with full license notices in [`NOTICE.md`](../NOTICE.md).

| Dataset | Publisher & Version | Source Endpoint / Archive | License & Redistribution Terms | Curated Repo Artifacts |
|---|---|---|---|---|
| **O\*NET 29.0 Database** | U.S. Department of Labor / ETA (`29.0`, Aug 2024 release; retrieved `2026-12-21`) | [`https://www.onetcenter.org/dl_files/database/db_29_0_text.zip`](https://www.onetcenter.org/dl_files/database/db_29_0_text.zip) (`13,157,837` bytes; `1,016` occupations, `32,470` technology rows, `61,530` core skill rows, `18,796` tasks, `36,209` education rows) | **Creative Commons Attribution 4.0 (CC BY 4.0)** | `onet_v29_occupations_excerpt.tsv` (8 SOC `15-*` occupations), `onet_v29_technology_skills_excerpt.tsv` (60 rows), `onet_v29_skills_excerpt.tsv` (60 rows), `onet_v29_tasks_excerpt.tsv` (40 rows), `onet_v29_education_excerpt.tsv` (50 rows) |
| **ESCO v1.2** | European Commission (`1.2`; retrieved `2026-12-21`) | [`https://ec.europa.eu/esco/api`](https://ec.europa.eu/esco/api) | **CC BY 4.0 / European Union Open Data** | `esco_v1_2_skills_sample.json` (16 real skills with `preferredLabel`, `altLabels`, and `broaderSkills` relations) |
| **Jobs NYC Postings** (`kpav-sd4t`) | City of New York — NYC Open Data (retrieved `2026-12-21`) | [`https://data.cityofnewyork.us/resource/kpav-sd4t.json`](https://data.cityofnewyork.us/resource/kpav-sd4t.json) | **NYC Open Data Public Domain** | `nyc_open_jobs_sample.json` (10 public technology job postings) |

> **Excluded Source:** Job boards requiring reciprocal outbound traffic/backlinks or prohibiting listing aggregation in their legal notice (for example, Remotive) were explicitly excluded.

---

## 2. Schemas & Idempotent Importers

Three idempotent importers seed and cross-link the PostgreSQL/SQLAlchemy schema (`skill_taxonomy`, `jobs`, `job_versions`, `job_requirements`) without rewriting existing canonical records or duplicating skills:

1. **O\*NET 29.0 Taxonomy & Occupations (`backend/scripts/import_onet.py`):**
   - Preserves backward compatibility with `--input data/onet_v29_sample.tsv` (`18` baseline skills).
   - Supports full official archive or extracted TSV directories (`--onet-zip` / `--onet-dir`), filtering optional SOC prefixes (`--soc-prefix 15-`) and Hot Technology flags (`Hot Technology == Y`).
   - Populates UNSPSC Commodity peer links into `SkillTaxonomy.related_skill_ids` (bounded to `5` peers per skill; re-runs enforce the cap before mutating).
   - Optionally converts O\*NET occupations (`Occupation Data.txt` + top 5 `Task Statements.txt` + up to 8 `Technology Skills.txt` + modal `Education, Training, and Experience.txt` `Scale ID == "RL"` category mapping `5=Associate's`, `6=Bachelor's`, `8=Master's`, `11=Doctoral`) into `Job` / `JobVersion` / `JobRequirement` records using `[O*NET SOC: ...]` idempotency markers.
2. **ESCO v1.2 Crosswalk & Aliases (`backend/scripts/import_esco.py`):**
   - Supports curated JSON/CSV files (`--input`) or live European Commission ESCO API queries (`--fetch-api`).
   - Matches parenthetical ESCO labels such as `"Python (computer programming)"` or `"Git (computer software)"` onto existing O\*NET rows (e.g. `Python`), merging ESCO `altLabels` (`"Py3K"`, `"Python programming"`, etc.) into `SkillTaxonomy.aliases` without creating duplicate canonical entries.
   - Maps `broaderSkills` relations into `SkillTaxonomy.related_skill_ids`.
3. **NYC Open Data Public Postings (`backend/scripts/import_public_jobs.py`):**
   - Parses official NYC postings (`job_id`, `business_title`, `agency`, `work_location`, `job_description`, `minimum_qual_requirements`, `preferred_skills`) via the shared `SkillTaxonomy` pattern builder (applying case-sensitive disambiguation on short symbols like `Go`, `C`, and `R`) and links matched skills plus extracted education requirements onto idempotent `[NYC Job ID: ...]` `JobVersion`s.
   - Also exports O\*NET occupation tables into canonical Data Workspace CSV format (`--export-workspace-csv`) for bulk ingestion/validation testing.

---

## 3. Reproducible CLI Commands

```bash
cd backend

# 1. Seed baseline 18-skill sample (optional) or full O*NET 29.0 SOC 15-* archive downloaded outside Git
python -m scripts.import_onet --input data/onet_v29_sample.tsv
python -m scripts.import_onet --onet-zip /path/to/db_29_0_text.zip --soc-prefix 15- --import-occupations --publish-jobs --occupation-limit 38
# Offline CI/dev excerpt equivalent:
python -m scripts.import_onet --onet-dir data/experiments --soc-prefix 15- --import-occupations --publish-jobs --occupation-limit 8

# 2. Import ESCO v1.2 skills (offline sample or live API)
python -m scripts.import_esco --input data/experiments/esco_v1_2_skills_sample.json

# 3. Import NYC Open Data public postings (offline sample or live Socrata API)
python -m scripts.import_public_jobs --input data/experiments/nyc_open_jobs_sample.json --publish

# 4. Run end-to-end experiment probe (isolated temporary SQLite DB; untouched live/local DBs)
python -m scripts.run_real_data_experiments
```

---

## 4. Empirical Results (Measured on Isolated Temporary Database)

Running `python -m scripts.run_real_data_experiments` compared identical extraction, ETL normalization, matching, and deterministic eligibility pipelines before and after loading the real datasets:

### A. Import & Repeat-Idempotency Metrics

| Run Mode | Dataset Scope | Processed | Inserted | Merged / Related Links | Repeat Run Side Effects |
|---|---|---|---|---|---|
| **Full O\*NET Archive** (`db_29_0_text.zip`, `--soc-prefix 15- --occupation-limit 38`) | Baseline 18 skills + Official O\*NET 29.0 (`15-*`) + ESCO 16 skills + NYC 10 postings | O\*NET: `4,577` tech/core skill rows (`4,381` duplicate skill occurrences skipped, `16` already in sample); ESCO: `16`; NYC: `10` | `180` O\*NET skills, `38` O\*NET occupations; `13` new ESCO skills; `10` NYC jobs (`42` requirements linked, `1` unmatched posting) | `2` ESCO alias sets merged onto existing O\*NET skills (`Py3K -> Python`); `600` O\*NET commodity links; `4` ESCO broader links | **0** new skills, **0** occupations, **0** alias merges, **0** new links, **0** NYC jobs inserted (`0` errors) |
| **Repo Excerpt Fallback** (`backend/data/experiments/`, `8` O\*NET `15-*` occupations) | Baseline 18 skills + O\*NET excerpt + ESCO 16 skills + NYC 10 postings | O\*NET: `120` rows (`25` in-file duplicates, `13` already in sample); ESCO: `16`; NYC: `10` | `82` O\*NET skills, `8` O\*NET occupations; `13` ESCO skills; `10` NYC jobs (`38` requirements linked, `1` unmatched posting) | `2` ESCO alias sets merged; `152` O\*NET commodity links; `4` ESCO broader links | **0** new skills, **0** occupations, **0** alias merges, **0** new links, **0** NYC jobs inserted (`0` errors) |

### B. Before vs. After Downstream Pipeline Behavior

Using identical synthetic input (`"Py3K, Postgres, TypeScript, Tableau, Splunk, Kubernetes, React.js, Apache Spark, Agile project management, data mining, MySQL"` for ETL normalization; synthetic PDF containing `"Skills: Py3K, Postgres, TypeScript, Tableau, Splunk, MySQL, React.js"` + experience dates for profile extraction):

| Metric | Baseline (`18` sample O\*NET skills) | After Committed Excerpts (`113` skills) | After Full O\*NET `15-*` + ESCO + NYC (`211` skills) |
|---|---|---|---|
| `skill_taxonomy` rows | `18` | `113` | `211` |
| ETL direct canonical/alias hits (out of `11` terms) | `4` (`7` unmapped) | `8` (`3` unmapped) | `10` (`1` unmapped: `"data mining"`) |
| Profile skills extracted from PDF | `4` (`PostgreSQL`, `TypeScript`, `JavaScript`, `React`) | `5` (added `Python` via `Py3K`) | `7` (added `Python`, `MySQL`, `Tableau`) |
| Profile skills taxonomy-linked (`skill_id` non-null) | `2` | `4` | `7` (`7/7`) |
| Talent Graph sync (`nodes` / `edges` / `jobs`) | — | `137` nodes / `215` edges / `18` jobs | `265` nodes / `971` edges / `48` jobs (`38` O\*NET + `10` NYC) |
| NYC postings matched via Talent Graph (`match_candidates_to_job_version`) | — | `4` jobs matched (`8` match rows) | `4` jobs matched (`8` match rows) |

- **No Silent Related-Skill Promotion Confirmed:** O\*NET Commodity grouping linked `PostgreSQL` to `["Transact-SQL", "Hibernate ORM", "database management systems"]` (`related_skill_ids`). Evaluating the extracted synthetic candidate against NYC `"Senior Software Developer"` yielded `INSUFFICIENT_EVIDENCE` (`required_met: 0`, `required_missing: 4`, `required_unmet: 0`, `preferred_met: 1`), confirming that missing requirements never convert to `NOT_ELIGIBLE` and related skills are never promoted to exact matches.
- **Data Workspace Integration Confirmed:** Exporting the 8 O\*NET occupations via `export_onet_occupations_workspace_csv` and executing `upload_and_preview_import` -> `validate_import_dataset` -> `execute_import_job` ingested `8/8` valid rows with `0` validation errors, while intentionally mis-mapping required columns cleanly transitioned imports to `FAILED`.

---

## 5. Architecture Consumption Audit & Identified Gaps

Inspection of the RoleBridge codebase confirmed which modules dynamically query `SkillTaxonomy` and job/profile data vs. those operating independently:

| Module / Service | Dynamic Real-Taxonomy Integration Status | Notes |
|---|---|---|
| **`jobs/`** (`service.py`, `router.py`) | **Integrated** | Maps `JobRequirement.skill_id` against `SkillTaxonomy` and exposes `/api/v1/skills`. |
| **`ingestion/`** (`etl.py`) | **Integrated** | Dynamically constructs `build_skill_alias_lookup(db)` from `SkillTaxonomy.canonical_name` and `aliases`. |
| **`profiles/`** (`service.py`, `extractor.py`) | **Integrated** | Passes live `SkillTaxonomy` names/aliases into deterministic PDF/DOCX extraction (`extract_structured_profile`). |
| **`search/`** (`service.py`, `query_parser.py`) | **Integrated** | Expands query skill detection, aliases, and `related_skill_ids` dynamically from `SkillTaxonomy`. |
| **`assessments/`** (`rule_engine.py`) | **Integrated** | Reads canonical names, aliases, and `related_skill_ids` while strictly refusing related-skill equivalence. |
| **`talent_graph/`** (`service.py`) | **Integrated** | Builds `skill`, `job`, `candidate`, and `talent_record` nodes and `REQUIRES` / `RELATED_SKILL` / `HAS_SKILL` edges directly from DB tables. |
| **`voice/`**, **`credentials/`**, **`data_contracts/`**, **`mlops/`** | **Independent (Expected Scope)** | Voice uses rubric phrases, credentials verify issuer documents, data contracts validate field schemas, and MLOps routes inference providers; none require occupation taxonomy lookups today. |

---

## 6. Known Benchmark & Runtime Limitations

1. **Synthetic Evaluation Suite Separation:** `evals/run_search_eval.py` and `evals/run_assessment_eval.py` execute against fixed self-contained synthetic benchmarks (`search_benchmark.json` and deterministic unit cases) and are intentionally isolated from external taxonomy tables so regression thresholds stay deterministic across machines. End-to-end hiring ranking accuracy on real applicant outcomes remains unmeasured until labeled recruiter outcome datasets exist.
2. **Database Dialect Separation:** `run_real_data_experiments.py` uses an ephemeral local SQLite file so repeated benchmarking never alters local/production data. Full PostgreSQL 16 (`pgvector` HNSW cosine similarity, `tsvector` GIN full-text search, `trg_job_versions_immutable` triggers, and `pg_dump`/`pg_restore`) is exercised in GitHub Actions CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)).
3. **Partial Coverage of `15-*` Taxonomy:** Using `--hot-tech-only` kept the imported O\*NET slice focused (`180` net-new hot-tech + core skills) and excluded niche tools such as `"data mining"` unless imported with `--all-tech` or supplemented via ESCO (`import_esco.py --fetch-api`).
