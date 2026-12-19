from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.jobs import SkillTaxonomy
from scripts.import_onet import ONET_SOURCE_DATASET, ONET_SOURCE_VERSION, import_onet_tsv


def test_onet_import_idempotent_and_provenance(db_session: Session) -> None:
    sample_path = Path(__file__).resolve().parent.parent / "data" / "onet_v29_sample.tsv"

    first = import_onet_tsv(db_session, sample_path)
    assert first.processed == 18
    assert first.inserted == 18
    assert first.errors == []

    # Idempotent re-import must insert 0 and skip existing
    second = import_onet_tsv(db_session, sample_path)
    assert second.processed == 18
    assert second.inserted == 0
    assert second.skipped_existing == 18

    python_skill = db_session.scalar(
        select(SkillTaxonomy).where(SkillTaxonomy.canonical_name == "Python")
    )
    assert python_skill is not None
    assert python_skill.source_dataset == ONET_SOURCE_DATASET
    assert python_skill.source_version == ONET_SOURCE_VERSION
    assert python_skill.onet_element_id == "43232402"


def test_onet_import_handles_duplicates_and_invalid_rows(
    db_session: Session, tmp_path: Path
) -> None:
    bad_tsv = tmp_path / "onet_dups_invalid.tsv"
    bad_tsv.write_text(
        "Element ID\tCanonical Name\tCategory\n"
        "99.A.1\tUniqueTestSkill\tTechnical Skills\n"
        "99.A.1\tUniqueTestSkill\tTechnical Skills\n"
        "\tMissingElementId\tTechnical Skills\n",
        encoding="utf-8",
    )

    summary = import_onet_tsv(db_session, bad_tsv)
    assert summary.processed == 3
    assert summary.inserted == 1
    assert summary.skipped_duplicate_in_file == 1
    assert len(summary.errors) == 1
