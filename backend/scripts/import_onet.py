"""Reproducible, idempotent O*NET v29.0 skill taxonomy importer.

Usage:
    python -m scripts.import_onet --input data/onet_v29_sample.tsv
"""

import argparse
import csv
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.jobs import SkillTaxonomy

ONET_SOURCE_DATASET = "onet"
ONET_SOURCE_VERSION = "29.0"


@dataclass
class ImportSummary:
    source_dataset: str = ONET_SOURCE_DATASET
    source_version: str = ONET_SOURCE_VERSION
    processed: int = 0
    inserted: int = 0
    skipped_existing: int = 0
    skipped_duplicate_in_file: int = 0
    errors: list[str] = field(default_factory=list)


def import_onet_tsv(db: Session, tsv_path: Path) -> ImportSummary:
    """Import O*NET v29.0 skills/technology skills from a TSV file idempotently."""
    summary = ImportSummary()
    if not tsv_path.exists():
        raise FileNotFoundError(f"O*NET source file not found: {tsv_path}")

    existing_names = {
        name.lower(): skill
        for skill in db.scalars(select(SkillTaxonomy)).all()
        for name in [skill.canonical_name]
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Import O*NET v29.0 skill taxonomy.")
    parser.add_argument("--input", type=Path, required=True, help="Path to O*NET TSV file.")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        summary = import_onet_tsv(db, args.input)
        print(json.dumps(summary.__dict__, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
