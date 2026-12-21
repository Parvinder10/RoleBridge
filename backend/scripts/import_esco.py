"""Reproducible, idempotent European Commission ESCO skill taxonomy importer.

Supports:
1. Local JSON snapshots (such as data/experiments/esco_v1_2_skills_sample.json)
2. Local ESCO CSV exports (columns: conceptUri, preferredLabel, altLabels, skillType)
3. Direct bounded queries against official https://ec.europa.eu/esco/api

Usage:
    python -m scripts.import_esco --input data/experiments/esco_v1_2_skills_sample.json
    python -m scripts.import_esco --fetch-api --queries python postgresql kubernetes
"""

import argparse
import csv
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.jobs import SkillTaxonomy

ESCO_SOURCE_DATASET = "esco"
ESCO_DEFAULT_VERSION = "1.2"
ESCO_API_BASE = "https://ec.europa.eu/esco/api"
_PAREN_SUFFIX_RE = re.compile(r"\s*\([^)]*\)\s*$")


@dataclass
class EscoImportSummary:
    source_dataset: str = ESCO_SOURCE_DATASET
    source_version: str = ESCO_DEFAULT_VERSION
    license: str = "European Commission ESCO (CC BY 4.0 / EU Open Data)"
    processed: int = 0
    inserted: int = 0
    aliases_merged: int = 0
    skipped_existing: int = 0
    related_links_added: int = 0
    errors: list[str] = field(default_factory=list)


def _norm_base(label: str) -> str:
    return _PAREN_SUFFIX_RE.sub("", label.strip()).strip().lower()


def _merge_aliases(existing: list[str] | None, additions: list[str], canonical: str) -> list[str]:
    merged: list[str] = []
    seen: set[str] = {canonical.lower()}
    for item in list(existing or []) + additions:
        cleaned = str(item or "").strip()
        if not cleaned or len(cleaned) > 120:
            continue
        k = cleaned.lower()
        if k not in seen:
            seen.add(k)
            merged.append(cleaned)
    return merged


def _load_esco_records_from_file(input_path: Path) -> tuple[list[dict[str, Any]], str]:
    if not input_path.exists():
        raise FileNotFoundError(f"ESCO source file not found: {input_path}")
    suffix = input_path.suffix.lower()
    if suffix == ".json":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        version = str(data.get("source_version") or ESCO_DEFAULT_VERSION)
        skills = list(data.get("skills") or [])
        return skills, version
    if suffix in {".csv", ".tsv"}:
        delim = "\t" if suffix == ".tsv" else ","
        out: list[dict[str, Any]] = []
        with input_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=delim)
            for row in reader:
                pref = (row.get("preferredLabel") or row.get("preferred_label") or "").strip()
                if not pref:
                    continue
                raw_alts = row.get("altLabels") or row.get("alt_labels") or ""
                alts = [a.strip() for a in re.split(r"[\n;|]+", raw_alts) if a.strip()]
                raw_broader = row.get("broaderSkills") or row.get("broader_skills") or ""
                broader = [b.strip() for b in re.split(r"[\n;|]+", raw_broader) if b.strip()]
                out.append(
                    {
                        "uri": (row.get("conceptUri") or row.get("uri") or "").strip(),
                        "preferred_label": pref,
                        "alt_labels": alts,
                        "broader_skills": broader,
                        "skill_type": (row.get("skillType") or row.get("skill_type") or "skill"),
                    }
                )
        return out, ESCO_DEFAULT_VERSION
    raise ValueError(f"Unsupported ESCO input format: {input_path.suffix}")


def fetch_esco_skills_api(
    queries: list[str],
    *,
    per_query_limit: int = 3,
    transport: httpx.BaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Fetch bounded public ESCO skills with English preferred/alt labels and broader links."""
    by_uri: dict[str, dict[str, Any]] = {}
    with httpx.Client(timeout=20.0, transport=transport) as client:
        for q in queries:
            sres = client.get(
                f"{ESCO_API_BASE}/search",
                params={"language": "en", "type": "skill", "text": q, "limit": per_query_limit},
            )
            sres.raise_for_status()
            hits = (sres.json().get("_embedded", {}) or {}).get("results", []) or []
            for hit in hits[:per_query_limit]:
                uri = str(hit.get("uri") or "").strip()
                if not uri or uri in by_uri:
                    continue
                dres = client.get(
                    f"{ESCO_API_BASE}/resource/skill",
                    params={"uri": uri, "language": "en"},
                )
                dres.raise_for_status()
                d = dres.json()
                pref = str(
                    (d.get("preferredLabel") or {}).get("en") or d.get("title") or ""
                ).strip()
                if not pref:
                    continue
                alts = [
                    str(a).strip()
                    for a in ((d.get("alternativeLabel") or {}).get("en") or [])
                    if str(a).strip()
                ]
                broader = [
                    str(b.get("title")).strip()
                    for b in ((d.get("_links") or {}).get("broaderSkill") or [])
                    if b.get("title")
                ]
                by_uri[uri] = {
                    "uri": uri,
                    "preferred_label": pref,
                    "alt_labels": alts[:20],
                    "broader_skills": broader[:10],
                    "skill_type": str(d.get("skillType") or "skill"),
                }
    return list(by_uri.values())


def import_esco_skills(
    db: Session,
    records: list[dict[str, Any]],
    *,
    source_version: str = ESCO_DEFAULT_VERSION,
) -> EscoImportSummary:
    """Import or enrich SkillTaxonomy with ESCO skills and aliases idempotently."""
    summary = EscoImportSummary(source_version=source_version)
    existing_rows = list(db.scalars(select(SkillTaxonomy)).all())
    by_lower: dict[str, SkillTaxonomy] = {r.canonical_name.lower(): r for r in existing_rows}
    by_base: dict[str, SkillTaxonomy] = {_norm_base(r.canonical_name): r for r in existing_rows}
    now = datetime.now(UTC)

    seen_in_batch: set[str] = set()
    pending_links: list[tuple[SkillTaxonomy, list[str]]] = []

    for idx, rec in enumerate(records, start=1):
        summary.processed += 1
        pref = str(rec.get("preferred_label") or "").strip()
        if not pref:
            summary.errors.append(f"Record {idx}: missing preferred_label.")
            continue
        pref_key = pref.lower()
        if pref_key in seen_in_batch:
            summary.skipped_existing += 1
            continue
        seen_in_batch.add(pref_key)

        alts = [str(a).strip() for a in (rec.get("alt_labels") or []) if str(a).strip()]
        broader = [str(b).strip() for b in (rec.get("broader_skills") or []) if str(b).strip()]
        category = str(rec.get("skill_type") or "ESCO Skill").strip() or "ESCO Skill"
        if category.lower() == "skill":
            category = "ESCO Skill"
        uri = str(rec.get("uri") or "").strip()
        esco_short_id = f"esco:{uri.rsplit('/', 1)[-1][:48]}" if uri else None

        target = by_lower.get(pref_key) or by_base.get(_norm_base(pref))
        if target is not None:
            new_alts = list(alts)
            if pref.lower() != target.canonical_name.lower():
                new_alts.append(pref)
            updated_aliases = _merge_aliases(target.aliases, new_alts, target.canonical_name)
            if updated_aliases != list(target.aliases or []):
                target.aliases = updated_aliases
                summary.aliases_merged += 1
            else:
                summary.skipped_existing += 1
            if broader:
                pending_links.append((target, broader))
            continue

        row = SkillTaxonomy(
            canonical_name=pref[:255],
            category=category[:100],
            onet_element_id=esco_short_id,
            aliases=_merge_aliases([], alts, pref),
            related_skill_ids=[],
            source_dataset=ESCO_SOURCE_DATASET,
            source_version=source_version,
            imported_at=now,
        )
        db.add(row)
        db.flush()
        by_lower[pref_key] = row
        by_base[_norm_base(pref)] = row
        summary.inserted += 1
        if broader:
            pending_links.append((row, broader))

    for row, broader_names in pending_links:
        rel_ids = list(row.related_skill_ids or [])
        seen_rel = set(str(x) for x in rel_ids)
        changed = False
        for bname in broader_names:
            match = by_lower.get(bname.lower()) or by_base.get(_norm_base(bname))
            if match is not None and match.id != row.id and str(match.id) not in seen_rel:
                rel_ids.append(str(match.id))
                seen_rel.add(str(match.id))
                summary.related_links_added += 1
                changed = True
        if changed:
            row.related_skill_ids = rel_ids

    db.commit()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Import ESCO v1.2 skill taxonomy idempotently.")
    parser.add_argument("--input", type=Path, default=None, help="Path to ESCO JSON/CSV file.")
    parser.add_argument(
        "--fetch-api", action="store_true", help="Fetch live from ec.europa.eu API."
    )
    parser.add_argument(
        "--queries",
        nargs="+",
        default=["python", "postgresql", "docker", "kubernetes", "typescript", "sql"],
    )
    args = parser.parse_args()

    if args.input is not None:
        records, ver = _load_esco_records_from_file(args.input)
    elif args.fetch_api:
        records = fetch_esco_skills_api(args.queries)
        ver = ESCO_DEFAULT_VERSION
    else:
        raise SystemExit("Provide either --input <file> or --fetch-api.")

    db = SessionLocal()
    try:
        summary = import_esco_skills(db, records, source_version=ver)
        print(json.dumps(summary.__dict__, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
