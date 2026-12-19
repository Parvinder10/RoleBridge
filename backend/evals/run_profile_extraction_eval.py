"""Evaluate deterministic structured profile extraction on labelled synthetic resumes."""

import json
from pathlib import Path

from app.modules.profiles.extractor import extract_structured_profile


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    prec = tp / (tp + fp) if (tp + fp) else 1.0
    rec = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return {"precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3)}


def main() -> None:
    bench_path = Path(__file__).resolve().parent / "profile_benchmark.json"
    dataset = json.loads(bench_path.read_text(encoding="utf-8"))

    counts = {
        cat: {"tp": 0, "fp": 0, "fn": 0}
        for cat in ("skills", "experience", "education", "projects", "certifications")
    }
    total_items = 0
    anchored_items = 0
    duplicate_skills = 0
    invented_dates = 0

    for row in dataset:
        res = extract_structured_profile(
            [(row["id"], row["text"])],
            taxonomy_names=[],
            taxonomy_aliases={},
        )
        pred_skills = [s.normalized_name for s in res.skills]
        duplicate_skills += len(pred_skills) - len(set(pred_skills))

        for item in res.skills:
            total_items += 1
            if item.source_snippet and item.evidence_block_id == row["id"]:
                anchored_items += 1

        for item in res.entries:
            total_items += 1
            if item.source_snippet and item.evidence_block_id == row["id"]:
                anchored_items += 1
            if item.start_date_text and item.start_date_text not in row["text"]:
                invented_dates += 1
            if item.end_date_text and item.end_date_text not in row["text"]:
                invented_dates += 1

        exp_sk = set(row["expected_skills"])
        got_sk = set(pred_skills)
        counts["skills"]["tp"] += len(exp_sk & got_sk)
        counts["skills"]["fp"] += len(got_sk - exp_sk)
        counts["skills"]["fn"] += len(exp_sk - got_sk)

        for cat in ("experience", "education", "projects", "certifications"):
            exp_set = set(row[f"expected_{cat}"])
            got_set = {
                e.title
                for e in res.entries
                if e.entry_type == cat.rstrip("s")
                or (cat == "experience" and e.entry_type == "experience")
                or (cat == "education" and e.entry_type == "education")
            }
            # normalize entry_type mapping
            etype = {
                "experience": "experience",
                "education": "education",
                "projects": "project",
                "certifications": "certification",
            }[cat]
            got_set = {e.title for e in res.entries if e.entry_type == etype and e.title}
            counts[cat]["tp"] += len(exp_set & got_set)
            counts[cat]["fp"] += len(got_set - exp_set)
            counts[cat]["fn"] += len(exp_set - got_set)

    report = {
        "sample_count": len(dataset),
        "categories": {cat: _prf(**v) for cat, v in counts.items()},
        "evidence_link_accuracy": round(anchored_items / total_items, 3) if total_items else 1.0,
        "duplicate_skill_rate": round(duplicate_skills / max(1, total_items), 3),
        "invented_date_count": invented_dates,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
