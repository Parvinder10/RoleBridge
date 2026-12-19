import json
import math
import os
import tempfile
import uuid
from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from alembic import command
from app.models.extraction import ResumeEvidenceBlock, ResumeExtraction
from app.models.identity import Candidate, User
from app.models.resumes import Resume
from app.modules.profiles.service import extract_profile_from_resume
from app.modules.search.service import search_candidates
from app.schemas.search import CandidateSearchRequest
from scripts.import_onet import import_onet_tsv


def _dcg(relevances: list[int]) -> float:
    return sum(rel / math.log2(idx + 2) for idx, rel in enumerate(relevances))


def _ndcg_at_k(ranked_keys: list[str], rel_map: dict[str, int], k: int = 10) -> float:
    actual = [rel_map.get(key, 0) for key in ranked_keys[:k]]
    ideal = sorted(rel_map.values(), reverse=True)[:k]
    ideal_dcg = _dcg(ideal)
    if ideal_dcg == 0:
        return 0.0
    return _dcg(actual) / ideal_dcg


def run_evaluation() -> dict:
    eval_dir = Path(__file__).resolve().parent
    backend_dir = eval_dir.parent
    data = json.loads((eval_dir / "search_benchmark.json").read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "search_eval.sqlite3"
        db_url = f"sqlite:///{db_path.as_posix()}"
        os.environ["DATABASE_URL"] = db_url

        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "alembic"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.upgrade(cfg, "head")

        engine = create_engine(db_url, connect_args={"check_same_thread": False})
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

        cid_to_key: dict[uuid.UUID, str] = {}
        key_to_cid: dict[str, uuid.UUID] = {}
        actor_id = uuid.uuid4()

        with SessionLocal() as db:
            import_onet_tsv(db, backend_dir / "data" / "onet_v29_sample.tsv")

            db.add(User(id=actor_id, email="eval_recruiter@example.com", password_hash="x"))
            db.flush()

            for cand in data["candidates"]:
                uid = uuid.uuid4()
                cid = uuid.uuid4()
                rid = uuid.uuid4()
                rext_id = uuid.uuid4()
                raw_text = "\n".join(cand["lines"])

                db.add(
                    User(
                        id=uid,
                        email=f"{cand['key']}@eval.example.com",
                        password_hash="x",
                    )
                )
                db.add(
                    Candidate(
                        id=cid,
                        user_id=uid,
                        full_name=cand["full_name"],
                        email=f"{cand['key']}@eval.example.com",
                    )
                )
                db.add(
                    Resume(
                        id=rid,
                        candidate_id=cid,
                        original_filename=f"{cand['key']}.docx",
                        detected_file_type="docx",
                        declared_mime_type=(
                            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                        ),
                        file_size_bytes=len(raw_text.encode("utf-8")),
                        sha256_checksum=uuid.uuid4().hex + uuid.uuid4().hex,
                        storage_key=f"eval_{rid.hex}",
                        status="VALIDATED",
                        is_active=True,
                    )
                )
                db.add(
                    ResumeExtraction(
                        id=rext_id,
                        resume_id=rid,
                        candidate_id=cid,
                        extraction_version=1,
                        extractor_name="python-docx",
                        extractor_version="eval",
                        status="COMPLETED",
                        page_count=0,
                        block_count=1,
                    )
                )
                db.add(
                    ResumeEvidenceBlock(
                        id=uuid.uuid4(),
                        extraction_id=rext_id,
                        resume_id=rid,
                        candidate_id=cid,
                        block_index=0,
                        block_type="paragraph",
                        page_number=None,
                        raw_text=raw_text,
                        char_start=0,
                        char_end=len(raw_text),
                    )
                )
                db.commit()

                extract_profile_from_resume(
                    db,
                    resume_id=rid,
                    user_id=uid,
                    actor_role="CANDIDATE",
                    roles={"CANDIDATE"},
                )
                cid_to_key[cid] = cand["key"]
                key_to_cid[cand["key"]] = cid

            modes = ("lexical", "semantic", "hybrid")
            mode_metrics: dict[str, dict[str, float]] = {}

            for mode in modes:
                r5_list: list[float] = []
                r10_list: list[float] = []
                p5_list: list[float] = []
                mrr_list: list[float] = []
                ndcg10_list: list[float] = []
                false_excl_list: list[float] = []
                stability_list: list[float] = []
                latencies: list[float] = []

                for q in data["queries"]:
                    rel_map: dict[str, int] = q["relevance"]
                    relevant_keys = {k for k, v in rel_map.items() if v > 0}

                    res = search_candidates(
                        db,
                        payload=CandidateSearchRequest(
                            query_text=q["query_text"],
                            mode=mode,
                            limit=20,
                            offset=0,
                        ),
                        actor_id=actor_id,
                    )
                    latencies.append(float(res.latency_ms))
                    ranked_keys = [cid_to_key[r.candidate_id] for r in res.results]

                    top5 = ranked_keys[:5]
                    top10 = ranked_keys[:10]
                    r5_list.append(len(set(top5) & relevant_keys) / len(relevant_keys))
                    r10_list.append(len(set(top10) & relevant_keys) / len(relevant_keys))
                    p5_list.append(len(set(top5) & relevant_keys) / max(1, len(top5)))
                    false_excl_list.append(len(relevant_keys - set(top10)) / len(relevant_keys))

                    rr = 0.0
                    for idx, k in enumerate(ranked_keys, start=1):
                        if k in relevant_keys:
                            rr = 1.0 / idx
                            break
                    mrr_list.append(rr)
                    ndcg10_list.append(_ndcg_at_k(ranked_keys, rel_map, k=10))

                    para_res = search_candidates(
                        db,
                        payload=CandidateSearchRequest(
                            query_text=q["paraphrase"],
                            mode=mode,
                            limit=20,
                            offset=0,
                        ),
                        actor_id=actor_id,
                    )
                    para_top5 = {cid_to_key[r.candidate_id] for r in para_res.results[:5]}
                    orig_top5 = set(top5)
                    union_size = len(orig_top5 | para_top5)
                    stability_list.append(
                        len(orig_top5 & para_top5) / union_size if union_size else 1.0
                    )

                n = len(data["queries"])
                mode_metrics[mode] = {
                    "recall_at_5": round(sum(r5_list) / n, 4),
                    "recall_at_10": round(sum(r10_list) / n, 4),
                    "precision_at_5": round(sum(p5_list) / n, 4),
                    "mrr": round(sum(mrr_list) / n, 4),
                    "ndcg_at_10": round(sum(ndcg10_list) / n, 4),
                    "false_exclusion_rate": round(sum(false_excl_list) / n, 4),
                    "ranking_stability": round(sum(stability_list) / n, 4),
                    "avg_query_latency_ms": round(sum(latencies) / n, 2),
                }

            # Protected-attribute counterfactual invariance check
            cf_res = search_candidates(
                db,
                payload=CandidateSearchRequest(
                    query_text="Python FastAPI PostgreSQL developer",
                    mode="hybrid",
                    limit=20,
                ),
                actor_id=actor_id,
            )
            by_key = {cid_to_key[r.candidate_id]: r for r in cf_res.results}
            cf_a = by_key.get("cand_counterfactual_a")
            cf_b = by_key.get("cand_counterfactual_b")
            invariance_passed = (
                cf_a is not None
                and cf_b is not None
                and cf_a.lexical_score == cf_b.lexical_score
                and cf_a.semantic_score == cf_b.semantic_score
            )

        engine.dispose()

        return {
            "dataset": data["dataset_name"],
            "candidate_count": len(data["candidates"]),
            "query_count": len(data["queries"]),
            "modes": mode_metrics,
            "protected_attribute_invariance_passed": invariance_passed,
        }


if __name__ == "__main__":
    print(json.dumps(run_evaluation(), indent=2))
