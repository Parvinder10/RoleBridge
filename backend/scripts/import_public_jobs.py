"""Authorized public job postings importer (NYC Open Data kpav-sd4t).

Imports real public-sector job postings (no candidate PII) into RoleBridge
Jobs + JobVersions + JobRequirements deterministically linked to SkillTaxonomy,
or exports O*NET occupation profiles as workspace-compatible CSV for ETL tests.

Usage:
    python -m scripts.import_public_jobs --input data/experiments/nyc_open_jobs_sample.json \
        --owner-email recruiter@example.com
"""

import argparse
import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.identity import Role, RoleName, User, UserRole
from app.models.jobs import Job, JobRequirement, JobVersion, SkillTaxonomy
from app.modules.audit.service import record_audit_event
from app.modules.profiles.extractor import _build_skill_patterns

NYC_OPEN_DATA_ENDPOINT = "https://data.cityofnewyork.us/resource/kpav-sd4t.json"
NYC_DATASET_SOURCE = "NYC Open Data — Jobs NYC Postings (kpav-sd4t)"
NYC_LICENSE = "NYC Open Data Public Domain"

_EDU_RE = re.compile(
    r"\b(Doctorate|Ph\.?D\.?|Master(?:'s)? Degree|Baccalaureate Degree|"
    r"Bachelor(?:'s)? Degree|Associate(?:'s)? Degree)\b",
    re.IGNORECASE,
)


@dataclass
class PublicJobsImportSummary:
    source_dataset: str = NYC_DATASET_SOURCE
    license: str = NYC_LICENSE
    processed: int = 0
    inserted_jobs: int = 0
    skipped_existing: int = 0
    requirements_linked: int = 0
    unmatched_skill_postings: int = 0
    errors: list[str] = field(default_factory=list)


def _normalize_edu_label(raw: str) -> str:
    low = raw.lower()
    if "doctor" in low or "ph" in low:
        return "PhD / Doctorate"
    if "master" in low:
        return "Master's Degree"
    if "assoc" in low:
        return "Associate's Degree"
    return "Bachelor's Degree"


def _resolve_owner_user(db: Session, owner_email: str | None) -> User:
    if owner_email:
        user = db.scalar(select(User).where(User.email == owner_email.lower().strip()))
        if user is None:
            raise ValueError(f"Owner user not found: {owner_email}")
        return user
    user = db.scalar(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.name.in_((RoleName.ADMIN.value, RoleName.RECRUITER.value)))
        .limit(1)
    )
    if user is None:
        raise ValueError("No ADMIN or RECRUITER user found; pass --owner-email explicitly.")
    return user


def import_nyc_postings(
    db: Session,
    postings: list[dict[str, Any]],
    *,
    owner_email: str | None = None,
    publish: bool = False,
) -> PublicJobsImportSummary:
    """Import public NYC Open Data job postings idempotently with deterministic requirements."""
    summary = PublicJobsImportSummary()
    owner = _resolve_owner_user(db, owner_email)

    tax_rows = list(db.scalars(select(SkillTaxonomy)).all())
    tax_by_lower = {t.canonical_name.lower(): t for t in tax_rows}
    patterns = _build_skill_patterns(
        [t.canonical_name for t in tax_rows],
        {t.canonical_name: list(t.aliases or []) for t in tax_rows},
    )

    existing_markers = {
        desc
        for desc in db.scalars(select(JobVersion.description_text)).all()
        if "[NYC Job ID:" in desc
    }

    for idx, post in enumerate(postings, start=1):
        summary.processed += 1
        job_id_str = str(post.get("job_id") or "").strip()
        title = str(post.get("business_title") or post.get("civil_service_title") or "").strip()
        desc_body = str(post.get("job_description") or "").strip()
        if not job_id_str or not title or not desc_body:
            summary.errors.append(f"Row {idx}: missing job_id, title, or job_description.")
            continue

        marker = f"[NYC Job ID: {job_id_str}]"
        if any(marker in d for d in existing_markers):
            summary.skipped_existing += 1
            continue

        agency = str(post.get("agency") or "NYC Agency").strip()
        location = str(post.get("work_location") or "New York, NY").strip()
        min_qual = str(post.get("minimum_qual_requirements") or "").strip()
        pref_skills = str(post.get("preferred_skills") or "").strip()
        full_text = f"{title}\n{desc_body}\n{min_qual}\n{pref_skills}"

        req_skills_found: list[str] = []
        seen_sk: set[str] = set()
        for canon, surface, _is_alias, pat in patterns:
            if len(surface.strip()) <= 2 and surface.lower() in {"c", "r", "go"}:
                if not re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(surface)}(?![A-Za-z0-9_+])",
                    full_text,
                ):
                    continue
            if pat.search(full_text) and canon.lower() not in seen_sk:
                seen_sk.add(canon.lower())
                req_skills_found.append(canon)
        if not req_skills_found:
            summary.unmatched_skill_postings += 1

        edu_matches = _EDU_RE.findall(min_qual)
        edu_labels = list(dict.fromkeys(_normalize_edu_label(m) for m in edu_matches))

        composed_desc = (
            f"{desc_body[:3500]}\n\n"
            f"Minimum Qualifications: {min_qual[:1200] or 'N/A'}\n"
            f"Preferred Skills: {pref_skills[:1200] or 'N/A'}\n\n"
            f"Source: {NYC_DATASET_SOURCE} | License: {NYC_LICENSE} | {marker}"
        )

        job = Job(created_by=owner.id, status="open" if publish else "draft")
        db.add(job)
        db.flush()

        jv = JobVersion(
            job_id=job.id,
            version_number=1,
            title=title[:255],
            department=agency[:150],
            location=location[:150],
            description_text=composed_desc,
            is_published=False,
            created_by=owner.id,
            updated_by=owner.id,
        )
        db.add(jv)
        db.flush()

        for sk_name in req_skills_found[:12]:
            tax = tax_by_lower.get(sk_name.lower())
            is_pref_only = bool(
                pref_skills
                and sk_name.lower() in pref_skills.lower()
                and sk_name.lower() not in desc_body.lower()
            )
            db.add(
                JobRequirement(
                    job_version_id=jv.id,
                    skill_id=tax.id if tax else None,
                    requirement_type="skill",
                    priority="preferred" if is_pref_only else "required",
                    label=sk_name,
                    specification={
                        "source_dataset": "nyc_open_data_jobs",
                        "nyc_job_id": job_id_str,
                    },
                )
            )
            summary.requirements_linked += 1

        for edu_label in edu_labels[:1]:
            db.add(
                JobRequirement(
                    job_version_id=jv.id,
                    skill_id=None,
                    requirement_type="education",
                    priority="required",
                    label=edu_label,
                    specification={
                        "source_dataset": "nyc_open_data_jobs",
                        "nyc_job_id": job_id_str,
                    },
                )
            )
            summary.requirements_linked += 1

        if publish:
            db.flush()
            jv.is_published = True
            jv.published_by = owner.id

        record_audit_event(
            db,
            actor_id=owner.id,
            actor_role="SYSTEM",
            action="PUBLIC_JOB_IMPORTED",
            entity_type="job",
            entity_id=job.id,
            metadata={"nyc_job_id": job_id_str, "skills_matched": len(req_skills_found)},
        )
        existing_markers.add(composed_desc)
        summary.inserted_jobs += 1

    db.commit()
    return summary


def export_onet_occupations_workspace_csv(
    *,
    occupations_tsv: Path,
    tech_skills_tsv: Path,
    output_csv: Path,
) -> int:
    """Export O*NET v29.0 occupations + Hot Technologies into Data Workspace CSV format."""
    tech_by_soc: dict[str, list[str]] = {}
    with tech_skills_tsv.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            soc = (row.get("O*NET-SOC Code") or "").strip()
            ex = (row.get("Example") or "").strip()
            if soc and ex:
                bucket = tech_by_soc.setdefault(soc, [])
                if ex not in bucket:
                    bucket.append(ex)

    rows_written = 0
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with (
        occupations_tsv.open("r", encoding="utf-8-sig", newline="") as fin,
        output_csv.open("w", encoding="utf-8", newline="") as fout,
    ):
        writer = csv.DictWriter(
            fout,
            fieldnames=[
                "external_key",
                "full_name",
                "current_title",
                "employer",
                "location",
                "skills",
                "qualifications",
            ],
        )
        writer.writeheader()
        for occ in csv.DictReader(fin, delimiter="\t"):
            soc = (occ.get("O*NET-SOC Code") or "").strip()
            title = (occ.get("Title") or "").strip()
            if not soc or not title:
                continue
            writer.writerow(
                {
                    "external_key": f"ONET-29-{soc}",
                    "full_name": f"{title} [O*NET v29.0 Occupation Profile]",
                    "current_title": title,
                    "employer": "USDOL/ETA O*NET v29.0 (CC BY 4.0)",
                    "location": "United States (Standard Occupation)",
                    "skills": ", ".join(tech_by_soc.get(soc, [])[:15]),
                    "qualifications": f"O*NET SOC {soc}",
                }
            )
            rows_written += 1
    return rows_written


def main() -> None:
    parser = argparse.ArgumentParser(description="Import authorized NYC Open Data job postings.")
    parser.add_argument("--input", type=Path, default=None, help="Path to local JSON snapshot.")
    parser.add_argument("--fetch-limit", type=int, default=20)
    parser.add_argument("--owner-email", type=str, default=None)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()

    if args.input is not None:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        postings = list(payload.get("jobs") if isinstance(payload, dict) else payload)
    else:
        res = httpx.get(
            NYC_OPEN_DATA_ENDPOINT,
            params={"$limit": args.fetch_limit},
            timeout=20.0,
        )
        res.raise_for_status()
        postings = list(res.json())

    db = SessionLocal()
    try:
        summary = import_nyc_postings(
            db,
            postings,
            owner_email=args.owner_email,
            publish=args.publish,
        )
        print(json.dumps(summary.__dict__, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
