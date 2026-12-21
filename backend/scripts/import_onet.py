"""Reproducible, idempotent O*NET v29.0 skill taxonomy and occupational profile importer.

Supports both:
1. RoleBridge curated TSV format (--input data/onet_v29_sample.tsv)
2. Official O*NET v29.0 distribution archives (--onet-zip) or directories (--onet-dir)
   containing Skills.txt, Technology Skills.txt, Occupation Data.txt, Task Statements.txt,
   and Education, Training, and Experience.txt.

Usage:
    python -m scripts.import_onet --input data/onet_v29_sample.tsv
    python -m scripts.import_onet --onet-zip db_29_0_text.zip --soc-prefix 15- --import-occupations
"""

import argparse
import csv
import io
import json
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.identity import Role, RoleName, User, UserRole
from app.models.jobs import Job, JobRequirement, JobVersion, SkillTaxonomy

ONET_SOURCE_DATASET = "onet"
ONET_SOURCE_VERSION = "29.0"

_ONET_EDUCATION_LABELS: dict[str, str] = {
    "1": "Less than a High School Diploma",
    "2": "High School Diploma",
    "3": "Post-Secondary Certificate",
    "4": "Some College Courses",
    "5": "Associate's Degree",
    "6": "Bachelor's Degree",
    "7": "Post-Baccalaureate Certificate",
    "8": "Master's Degree",
    "9": "Post-Master's Certificate",
    "10": "First Professional Degree",
    "11": "Doctoral Degree",
    "12": "Post-Doctoral Training",
}


@dataclass
class ImportSummary:
    source_dataset: str = ONET_SOURCE_DATASET
    source_version: str = ONET_SOURCE_VERSION
    processed: int = 0
    inserted: int = 0
    skipped_existing: int = 0
    skipped_duplicate_in_file: int = 0
    related_links_added: int = 0
    occupations_imported: int = 0
    errors: list[str] = field(default_factory=list)


def import_onet_tsv(db: Session, tsv_path: Path) -> ImportSummary:
    """Import RoleBridge O*NET v29.0 TSV rows idempotently."""
    summary = ImportSummary()
    if not tsv_path.exists():
        raise FileNotFoundError(f"O*NET source file not found: {tsv_path}")

    existing_names = {
        skill.canonical_name.lower(): skill for skill in db.scalars(select(SkillTaxonomy)).all()
    }
    seen_in_file: set[str] = set()
    now = datetime.now(UTC)

    with tsv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        required_cols = {"Element ID", "Canonical Name", "Category"}
        if not reader.fieldnames or not required_cols.issubset(set(reader.fieldnames)):
            raise ValueError(
                f"Invalid O*NET TSV header. Expected at least: {sorted(required_cols)}"
            )

        for line_num, row in enumerate(reader, start=2):
            summary.processed += 1
            element_id = (row.get("Element ID") or "").strip()
            canonical_name = (row.get("Canonical Name") or "").strip()
            category = (row.get("Category") or "").strip()

            if not element_id or not canonical_name or not category:
                summary.errors.append(
                    f"Line {line_num}: missing required Element ID, Canonical Name, or Category."
                )
                continue

            key = canonical_name.lower()
            if key in seen_in_file:
                summary.skipped_duplicate_in_file += 1
                continue
            seen_in_file.add(key)

            if key in existing_names:
                summary.skipped_existing += 1
                continue

            skill = SkillTaxonomy(
                canonical_name=canonical_name,
                category=category,
                onet_element_id=element_id,
                aliases=[],
                related_skill_ids=[],
                source_dataset=ONET_SOURCE_DATASET,
                source_version=ONET_SOURCE_VERSION,
                imported_at=now,
            )
            db.add(skill)
            existing_names[key] = skill
            summary.inserted += 1

    db.commit()
    return summary


_ONET_EXCERPT_FILENAMES: dict[str, str] = {
    "Skills.txt": "onet_v29_skills_excerpt.tsv",
    "Technology Skills.txt": "onet_v29_technology_skills_excerpt.tsv",
    "Occupation Data.txt": "onet_v29_occupations_excerpt.tsv",
    "Task Statements.txt": "onet_v29_tasks_excerpt.tsv",
    "Education, Training, and Experience.txt": "onet_v29_education_excerpt.tsv",
}


def _read_onet_table(
    *,
    filename: str,
    onet_zip: Path | None,
    onet_dir: Path | None,
) -> list[dict[str, str]]:
    if onet_zip is not None:
        with zipfile.ZipFile(onet_zip) as zf:
            by_name = {Path(name).name: name for name in zf.namelist()}
            if filename not in by_name:
                return []
            with zf.open(by_name[filename]) as handle:
                return list(
                    csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8-sig"), delimiter="\t")
                )
    if onet_dir is not None:
        candidate = onet_dir / filename
        if not candidate.exists() and filename in _ONET_EXCERPT_FILENAMES:
            candidate = onet_dir / _ONET_EXCERPT_FILENAMES[filename]
        if not candidate.exists():
            return []
        with candidate.open("r", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle, delimiter="\t"))
    return []


def _resolve_job_owner(db: Session, owner_email: str | None) -> User | None:
    if owner_email:
        return db.scalar(select(User).where(User.email == owner_email.lower().strip()))
    return db.scalar(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.name.in_((RoleName.ADMIN.value, RoleName.RECRUITER.value)))
        .limit(1)
    )


def import_onet_distribution(
    db: Session,
    *,
    onet_zip: Path | None = None,
    onet_dir: Path | None = None,
    hot_tech_only: bool = True,
    soc_prefix: str | None = None,
    include_core_skills: bool = True,
    import_occupations: bool = False,
    job_owner_email: str | None = None,
    publish_jobs: bool = False,
    occupation_limit: int = 25,
) -> ImportSummary:
    """Import official O*NET v29.0 distribution tables cleanly and idempotently."""
    if onet_zip is None and onet_dir is None:
        raise ValueError("Provide either onet_zip or onet_dir.")
    if onet_zip is not None and not onet_zip.exists():
        raise FileNotFoundError(f"O*NET zip not found: {onet_zip}")
    if onet_dir is not None and not onet_dir.exists():
        raise FileNotFoundError(f"O*NET directory not found: {onet_dir}")

    summary = ImportSummary()
    now = datetime.now(UTC)
    existing = {s.canonical_name.lower(): s for s in db.scalars(select(SkillTaxonomy)).all()}
    commodity_groups: dict[str, list[SkillTaxonomy]] = {}
    seen_file: set[str] = set()

    def _upsert_skill(
        *,
        name: str,
        category: str,
        element_id: str,
        commodity_code: str | None = None,
    ) -> None:
        cleaned = name.strip()
        if not cleaned or len(cleaned) > 255:
            return
        summary.processed += 1
        k = cleaned.lower()
        if k in seen_file:
            summary.skipped_duplicate_in_file += 1
            if commodity_code and k in existing:
                commodity_groups.setdefault(commodity_code, []).append(existing[k])
            return
        seen_file.add(k)
        if k in existing:
            summary.skipped_existing += 1
            if commodity_code:
                commodity_groups.setdefault(commodity_code, []).append(existing[k])
            return
        skill = SkillTaxonomy(
            canonical_name=cleaned,
            category=category[:100],
            onet_element_id=element_id[:64],
            aliases=[],
            related_skill_ids=[],
            source_dataset=ONET_SOURCE_DATASET,
            source_version=ONET_SOURCE_VERSION,
            imported_at=now,
        )
        db.add(skill)
        existing[k] = skill
        summary.inserted += 1
        if commodity_code:
            commodity_groups.setdefault(commodity_code, []).append(skill)

    if include_core_skills:
        for row in _read_onet_table(filename="Skills.txt", onet_zip=onet_zip, onet_dir=onet_dir):
            soc = (row.get("O*NET-SOC Code") or "").strip()
            if soc_prefix and not soc.startswith(soc_prefix):
                continue
            ename = (row.get("Element Name") or "").strip()
            eid = (row.get("Element ID") or "").strip()
            if ename and eid:
                _upsert_skill(name=ename, category="O*NET Core Skills", element_id=eid)

    tech_rows = _read_onet_table(
        filename="Technology Skills.txt", onet_zip=onet_zip, onet_dir=onet_dir
    )
    for row in tech_rows:
        soc = (row.get("O*NET-SOC Code") or "").strip()
        if soc_prefix and not soc.startswith(soc_prefix):
            continue
        if hot_tech_only and (row.get("Hot Technology") or "").strip().upper() != "Y":
            continue
        ex = (row.get("Example") or "").strip()
        ccode = (row.get("Commodity Code") or "").strip() or "tech"
        if ex:
            _upsert_skill(
                name=ex,
                category="Technology Skills",
                element_id=ccode,
                commodity_code=ccode,
            )

    db.flush()

    # Link related Technology Skills sharing O*NET UNSPSC Commodity Code (bounded to 5 peers)
    for group in commodity_groups.values():
        uniq = list({s.id: s for s in group}.values())
        if len(uniq) < 2:
            continue
        for s in uniq:
            existing_rel = set(str(x) for x in (s.related_skill_ids or []))
            if len(existing_rel) >= 5:
                continue
            added = 0
            for peer in uniq:
                if peer.id == s.id or str(peer.id) in existing_rel:
                    continue
                existing_rel.add(str(peer.id))
                summary.related_links_added += 1
                added += 1
                if len(existing_rel) >= 5 or added >= 5:
                    break
            if added:
                s.related_skill_ids = list(existing_rel)

    if import_occupations:
        owner = _resolve_job_owner(db, job_owner_email)
        if owner is None:
            summary.errors.append(
                "Skipped occupation job import: no ADMIN or RECRUITER user found in database."
            )
        else:
            occ_rows = _read_onet_table(
                filename="Occupation Data.txt", onet_zip=onet_zip, onet_dir=onet_dir
            )
            task_rows = _read_onet_table(
                filename="Task Statements.txt", onet_zip=onet_zip, onet_dir=onet_dir
            )
            edu_rows = _read_onet_table(
                filename="Education, Training, and Experience.txt",
                onet_zip=onet_zip,
                onet_dir=onet_dir,
            )
            tasks_by_soc: dict[str, list[str]] = {}
            for tr in task_rows:
                soc = (tr.get("O*NET-SOC Code") or "").strip()
                txt = (tr.get("Task") or "").strip()
                if soc and txt:
                    tasks_by_soc.setdefault(soc, []).append(txt)

            tech_by_soc: dict[str, list[str]] = {}
            for tr in tech_rows:
                soc = (tr.get("O*NET-SOC Code") or "").strip()
                ex = (tr.get("Example") or "").strip()
                is_hot = (tr.get("Hot Technology") or "").strip().upper() == "Y"
                if soc and ex and is_hot:
                    bucket = tech_by_soc.setdefault(soc, [])
                    if ex not in bucket:
                        bucket.append(ex)

            modal_edu_by_soc: dict[str, str] = {}
            best_score_by_soc: dict[str, float] = {}
            for er in edu_rows:
                if (er.get("Scale ID") or "").strip() != "RL":
                    continue
                soc = (er.get("O*NET-SOC Code") or "").strip()
                cat = (er.get("Category") or "").strip()
                try:
                    pct = float(er.get("Data Value") or "0")
                except ValueError:
                    pct = 0.0
                if soc and cat in _ONET_EDUCATION_LABELS and pct > best_score_by_soc.get(soc, -1.0):
                    best_score_by_soc[soc] = pct
                    modal_edu_by_soc[soc] = _ONET_EDUCATION_LABELS[cat]

            existing_markers = {
                d
                for d in db.scalars(select(JobVersion.description_text)).all()
                if "[O*NET SOC:" in d
            }

            imported_count = 0
            for occ in occ_rows:
                if imported_count >= occupation_limit:
                    break
                soc = (occ.get("O*NET-SOC Code") or "").strip()
                title = (occ.get("Title") or "").strip()
                desc = (occ.get("Description") or "").strip()
                if not soc or not title or not desc:
                    continue
                if soc_prefix and not soc.startswith(soc_prefix):
                    continue
                marker = f"[O*NET SOC: {soc}]"
                if any(marker in d for d in existing_markers):
                    continue

                soc_tasks = tasks_by_soc.get(soc, [])[:5]
                task_block = "\n".join(f"- {t}" for t in soc_tasks)
                full_desc = (
                    f"{desc}\n\nCore Tasks:\n{task_block}\n\n"
                    f"Source: O*NET 29.0 Database (CC BY 4.0) | {marker}"
                    if task_block
                    else f"{desc}\n\nSource: O*NET 29.0 Database (CC BY 4.0) | {marker}"
                )

                job = Job(created_by=owner.id, status="open" if publish_jobs else "draft")
                db.add(job)
                db.flush()
                jv = JobVersion(
                    job_id=job.id,
                    version_number=1,
                    title=title[:255],
                    department="O*NET Occupational Taxonomy",
                    location="United States (Standard Occupation)",
                    description_text=full_desc,
                    is_published=False,
                    created_by=owner.id,
                    updated_by=owner.id,
                )
                db.add(jv)
                db.flush()

                for sk_name in tech_by_soc.get(soc, [])[:8]:
                    sk_row = existing.get(sk_name.lower())
                    db.add(
                        JobRequirement(
                            job_version_id=jv.id,
                            skill_id=sk_row.id if sk_row else None,
                            requirement_type="skill",
                            priority="preferred",
                            label=sk_name,
                            specification={"source_dataset": "onet", "soc_code": soc},
                        )
                    )
                if soc in modal_edu_by_soc and modal_edu_by_soc[soc] in {
                    "Associate's Degree",
                    "Bachelor's Degree",
                    "Master's Degree",
                    "Doctoral Degree",
                }:
                    db.add(
                        JobRequirement(
                            job_version_id=jv.id,
                            skill_id=None,
                            requirement_type="education",
                            priority="preferred",
                            label=modal_edu_by_soc[soc],
                            specification={"source_dataset": "onet", "soc_code": soc},
                        )
                    )
                if publish_jobs:
                    db.flush()
                    jv.is_published = True
                    jv.published_by = owner.id

                existing_markers.add(full_desc)
                imported_count += 1
                summary.occupations_imported += 1

    db.commit()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Import O*NET v29.0 taxonomy and occupations.")
    parser.add_argument("--input", type=Path, default=None, help="Path to RoleBridge O*NET TSV.")
    parser.add_argument("--onet-zip", type=Path, default=None, help="Official db_29_0_text.zip.")
    parser.add_argument("--onet-dir", type=Path, default=None, help="Extracted O*NET folder.")
    parser.add_argument("--all-tech", action="store_true", help="Include non-Hot Technology rows.")
    parser.add_argument("--soc-prefix", type=str, default=None, help="Filter O*NET-SOC prefix.")
    parser.add_argument("--import-occupations", action="store_true")
    parser.add_argument("--owner-email", type=str, default=None)
    parser.add_argument("--publish-jobs", action="store_true")
    parser.add_argument("--occupation-limit", type=int, default=25)
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.input is not None:
            summary = import_onet_tsv(db, args.input)
        elif args.onet_zip is not None or args.onet_dir is not None:
            summary = import_onet_distribution(
                db,
                onet_zip=args.onet_zip,
                onet_dir=args.onet_dir,
                hot_tech_only=not args.all_tech,
                soc_prefix=args.soc_prefix,
                import_occupations=args.import_occupations,
                job_owner_email=args.owner_email,
                publish_jobs=args.publish_jobs,
                occupation_limit=args.occupation_limit,
            )
        else:
            raise SystemExit("Provide --input, --onet-zip, or --onet-dir.")
        print(json.dumps(summary.__dict__, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
