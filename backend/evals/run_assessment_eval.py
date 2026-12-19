import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from app.modules.assessments.rule_engine import evaluate_requirements


def run_evaluation() -> dict:
    eval_dir = Path(__file__).resolve().parent
    data = json.loads((eval_dir / "assessment_benchmark.json").read_text(encoding="utf-8"))

    py_id = uuid.uuid4()
    pg_id = uuid.uuid4()
    mysql_id = uuid.uuid4()
    tax_by_id = {
        str(py_id): SimpleNamespace(id=py_id, canonical_name="Python", related_skill_ids=[]),
        str(pg_id): SimpleNamespace(
            id=pg_id, canonical_name="PostgreSQL", related_skill_ids=[str(mysql_id)]
        ),
    }

    correct = 0
    false_exclusions = 0
    missing_cases = 0
    related_false_equiv = 0
    evidence_valid = 0
    total_refs = 0
    contradiction_handled = False
    outcomes_by_id: dict[str, str] = {}

    now = datetime(2026, 12, 1, tzinfo=UTC)

    for case in data["cases"]:
        cid_blk = uuid.uuid4()
        cid_res = uuid.uuid4()
        skill_map = {"Python": py_id, "PostgreSQL": pg_id, "MySQL": mysql_id}

        skills = [
            SimpleNamespace(
                id=uuid.uuid4(),
                skill_taxonomy_id=skill_map.get(s),
                normalized_name=s,
                evidence_block_id=cid_blk,
                resume_id=cid_res,
                source_snippet=f"Skills: {s}",
                review_status="EXTRACTED",
                evidence_type="DIRECT",
            )
            for s in case["skills"]
        ]
        entries = [
            SimpleNamespace(
                id=uuid.uuid4(),
                entry_type="experience",
                title=e["title"],
                organization=e["org"],
                start_date_text=e["start"],
                end_date_text=e["end"],
                description=e["title"],
                evidence_block_id=cid_blk,
                resume_id=cid_res,
                source_snippet=f"{e['title']} | {e['org']}",
                review_status="EXTRACTED",
            )
            for e in case["experience"]
        ]

        reqs = [
            SimpleNamespace(
                id=uuid.uuid4(),
                requirement_type="skill",
                priority="required",
                label="Python",
                skill_id=py_id,
                min_years=None,
                specification={},
            ),
            SimpleNamespace(
                id=uuid.uuid4(),
                requirement_type="experience",
                priority="required",
                label="Backend Engineer",
                skill_id=None,
                min_years=3.0,
                specification={},
            ),
        ]
        if case.get("require_postgresql"):
            reqs.append(
                SimpleNamespace(
                    id=uuid.uuid4(),
                    requirement_type="skill",
                    priority="required",
                    label="PostgreSQL",
                    skill_id=pg_id,
                    min_years=None,
                    specification={},
                )
            )
        if case.get("require_work_auth"):
            reqs.append(
                SimpleNamespace(
                    id=uuid.uuid4(),
                    requirement_type="work_auth",
                    priority="required",
                    label="Work Authorization",
                    skill_id=None,
                    min_years=None,
                    specification={},
                )
            )

        out = evaluate_requirements(
            requirements=reqs,
            skills=skills,
            entries=entries,
            taxonomy_by_id=tax_by_id,
            block_pages={str(cid_blk): 1},
            eval_now=now,
        )
        outcomes_by_id[case["id"]] = out.overall_status
        if out.overall_status == case["expected_overall"]:
            correct += 1

        if case["expected_overall"] == "INSUFFICIENT_EVIDENCE":
            missing_cases += 1
            if out.overall_status == "NOT_ELIGIBLE":
                false_exclusions += 1

        if case.get("require_postgresql") and out.criteria[-1].status == "ELIGIBLE":
            related_false_equiv += 1

        if case["id"] == "case_07_contradictory_dates":
            contradiction_handled = out.overall_status == "INSUFFICIENT_EVIDENCE"

        for crit in out.criteria:
            for ref in crit.evidence_refs:
                total_refs += 1
                if ref["resume_id"] == str(cid_res) and ref["evidence_block_id"] == str(cid_blk):
                    evidence_valid += 1

    n = len(data["cases"])
    return {
        "dataset": data["dataset_name"],
        "case_count": n,
        "decision_accuracy": round(correct / n, 4),
        "false_exclusion_rate": round(false_exclusions / max(1, missing_cases), 4),
        "related_skill_false_equivalence_rate": float(related_false_equiv),
        "evidence_reference_validity": round(evidence_valid / max(1, total_refs), 4),
        "contradiction_handled": contradiction_handled,
        "counterfactual_consistent": (
            outcomes_by_id.get("case_09_counterfactual_a")
            == outcomes_by_id.get("case_10_counterfactual_b")
        ),
    }


if __name__ == "__main__":
    print(json.dumps(run_evaluation(), indent=2))
