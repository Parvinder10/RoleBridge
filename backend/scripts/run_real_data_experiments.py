"""Run controlled RoleBridge real-world dataset experiments and print JSON metrics.

Uses an isolated temporary SQLite database so local/production databases are untouched.
Expects official O*NET archive at D:\\.tmp_experiments\\db_29_0_text.zip (if present),
or falls back to data/experiments/ excerpt files.
"""

import json
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.core.security import hash_password
from app.core.storage import LocalPrivateStorage
from app.models.identity import Candidate, Role, RoleName, User, UserRole
from app.models.jobs import JobVersion, SkillTaxonomy
from app.models.profiles import CandidateSkill
from app.models.resumes import Resume
from app.modules.assessments.service import evaluate_candidate_for_job
from app.modules.extraction.service import run_resume_extraction
from app.modules.ingestion.etl import build_skill_alias_lookup, normalize_skills_list
from app.modules.profiles.service import extract_profile_from_resume
from app.modules.talent_graph.service import (
    match_candidates_to_job_version,
    sync_full_talent_graph,
)
from app.schemas.assessments import AssessmentEvaluateRequest
from scripts.import_esco import import_esco_skills
from scripts.import_onet import import_onet_distribution, import_onet_tsv
from scripts.import_public_jobs import export_onet_occupations_workspace_csv, import_nyc_postings


def _setup_temp_db(tmp_dir: Path):
    db_file = tmp_dir / "experiments.sqlite3"
    eng = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with Session() as db:
        for rn in RoleName:
            db.add(Role(name=rn.value))
        rec = User(
            id=uuid.uuid4(),
            email="exp.recruiter@example.com",
            password_hash=hash_password("ExperimentPass123!"),
        )
        db.add(rec)
        db.flush()
        rec_role = db.scalar(select(Role).where(Role.name == RoleName.RECRUITER.value))
        db.add(UserRole(user_id=rec.id, role_id=rec_role.id))
        db.commit()
    return eng, Session


def _probe_extraction_and_etl(db, storage_root: Path, label: str) -> dict[str, object]:
    alias_lookup = build_skill_alias_lookup(db)
    sample_surface_terms = (
        "Py3K, Postgres, TypeScript, Tableau, Splunk, Kubernetes, React.js, Apache Spark, "
        "Agile project management, data mining, MySQL"
    )
    norm_list, direct_hits, unmapped = normalize_skills_list(sample_surface_terms, alias_lookup)

    # Synthetic resume extraction test with PDF using real ESCO/O*NET surface forms
    from tests.test_extraction import make_text_pdf

    cand_user = User(
        id=uuid.uuid4(),
        email=f"cand.{label}.{uuid.uuid4().hex[:6]}@example.com",
        password_hash="h",
    )
    db.add(cand_user)
    db.flush()
    cand_role = db.scalar(select(Role).where(Role.name == RoleName.CANDIDATE.value))
    db.add(UserRole(user_id=cand_user.id, role_id=cand_role.id))
    cand = Candidate(user_id=cand_user.id, full_name=f"Synth {label}", email=cand_user.email)
    db.add(cand)
    db.flush()

    store = LocalPrivateStorage(storage_root)
    rid = uuid.uuid4()
    pdf_bytes = make_text_pdf(
        [
            "Skills: Py3K, Postgres, TypeScript, Tableau, Splunk, MySQL, React.js",
            "Experience: 2021 - 2024 Backend Engineer at Demo Corp",
        ]
    )
    tmp_f = storage_root / f"tmp_{rid}.pdf"
    tmp_f.write_bytes(pdf_bytes)
    store.save_from_temp(tmp_f, f"{rid}.pdf")

    res = Resume(
        id=rid,
        candidate_id=cand.id,
        original_filename="synth.pdf",
        detected_file_type="pdf",
        declared_mime_type="application/pdf",
        file_size_bytes=len(pdf_bytes),
        sha256_checksum=uuid.uuid4().hex + uuid.uuid4().hex,
        storage_key=f"{rid}.pdf",
        status="VALIDATED",
        is_active=True,
    )
    db.add(res)
    db.commit()

    run_resume_extraction(
        db,
        resume_id=rid,
        user_id=cand_user.id,
        actor_role="CANDIDATE",
        roles={"CANDIDATE"},
        storage=store,
    )
    extract_profile_from_resume(
        db,
        resume_id=rid,
        user_id=cand_user.id,
        actor_role="CANDIDATE",
        roles={"CANDIDATE"},
    )
    skills = list(
        db.scalars(select(CandidateSkill).where(CandidateSkill.candidate_id == cand.id)).all()
    )
    linked = sum(1 for s in skills if s.skill_taxonomy_id is not None)
    return {
        "taxonomy_total": int(db.scalar(select(func.count(SkillTaxonomy.id))) or 0),
        "etl_direct_hits": direct_hits,
        "etl_unmapped": unmapped,
        "etl_normalized": norm_list,
        "profile_skills_extracted": [s.normalized_name for s in skills],
        "profile_skills_taxonomy_linked": linked,
        "candidate_id": str(cand.id),
    }


def main() -> None:
    data_root = Path(__file__).resolve().parents[1] / "data"
    exp_dir = data_root / "experiments"
    onet_zip = Path(r"D:\.tmp_experiments\db_29_0_text.zip")

    report: dict[str, object] = {}
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        store_dir = tmp_dir / "resumes"
        store_dir.mkdir(parents=True, exist_ok=True)
        eng, Session = _setup_temp_db(tmp_dir)

        with Session() as db:
            # Stage 1: Baseline (18 sample skills)
            s_base = import_onet_tsv(db, data_root / "onet_v29_sample.tsv")
            report["baseline_onet_sample"] = s_base.__dict__
            report["probe_before"] = _probe_extraction_and_etl(db, store_dir, "before")

            # Stage 2: Official O*NET v29.0 archive (full zip if present, else curated excerpt)
            if onet_zip.exists():
                s_onet = import_onet_distribution(
                    db,
                    onet_zip=onet_zip,
                    hot_tech_only=True,
                    import_occupations=True,
                    job_owner_email="exp.recruiter@example.com",
                    publish_jobs=True,
                    occupation_limit=38,
                    soc_prefix="15-",
                )
                s_onet_dup = import_onet_distribution(
                    db,
                    onet_zip=onet_zip,
                    hot_tech_only=True,
                    import_occupations=True,
                    job_owner_email="exp.recruiter@example.com",
                    occupation_limit=38,
                    soc_prefix="15-",
                )
            else:
                s_onet = import_onet_distribution(
                    db,
                    onet_dir=exp_dir,
                    hot_tech_only=True,
                    import_occupations=True,
                    job_owner_email="exp.recruiter@example.com",
                    publish_jobs=True,
                    occupation_limit=8,
                )
                s_onet_dup = import_onet_distribution(
                    db,
                    onet_dir=exp_dir,
                    hot_tech_only=True,
                    import_occupations=True,
                    job_owner_email="exp.recruiter@example.com",
                    occupation_limit=8,
                )
            report["onet_v29_import"] = s_onet.__dict__
            report["onet_v29_repeat_import"] = s_onet_dup.__dict__

            # Stage 3: ESCO v1.2 skills sample + repeat idempotency
            esco_raw = json.loads(
                (exp_dir / "esco_v1_2_skills_sample.json").read_text(encoding="utf-8")
            )
            s_esco = import_esco_skills(db, esco_raw["skills"], source_version="1.2")
            s_esco_dup = import_esco_skills(db, esco_raw["skills"], source_version="1.2")
            report["esco_v1_2_import"] = s_esco.__dict__
            report["esco_v1_2_repeat_import"] = s_esco_dup.__dict__

            # Stage 4: NYC Open Data real public postings
            nyc_raw = json.loads(
                (exp_dir / "nyc_open_jobs_sample.json").read_text(encoding="utf-8")
            )
            s_nyc = import_nyc_postings(
                db, nyc_raw["jobs"], owner_email="exp.recruiter@example.com", publish=True
            )
            s_nyc_dup = import_nyc_postings(
                db, nyc_raw["jobs"], owner_email="exp.recruiter@example.com", publish=True
            )
            report["nyc_jobs_import"] = s_nyc.__dict__
            report["nyc_jobs_repeat_import"] = s_nyc_dup.__dict__

            # Stage 5: Probe After Enrichment + Related-Skill Assessment Check + Talent Graph
            report["probe_after"] = _probe_extraction_and_etl(db, store_dir, "after")

            # Verify related_skill_ids from O*NET Commodity Code preserves strict no-equivalence
            pg_tax = db.scalar(
                select(SkillTaxonomy).where(SkillTaxonomy.canonical_name == "PostgreSQL")
            )
            rel_names = []
            if pg_tax and pg_tax.related_skill_ids:
                rel_rows = db.scalars(
                    select(SkillTaxonomy).where(
                        SkillTaxonomy.id.in_([uuid.UUID(x) for x in pg_tax.related_skill_ids])
                    )
                ).all()
                rel_names = [r.canonical_name for r in rel_rows]
            report["postgresql_related_onet_skills"] = rel_names

            # Sync Talent Graph & evaluate match + deterministic assessment on first NYC posting
            rec_user = db.scalar(select(User).where(User.email == "exp.recruiter@example.com"))
            tg_sync = sync_full_talent_graph(db, limit_records=500, tenant_key="default")
            nyc_jvs = list(
                db.scalars(
                    select(JobVersion).where(
                        JobVersion.is_published.is_(True),
                        JobVersion.description_text.contains("[NYC Job ID:"),
                    )
                ).all()
            )
            tg_matched_jobs = 0
            tg_match_count = 0
            nyc_eval_summary = None
            for nyc_jv in nyc_jvs:
                m = match_candidates_to_job_version(db, job_version_id=nyc_jv.id)
                if m.items:
                    tg_matched_jobs += 1
                    tg_match_count += len(m.items)
                    if nyc_eval_summary is None and rec_user is not None:
                        cand_uuid = uuid.UUID(str(report["probe_after"]["candidate_id"]))
                        ev_out, _ = evaluate_candidate_for_job(
                            db,
                            payload=AssessmentEvaluateRequest(
                                job_version_id=nyc_jv.id,
                                candidate_id=cand_uuid,
                                force=True,
                            ),
                            actor_id=rec_user.id,
                            actor_role="RECRUITER",
                        )
                        nyc_eval_summary = {
                            "job_title": nyc_jv.title,
                            "overall_status": ev_out.overall_status,
                            "required_met": ev_out.required_met_count,
                            "required_missing": ev_out.required_missing_count,
                            "required_unmet": ev_out.required_unmet_count,
                            "preferred_met": ev_out.preferred_met_count,
                        }
            report["talent_graph_sync"] = tg_sync.model_dump()
            report["nyc_jobs_with_talent_graph_matches"] = tg_matched_jobs
            report["nyc_job_talent_graph_matches"] = tg_match_count
            report["nyc_job_assessment_check"] = nyc_eval_summary

            # Export workspace CSV from O*NET sample
            ws_csv = tmp_dir / "workspace_onet.csv"
            ws_rows = export_onet_occupations_workspace_csv(
                occupations_tsv=exp_dir / "onet_v29_occupations_excerpt.tsv",
                tech_skills_tsv=exp_dir / "onet_v29_technology_skills_excerpt.tsv",
                output_csv=ws_csv,
            )
            report["workspace_csv_rows_exported"] = ws_rows

        eng.dispose()

    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
