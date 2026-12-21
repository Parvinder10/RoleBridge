import math
import re
import time
import uuid
from collections import Counter

from fastapi import status
from sqlalchemy import Float, func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.embeddings import EmbeddingError, get_embedding_provider
from app.core.errors import AppError
from app.models.credentials import CandidateCredential
from app.models.identity import Candidate
from app.models.jobs import SkillTaxonomy
from app.models.profiles import CandidateProfileEntry, CandidateSkill
from app.models.resumes import Resume
from app.models.search import CandidateSearchDocument, SearchRun
from app.modules.search.query_parser import parse_search_query
from app.schemas.search import (
    CandidateSearchRequest,
    CandidateSearchResponse,
    CandidateSearchResultOut,
    MatchedSkillSummary,
    ParsedQueryOut,
    RelevantEntrySummary,
    SearchEvidenceRef,
    SearchHealthOut,
    SearchWeightsIn,
)

RRF_K = 60

MIN_SEMANTIC_SIM = 0.11
_PROVENANCE_WEIGHTS = {
    "VERIFIED": 1.0,
    "EXTRACTED": 0.85,
    "UNCERTAIN": 0.45,
    "INFERRED": 0.35,
}


def _classify_skill_provenance(sk: CandidateSkill) -> str:
    if sk.review_status in ("CONFIRMED", "CORRECTED"):
        return "VERIFIED"
    if sk.evidence_type == "INFERRED":
        return "INFERRED"
    if sk.review_status == "UNCERTAIN":
        return "UNCERTAIN"
    return "EXTRACTED"


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _word_boundary_match_count(term: str, haystack: str) -> int:
    if not term or not haystack:
        return 0
    pat = re.compile(rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_+])", re.IGNORECASE)
    return len(pat.findall(haystack))


def _lexical_candidates(
    db: Session,
    *,
    eligible_candidate_ids: set[uuid.UUID],
    query_terms: list[str],
    raw_query: str,
) -> list[tuple[uuid.UUID, float]]:
    if not eligible_candidate_ids or (not query_terms and not raw_query.strip()):
        return []

    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    if is_pg:
        or_query = " OR ".join(query_terms) if query_terms else raw_query
        tsq = func.websearch_to_tsquery(text("'english'::regconfig"), or_query)
        stmt = (
            select(
                CandidateSearchDocument.candidate_id,
                func.ts_rank_cd(CandidateSearchDocument.search_tsv, tsq).label("score"),
            )
            .where(
                CandidateSearchDocument.candidate_id.in_(eligible_candidate_ids),
                CandidateSearchDocument.search_tsv.op("@@")(tsq),
            )
            .order_by(text("score DESC"), CandidateSearchDocument.candidate_id.asc())
            .limit(200)
        )
        rows = db.execute(stmt).all()
        return [(r[0], round(float(r[1]), 6)) for r in rows if float(r[1]) > 0.0]

    # SQLite word-boundary weighted lexical fallback (avoids naive substring collisions)
    docs = db.scalars(
        select(CandidateSearchDocument).where(
            CandidateSearchDocument.candidate_id.in_(eligible_candidate_ids)
        )
    ).all()
    scored: list[tuple[uuid.UUID, float]] = []
    for d in docs:
        score = 0.0
        for term in query_terms:
            sk_hits = _word_boundary_match_count(term, d.weighted_skills_text)
            ti_hits = _word_boundary_match_count(term, d.weighted_titles_text)
            de_hits = _word_boundary_match_count(term, d.weighted_details_text)
            if sk_hits:
                score += 1.2 * min(sk_hits, 2)
            if ti_hits:
                score += 0.7 * min(ti_hits, 2)
            if de_hits:
                score += 0.35 * min(de_hits, 2)
        if score > 0.0:
            scored.append((d.candidate_id, round(score, 6)))
    scored.sort(key=lambda x: (-x[1], str(x[0])))
    return scored[:200]


def _semantic_candidates(
    db: Session,
    *,
    eligible_candidate_ids: set[uuid.UUID],
    query_text: str,
) -> tuple[list[tuple[uuid.UUID, float]], bool, str]:
    if not eligible_candidate_ids or not query_text.strip():
        return [], True, "OK"

    try:
        provider = get_embedding_provider()
        qvec = provider.embed_texts([query_text])[0]
    except EmbeddingError:
        return [], False, "UNAVAILABLE"

    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    if is_pg:
        vec_literal = "[" + ",".join(str(float(x)) for x in qvec) + "]"
        dist_expr = CandidateSearchDocument.embedding.op("<=>", return_type=Float)(
            text("CAST(:qvec AS vector)").bindparams(qvec=vec_literal)
        )
        stmt = (
            select(
                CandidateSearchDocument.candidate_id,
                (1.0 - dist_expr).label("sim"),
            )
            .where(
                CandidateSearchDocument.candidate_id.in_(eligible_candidate_ids),
                CandidateSearchDocument.embedding.is_not(None),
                CandidateSearchDocument.embedding_status == "READY",
            )
            .order_by(dist_expr.asc(), CandidateSearchDocument.candidate_id.asc())
            .limit(200)
        )
        rows = db.execute(stmt).all()
        return (
            [(r[0], round(float(r[1]), 6)) for r in rows if float(r[1]) >= MIN_SEMANTIC_SIM],
            True,
            "OK",
        )

    docs = db.scalars(
        select(CandidateSearchDocument).where(
            CandidateSearchDocument.candidate_id.in_(eligible_candidate_ids),
            CandidateSearchDocument.embedding.is_not(None),
            CandidateSearchDocument.embedding_status == "READY",
        )
    ).all()
    scored: list[tuple[uuid.UUID, float]] = []
    for d in docs:
        if d.embedding:
            sim = _cosine_similarity(qvec, d.embedding)
            if sim >= MIN_SEMANTIC_SIM:
                scored.append((d.candidate_id, round(sim, 6)))
    scored.sort(key=lambda x: (-x[1], str(x[0])))
    return scored[:200], True, "OK"


def _assign_tied_ranks(items: list[tuple[uuid.UUID, float]]) -> dict[uuid.UUID, tuple[int, float]]:
    """Assign competition ranks so identical scores receive identical ranks."""
    ranked: dict[uuid.UUID, tuple[int, float]] = {}
    prev_score: float | None = None
    current_rank = 0
    for idx, (cid, score) in enumerate(items, start=1):
        rounded = round(score, 6)
        if prev_score is None or rounded != prev_score:
            current_rank = idx
            prev_score = rounded
        ranked[cid] = (current_rank, rounded)
    return ranked


def search_candidates(
    db: Session,
    *,
    payload: CandidateSearchRequest,
    actor_id: uuid.UUID,
) -> CandidateSearchResponse:
    t0 = time.perf_counter()

    has_filters = bool(
        payload.required_skills
        or payload.preferred_skills
        or (payload.education_keyword and payload.education_keyword.strip())
        or (payload.certification_keyword and payload.certification_keyword.strip())
    )
    if not payload.query_text.strip() and not has_filters:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "EMPTY_SEARCH_QUERY",
            "Provide a search query or at least one structured filter.",
        )

    weights = payload.weights or SearchWeightsIn()

    taxonomy_rows = db.scalars(select(SkillTaxonomy)).all()
    tax_by_id = {str(t.id): t.canonical_name for t in taxonomy_rows}
    related_skill_map: dict[str, set[str]] = {}
    for t in taxonomy_rows:
        for rel_id in t.related_skill_ids or []:
            rel_name = tax_by_id.get(str(rel_id))
            if rel_name:
                related_skill_map.setdefault(t.canonical_name.lower(), set()).add(rel_name)
                related_skill_map.setdefault(rel_name.lower(), set()).add(t.canonical_name)

    parsed = parse_search_query(
        payload.query_text,
        explicit_required_skills=payload.required_skills,
        explicit_preferred_skills=payload.preferred_skills,
        taxonomy_names=[t.canonical_name for t in taxonomy_rows],
        taxonomy_aliases={t.canonical_name: list(t.aliases or []) for t in taxonomy_rows},
    )

    # Active candidate search documents backed by validated, non-deleted resumes only
    active_docs = db.scalars(
        select(CandidateSearchDocument)
        .join(Resume, Resume.id == CandidateSearchDocument.resume_id)
        .where(Resume.deleted_at.is_(None), Resume.status == "VALIDATED")
    ).all()
    doc_by_cid = {d.candidate_id: d for d in active_docs}
    eligible_cids = set(doc_by_cid.keys())

    # Apply explicit structured filters cleanly in SQL
    if payload.required_skills and eligible_cids:
        req_lower = {s.strip().lower() for s in parsed.required_skills if s.strip()}
        if req_lower:
            ext_ids = [doc_by_cid[c].profile_extraction_id for c in eligible_cids]
            skill_rows = db.execute(
                select(CandidateSkill.candidate_id, CandidateSkill.normalized_name).where(
                    CandidateSkill.profile_extraction_id.in_(ext_ids),
                    func.lower(CandidateSkill.normalized_name).in_(req_lower),
                )
            ).all()
            matched_by_cand: dict[uuid.UUID, set[str]] = {}
            for cid, sname in skill_rows:
                matched_by_cand.setdefault(cid, set()).add(sname.lower())
            eligible_cids = {
                c for c in eligible_cids if req_lower.issubset(matched_by_cand.get(c, set()))
            }

    if payload.education_keyword and payload.education_keyword.strip() and eligible_cids:
        kw = f"%{payload.education_keyword.strip()}%"
        ext_ids = [doc_by_cid[c].profile_extraction_id for c in eligible_cids]
        edu_cids = set(
            db.scalars(
                select(CandidateProfileEntry.candidate_id).where(
                    CandidateProfileEntry.profile_extraction_id.in_(ext_ids),
                    CandidateProfileEntry.entry_type == "education",
                    (
                        CandidateProfileEntry.title.ilike(kw)
                        | CandidateProfileEntry.organization.ilike(kw)
                        | CandidateProfileEntry.source_snippet.ilike(kw)
                    ),
                )
            ).all()
        )
        eligible_cids &= edu_cids

    if payload.certification_keyword and payload.certification_keyword.strip() and eligible_cids:
        kw = f"%{payload.certification_keyword.strip()}%"
        ext_ids = [doc_by_cid[c].profile_extraction_id for c in eligible_cids]
        cert_cids = set(
            db.scalars(
                select(CandidateProfileEntry.candidate_id).where(
                    CandidateProfileEntry.profile_extraction_id.in_(ext_ids),
                    CandidateProfileEntry.entry_type == "certification",
                    (
                        CandidateProfileEntry.title.ilike(kw)
                        | CandidateProfileEntry.organization.ilike(kw)
                        | CandidateProfileEntry.source_snippet.ilike(kw)
                    ),
                )
            ).all()
        )
        eligible_cids &= cert_cids

    lex_list: list[tuple[uuid.UUID, float]] = []
    sem_list: list[tuple[uuid.UUID, float]] = []
    semantic_available = True
    semantic_status = "OK"

    query_for_search = payload.query_text.strip() or " ".join(
        [*parsed.required_skills, *parsed.preferred_skills]
    )

    if payload.mode in ("lexical", "hybrid", "reranked"):
        lex_list = _lexical_candidates(
            db,
            eligible_candidate_ids=eligible_cids,
            query_terms=parsed.lexical_terms,
            raw_query=query_for_search,
        )

    if payload.mode in ("semantic", "hybrid", "reranked"):
        semantic_query = (
            " ".join(parsed.lexical_terms) if parsed.lexical_terms else query_for_search
        )
        sem_list, semantic_available, semantic_status = _semantic_candidates(
            db,
            eligible_candidate_ids=eligible_cids,
            query_text=semantic_query,
        )
        if payload.mode == "semantic" and not semantic_available:
            sem_list = []

    lex_rank_map = _assign_tied_ranks(lex_list)
    sem_rank_map = _assign_tied_ranks(sem_list)

    candidate_pool = set(lex_rank_map.keys()) | set(sem_rank_map.keys())
    if not payload.query_text.strip() and has_filters and not candidate_pool:
        candidate_pool = eligible_cids

    # Batch-load skills & entries for the retrieved candidate pool (<= 200)
    pool_cids = list(candidate_pool)
    pool_ext_ids = [doc_by_cid[c].profile_extraction_id for c in pool_cids]
    skills_by_cid: dict[uuid.UUID, list[CandidateSkill]] = {}
    entries_by_cid: dict[uuid.UUID, list[CandidateProfileEntry]] = {}

    if pool_ext_ids:
        for sk in db.scalars(
            select(CandidateSkill).where(CandidateSkill.profile_extraction_id.in_(pool_ext_ids))
        ).all():
            skills_by_cid.setdefault(sk.candidate_id, []).append(sk)
        for ent in db.scalars(
            select(CandidateProfileEntry).where(
                CandidateProfileEntry.profile_extraction_id.in_(pool_ext_ids)
            )
        ).all():
            entries_by_cid.setdefault(ent.candidate_id, []).append(ent)

    verified_creds_by_cid: dict[uuid.UUID, int] = {}
    if pool_cids:
        for cred in db.scalars(
            select(CandidateCredential).where(
                CandidateCredential.candidate_id.in_(pool_cids),
                CandidateCredential.status == "verified",
            )
        ).all():
            verified_creds_by_cid[cred.candidate_id] = (
                verified_creds_by_cid.get(cred.candidate_id, 0) + 1
            )

    req_set = {s.lower() for s in parsed.required_skills}
    pref_set = {s.lower() for s in parsed.preferred_skills}

    # Compute weighted RRF + calibrated evidence features
    raw_rrf_by_cid: dict[uuid.UUID, float] = {}
    for cid in pool_cids:
        lr = lex_rank_map.get(cid)
        sr = sem_rank_map.get(cid)
        if payload.mode == "lexical":
            rrf = weights.w_lexical * (1.0 / (RRF_K + lr[0]) if lr else 0.0)
        elif payload.mode == "semantic":
            rrf = weights.w_semantic * (1.0 / (RRF_K + sr[0]) if sr else 0.0)
        else:
            rrf = (weights.w_lexical / (RRF_K + lr[0]) if lr else 0.0) + (
                weights.w_semantic / (RRF_K + sr[0]) if sr else 0.0
            )
        raw_rrf_by_cid[cid] = round(rrf, 6)

    max_rrf = max(raw_rrf_by_cid.values(), default=0.0)

    scored_entries: list[tuple[uuid.UUID, float, float, dict[str, float]]] = []
    for cid in pool_cids:
        rrf = raw_rrf_by_cid[cid]
        lr = lex_rank_map.get(cid)
        sr = sem_rank_map.get(cid)
        cand_skills = skills_by_cid.get(cid, [])
        cand_entries = entries_by_cid.get(cid, [])

        # Best provenance weight per normalized skill name
        best_skill_prov: dict[str, float] = {}
        for sk in cand_skills:
            p_label = _classify_skill_provenance(sk)
            p_w = _PROVENANCE_WEIGHTS[p_label]
            k_low = sk.normalized_name.lower()
            if p_w > best_skill_prov.get(k_low, 0.0):
                best_skill_prov[k_low] = p_w

        req_cov = (
            sum(best_skill_prov.get(r, 0.0) for r in req_set) / len(req_set)
            if req_set
            else (
                sum(best_skill_prov.values()) / max(len(best_skill_prov), 1)
                if best_skill_prov
                else 0.0
            )
        )
        pref_cov = (
            sum(best_skill_prov.get(p, 0.0) for p in pref_set) / len(pref_set) if pref_set else 0.0
        )

        # Provenance quality over matched skills (never overweights UNCERTAIN/INFERRED)
        matched_weights = [best_skill_prov[s] for s in (req_set | pref_set) if s in best_skill_prov]
        prov_score = (
            sum(matched_weights) / len(matched_weights)
            if matched_weights
            else (sum(best_skill_prov.values()) / len(best_skill_prov) if best_skill_prov else 0.0)
        )

        # Advisory related-skill hint bonus (strictly subordinate to direct required matches)
        related_hits = 0
        for r in req_set:
            if r not in best_skill_prov:
                rels = related_skill_map.get(r, set())
                if any(rel.lower() in best_skill_prov for rel in rels):
                    related_hits += 1
        advisory_related_bonus = min(0.08, 0.04 * related_hits)

        # Experience & qualification relevance from CandidateProfileEntry
        exp_text = " ".join(
            f"{e.title or ''} {e.organization or ''} {e.description or ''}"
            for e in cand_entries
            if e.entry_type in ("experience", "project")
        )
        exp_hits = sum(
            1 for t in parsed.lexical_terms if _word_boundary_match_count(t, exp_text) > 0
        )
        exp_ratio = exp_hits / max(len(parsed.lexical_terms), 1) if parsed.lexical_terms else 0.0

        qual_text = " ".join(
            f"{e.title or ''} {e.organization or ''} {e.source_snippet}"
            for e in cand_entries
            if e.entry_type in ("education", "certification")
        )
        qual_terms = [*parsed.education_terms, *parsed.certification_terms]
        qual_hits = sum(1 for qt in qual_terms if _word_boundary_match_count(qt, qual_text) > 0)
        qual_ratio = qual_hits / max(len(qual_terms), 1) if qual_terms else 0.0

        norm_hybrid = (rrf / max_rrf) if max_rrf > 0.0 else 0.0
        breakdown = {
            "lexical_component": round(
                weights.w_lexical * (1.0 / (RRF_K + lr[0]) if lr else 0.0), 6
            ),
            "semantic_component": round(
                weights.w_semantic * (1.0 / (RRF_K + sr[0]) if sr else 0.0), 6
            ),
            "exact_skill_component": round(weights.w_skill_exact * req_cov, 6),
            "preferred_skill_component": round(weights.w_skill_pref * pref_cov, 6),
            "provenance_component": round(weights.w_provenance * prov_score, 6),
            "experience_component": round(weights.w_experience * exp_ratio, 6),
            "qualification_component": round(weights.w_qualification * qual_ratio, 6),
            "related_advisory_component": round(advisory_related_bonus, 6),
        }

        if payload.mode == "reranked":
            final_score = round(
                0.35 * norm_hybrid
                + breakdown["exact_skill_component"]
                + breakdown["preferred_skill_component"]
                + breakdown["provenance_component"]
                + breakdown["experience_component"]
                + breakdown["qualification_component"]
                + breakdown["related_advisory_component"],
                6,
            )
        else:
            final_score = rrf

        scored_entries.append((cid, final_score, rrf, breakdown))

    scored_entries.sort(key=lambda x: (-x[1], -x[2], str(x[0])))
    total_count = len(scored_entries)
    page_slice = scored_entries[payload.offset : payload.offset + payload.limit]
    page_cids = [cid for cid, _, _, _ in page_slice]

    candidates_by_id = {
        c.id: c for c in db.scalars(select(Candidate).where(Candidate.id.in_(page_cids))).all()
    }

    results: list[CandidateSearchResultOut] = []
    for idx, (cid, final_score, rrf, breakdown) in enumerate(page_slice, start=payload.offset + 1):
        cand = candidates_by_id[cid]
        doc = doc_by_cid[cid]
        lr = lex_rank_map.get(cid)
        sr = sem_rank_map.get(cid)

        cand_skills = skills_by_cid.get(cid, [])
        prov_counts: Counter[str] = Counter(_classify_skill_provenance(s) for s in cand_skills)
        v_cred_count = verified_creds_by_cid.get(cid, 0)
        if v_cred_count > 0:
            prov_counts["VERIFIED_CREDENTIALS"] = v_cred_count
        cand_skill_names_lower = {s.normalized_name.lower() for s in cand_skills}

        matched_req = [
            MatchedSkillSummary.model_validate(s)
            for s in cand_skills
            if s.normalized_name.lower() in req_set
        ]
        matched_pref = [
            MatchedSkillSummary.model_validate(s)
            for s in cand_skills
            if s.normalized_name.lower() in pref_set
        ]
        missing_req = [r for r in parsed.required_skills if r.lower() not in cand_skill_names_lower]

        related_hints: list[dict[str, str]] = []
        for miss in missing_req:
            rels = related_skill_map.get(miss.lower(), set())
            for rel in sorted(rels):
                if rel.lower() in cand_skill_names_lower:
                    related_hints.append(
                        {
                            "required_skill": miss,
                            "related_candidate_skill": rel,
                            "provenance_status": "INFERRED",
                            "note": (
                                "Related skill advisory only; does not satisfy strict "
                                "required skill."
                            ),
                        }
                    )

        cand_entries = entries_by_cid.get(cid, [])[:5]
        rel_entries = [RelevantEntrySummary.model_validate(e) for e in cand_entries]

        ev_refs: list[SearchEvidenceRef] = []
        for ms in [*matched_req, *matched_pref]:
            ev_refs.append(
                SearchEvidenceRef(
                    target_type="skill",
                    target_id=ms.id,
                    evidence_block_id=ms.evidence_block_id,
                    resume_id=doc.resume_id,
                    source_snippet=ms.source_snippet,
                    review_status=ms.review_status,
                    evidence_type=ms.evidence_type,
                )
            )
        for re_item in rel_entries[:2]:
            ev_refs.append(
                SearchEvidenceRef(
                    target_type="entry",
                    target_id=re_item.id,
                    evidence_block_id=re_item.evidence_block_id,
                    resume_id=doc.resume_id,
                    source_snippet=re_item.source_snippet,
                    review_status=re_item.review_status,
                    evidence_type="DIRECT",
                )
            )
        if not ev_refs:
            for sk_item in cand_skills[:2]:
                ev_refs.append(
                    SearchEvidenceRef(
                        target_type="skill",
                        target_id=sk_item.id,
                        evidence_block_id=sk_item.evidence_block_id,
                        resume_id=doc.resume_id,
                        source_snippet=sk_item.source_snippet,
                        review_status=sk_item.review_status,
                        evidence_type=sk_item.evidence_type,
                    )
                )

        parts: list[str] = []
        if matched_req:
            names = ", ".join(
                f"{m.normalized_name} ({m.evidence_type}, {m.review_status})" for m in matched_req
            )
            parts.append(f"Matched required skills via profile evidence: {names}.")
        if matched_pref:
            pnames = ", ".join(
                f"{m.normalized_name} ({m.evidence_type}, {m.review_status})" for m in matched_pref
            )
            parts.append(f"Matched preferred skills: {pnames}.")
        if related_hints:
            hints = ", ".join(
                f"{h['related_candidate_skill']} (related to {h['required_skill']}, INFERRED)"
                for h in related_hints
            )
            parts.append(f"Related skill hints: {hints}.")
        if missing_req:
            parts.append(f"Missing required skills: {', '.join(missing_req)}.")
        if lr:
            parts.append(f"Lexical rank #{lr[0]} (score {lr[1]}).")
        if sr:
            parts.append(f"Semantic rank #{sr[0]} (score {sr[1]}).")
        if not parts:
            parts.append("Matched structured profile filters.")

        results.append(
            CandidateSearchResultOut(
                rank=idx,
                candidate_id=cid,
                full_name=cand.full_name,
                resume_id=doc.resume_id,
                profile_extraction_id=doc.profile_extraction_id,
                lexical_score=lr[1] if lr else None,
                lexical_rank=lr[0] if lr else None,
                semantic_score=sr[1] if sr else None,
                semantic_rank=sr[0] if sr else None,
                rrf_score=rrf,
                final_score=final_score,
                score_breakdown=breakdown,
                provenance_summary=dict(prov_counts),
                related_skill_hints=related_hints,
                missing_required_skills=missing_req,
                matched_required_skills=matched_req,
                matched_preferred_skills=matched_pref,
                relevant_entries=rel_entries,
                evidence_references=ev_refs,
                explanation_text=" ".join(parts),
            )
        )

    latency_ms = int((time.perf_counter() - t0) * 1000)
    run = SearchRun(
        actor_id=actor_id,
        query_text=payload.query_text.strip(),
        parsed_query={
            "required_skills": parsed.required_skills,
            "preferred_skills": parsed.preferred_skills,
            "education_terms": parsed.education_terms,
            "certification_terms": parsed.certification_terms,
        },
        retrieval_mode=payload.mode,
        total_results=total_count,
        semantic_available=semantic_available,
        latency_ms=latency_ms,
    )
    db.add(run)
    db.commit()

    return CandidateSearchResponse(
        search_run_id=run.id,
        mode=payload.mode,
        semantic_available=semantic_available,
        semantic_status=semantic_status,
        parsed_query=ParsedQueryOut(
            required_skills=parsed.required_skills,
            preferred_skills=parsed.preferred_skills,
            education_terms=parsed.education_terms,
            certification_terms=parsed.certification_terms,
        ),
        total_count=total_count,
        limit=payload.limit,
        offset=payload.offset,
        latency_ms=latency_ms,
        results=results,
    )


def get_search_health(db: Session) -> SearchHealthOut:
    settings = get_settings()
    try:
        provider = get_embedding_provider()
        sem_ok = True
        pname = provider.provider_name
        pmodel = provider.model_name
        pdim = provider.dimension
    except EmbeddingError:
        sem_ok = False
        pname = settings.embedding_provider
        pmodel = settings.embedding_model
        pdim = settings.embedding_dimension

    count = (
        db.scalar(
            select(func.count(CandidateSearchDocument.id))
            .join(Resume, Resume.id == CandidateSearchDocument.resume_id)
            .where(Resume.deleted_at.is_(None), Resume.status == "VALIDATED")
        )
        or 0
    )

    return SearchHealthOut(
        embedding_provider=pname,
        embedding_model=pmodel,
        embedding_dimension=pdim,
        semantic_available=sem_ok,
        indexed_candidates_count=int(count),
    )
