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
                provenance_override = cand.get("provenance_override")
                if provenance_override:
                    from app.models.profiles import CandidateProfileEntry, CandidateSkill
                    from app.modules.search.indexer import sync_candidate_search_document

                    for sk in (
                        db.query(CandidateSkill).filter(CandidateSkill.candidate_id == cid).all()
                    ):
                        if provenance_override == "INFERRED":
                            sk.evidence_type = "INFERRED"
                            sk.review_status = "EXTRACTED"
                        else:
                            sk.review_status = provenance_override
                    for ent in (
                        db.query(CandidateProfileEntry)
                        .filter(CandidateProfileEntry.candidate_id == cid)
                        .all()
                    ):
                        ent.review_status = (
                            "EXTRACTED"
                            if provenance_override == "INFERRED"
                            else provenance_override
                        )
                    db.commit()
                    sync_candidate_search_document(db, candidate_id=cid)
                    db.commit()

                cid_to_key[cid] = cand["key"]
                key_to_cid[cand["key"]] = cid

            from app.core.embeddings import get_embedding_provider
            from app.schemas.search import SearchWeightsIn

            modes = ("lexical", "semantic", "hybrid", "reranked")
            mode_metrics: dict[str, dict[str, object]] = {}
            evidence_attribution_valid = True
            unsupported_match_count = 0

            for mode in modes:
                r5_list: list[float] = []
                r10_list: list[float] = []
                p5_list: list[float] = []
                mrr_list: list[float] = []
                ndcg5_list: list[float] = []
                ndcg10_list: list[float] = []
                false_excl_list: list[float] = []
                stability_list: list[float] = []
                latencies: list[float] = []
                slice_buckets: dict[str, list[dict[str, float]]] = {}
                no_match_returned = 0

                for q in data["queries"]:
                    rel_map: dict[str, int] = q["relevance"]
                    relevant_keys = {k for k, v in rel_map.items() if v > 0}
                    slice_name = q.get("slice", "general")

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

                    # Evidence attribution & unsupported-match check
                    for r in res.results:
                        if not r.evidence_references:
                            evidence_attribution_valid = False
                        for ref in r.evidence_references:
                            if not ref.source_snippet or not ref.source_snippet.strip():
                                evidence_attribution_valid = False

                    if not relevant_keys:
                        no_match_returned += len(res.results)
                        if mode in ("lexical", "hybrid", "reranked"):
                            unsupported_match_count += len(res.results)
                        slice_buckets.setdefault(slice_name, []).append(
                            {
                                "returned_count": float(len(res.results)),
                                "latency_ms": float(res.latency_ms),
                            }
                        )
                        continue

                    top5 = ranked_keys[:5]
                    top10 = ranked_keys[:10]
                    r5 = len(set(top5) & relevant_keys) / len(relevant_keys)
                    r10 = len(set(top10) & relevant_keys) / len(relevant_keys)
                    p5 = len(set(top5) & relevant_keys) / max(1, len(top5))
                    fe = len(relevant_keys - set(top10)) / len(relevant_keys)
                    r5_list.append(r5)
                    r10_list.append(r10)
                    p5_list.append(p5)
                    false_excl_list.append(fe)

                    rr = 0.0
                    for idx, k in enumerate(ranked_keys, start=1):
                        if k in relevant_keys:
                            rr = 1.0 / idx
                            break
                    mrr_list.append(rr)
                    ndcg5 = _ndcg_at_k(ranked_keys, rel_map, k=5)
                    ndcg10 = _ndcg_at_k(ranked_keys, rel_map, k=10)
                    ndcg5_list.append(ndcg5)
                    ndcg10_list.append(ndcg10)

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
                    slice_buckets.setdefault(slice_name, []).append(
                        {"ndcg_at_10": ndcg10, "recall_at_5": r5, "mrr": rr}
                    )

                n = max(1, len(r5_list))
                slice_summary: dict[str, dict[str, float]] = {}
                for s_name, rows in slice_buckets.items():
                    if s_name == "no_match":
                        slice_summary[s_name] = {
                            "query_count": float(len(rows)),
                            "returned_count": sum(r["returned_count"] for r in rows),
                        }
                    else:
                        slice_summary[s_name] = {
                            "query_count": float(len(rows)),
                            "ndcg_at_10": round(sum(r["ndcg_at_10"] for r in rows) / len(rows), 4),
                            "recall_at_5": round(
                                sum(r["recall_at_5"] for r in rows) / len(rows), 4
                            ),
                            "mrr": round(sum(r["mrr"] for r in rows) / len(rows), 4),
                        }

                mode_metrics[mode] = {
                    "recall_at_5": round(sum(r5_list) / n, 4),
                    "recall_at_10": round(sum(r10_list) / n, 4),
                    "precision_at_5": round(sum(p5_list) / n, 4),
                    "mrr": round(sum(mrr_list) / n, 4),
                    "ndcg_at_5": round(sum(ndcg5_list) / n, 4),
                    "ndcg_at_10": round(sum(ndcg10_list) / n, 4),
                    "false_exclusion_rate": round(sum(false_excl_list) / n, 4),
                    "ranking_stability": round(sum(stability_list) / n, 4),
                    "no_match_returned_count": no_match_returned,
                    "avg_query_latency_ms": round(sum(latencies) / max(1, len(latencies)), 2),
                    "slices": slice_summary,
                }

            # Protected-attribute counterfactual invariance check (hybrid + reranked)
            invariance_passed = True
            for check_mode in ("hybrid", "reranked"):
                cf_res = search_candidates(
                    db,
                    payload=CandidateSearchRequest(
                        query_text="Python FastAPI PostgreSQL developer",
                        mode=check_mode,
                        limit=20,
                    ),
                    actor_id=actor_id,
                )
                by_key = {cid_to_key[r.candidate_id]: r for r in cf_res.results}
                cf_a = by_key.get("cand_counterfactual_a")
                cf_b = by_key.get("cand_counterfactual_b")
                if not (
                    cf_a is not None
                    and cf_b is not None
                    and cf_a.lexical_score == cf_b.lexical_score
                    and cf_a.semantic_score == cf_b.semantic_score
                    and cf_a.rrf_score == cf_b.rrf_score
                    and cf_a.final_score == cf_b.final_score
                ):
                    invariance_passed = False

            # Verified evidence must outrank inferred-only evidence in reranked mode
            prov_res = search_candidates(
                db,
                payload=CandidateSearchRequest(
                    query_text="Python FastAPI PostgreSQL",
                    mode="reranked",
                    limit=20,
                ),
                actor_id=actor_id,
            )
            prov_ranks = {cid_to_key[r.candidate_id]: r.rank for r in prov_res.results}
            verified_outranks_inferred_passed = (
                "cand_verified_python" in prov_ranks
                and "cand_inferred_python" in prov_ranks
                and prov_ranks["cand_verified_python"] < prov_ranks["cand_inferred_python"]
            )

            emb = get_embedding_provider()
            default_weights = SearchWeightsIn().model_dump()

        engine.dispose()

        return {
            "dataset": data["dataset_name"],
            "license": data["license"],
            "provenance": "synthetic_internal_evaluation + onet_v29_0_taxonomy",
            "embedding_config": {
                "provider": emb.provider_name,
                "model": emb.model_name,
                "version": emb.model_version,
                "dimension": emb.dimension,
            },
            "weights_config": default_weights,
            "candidate_count": len(data["candidates"]),
            "query_count": len(data["queries"]),
            "modes": mode_metrics,
            "evidence_attribution_valid": evidence_attribution_valid,
            "unsupported_match_count": unsupported_match_count,
            "verified_outranks_inferred_passed": verified_outranks_inferred_passed,
            "protected_attribute_invariance_passed": invariance_passed,
        }


if __name__ == "__main__":
    print(json.dumps(run_evaluation(), indent=2))
