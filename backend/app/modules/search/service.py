import math
import time
import uuid

from fastapi import status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.embeddings import EmbeddingError, get_embedding_provider
from app.core.errors import AppError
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
)

RRF_K = 60


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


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
        stmt = (
            select(
                CandidateSearchDocument.candidate_id,
                func.ts_rank_cd(
                    CandidateSearchDocument.search_tsv,
                    func.websearch_to_tsquery("english", or_query),
                ).label("score"),
            )
            .where(
                CandidateSearchDocument.candidate_id.in_(eligible_candidate_ids),
                CandidateSearchDocument.search_tsv.op("@@")(
                    func.websearch_to_tsquery("english", or_query)
                ),
            )
            .order_by(text("score DESC"), CandidateSearchDocument.candidate_id.asc())
            .limit(200)
        )
        rows = db.execute(stmt).all()
        return [(r[0], round(float(r[1]), 6)) for r in rows if float(r[1]) > 0.0]

    # SQLite fallback for local unit tests
    docs = db.scalars(
        select(CandidateSearchDocument).where(
            CandidateSearchDocument.candidate_id.in_(eligible_candidate_ids)
        )
    ).all()
    scored: list[tuple[uuid.UUID, float]] = []
    for d in docs:
        sk_low = d.weighted_skills_text.lower()
        ti_low = d.weighted_titles_text.lower()
        de_low = d.weighted_details_text.lower()
        score = 0.0
        for term in query_terms:
            t = term.lower()
            if t in sk_low:
                score += 1.0
            elif t in ti_low:
                score += 0.6
            elif t in de_low:
                score += 0.3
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
        dist_expr = CandidateSearchDocument.embedding.op("<=>")(
            text(f"CAST('{vec_literal}' AS vector)")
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
        return [(r[0], round(float(r[1]), 6)) for r in rows], True, "OK"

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
            scored.append((d.candidate_id, round(sim, 6)))
    scored.sort(key=lambda x: (-x[1], str(x[0])))
    return scored[:200], True, "OK"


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

    taxonomy_rows = db.scalars(select(SkillTaxonomy)).all()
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

    if payload.mode in ("lexical", "hybrid"):
        lex_list = _lexical_candidates(
            db,
            eligible_candidate_ids=eligible_cids,
            query_terms=parsed.lexical_terms,
            raw_query=query_for_search,
        )

    if payload.mode in ("semantic", "hybrid"):
        sem_list, semantic_available, semantic_status = _semantic_candidates(
            db,
            eligible_candidate_ids=eligible_cids,
            query_text=query_for_search,
        )
        # If semantic failed or unavailable in hybrid mode, lexical results still surface
        if payload.mode == "semantic" and not semantic_available:
            sem_list = []

    lex_rank_map = {cid: (idx + 1, score) for idx, (cid, score) in enumerate(lex_list)}
    sem_rank_map = {cid: (idx + 1, score) for idx, (cid, score) in enumerate(sem_list)}

    candidate_pool = set(lex_rank_map.keys()) | set(sem_rank_map.keys())
    if not payload.query_text.strip() and has_filters and not candidate_pool:
        candidate_pool = eligible_cids

    scored_pool: list[tuple[uuid.UUID, float]] = []
    for cid in candidate_pool:
        lr = lex_rank_map.get(cid)
        sr = sem_rank_map.get(cid)
        rrf = (1.0 / (RRF_K + lr[0]) if lr else 0.0) + (1.0 / (RRF_K + sr[0]) if sr else 0.0)
        scored_pool.append((cid, round(rrf, 6)))

    scored_pool.sort(key=lambda x: (-x[1], str(x[0])))
    total_count = len(scored_pool)
    page_slice = scored_pool[payload.offset : payload.offset + payload.limit]
    page_cids = [cid for cid, _ in page_slice]

    # Batch-load candidate identities, skills, and entries (no N+1 queries)
    candidates_by_id = {
        c.id: c for c in db.scalars(select(Candidate).where(Candidate.id.in_(page_cids))).all()
    }
    page_ext_ids = [doc_by_cid[c].profile_extraction_id for c in page_cids]
    skills_by_cid: dict[uuid.UUID, list[CandidateSkill]] = {}
    if page_ext_ids:
        for sk in db.scalars(
            select(CandidateSkill).where(CandidateSkill.profile_extraction_id.in_(page_ext_ids))
        ).all():
            skills_by_cid.setdefault(sk.candidate_id, []).append(sk)

    entries_by_cid: dict[uuid.UUID, list[CandidateProfileEntry]] = {}
    if page_ext_ids:
        for ent in db.scalars(
            select(CandidateProfileEntry).where(
                CandidateProfileEntry.profile_extraction_id.in_(page_ext_ids)
            )
        ).all():
            entries_by_cid.setdefault(ent.candidate_id, []).append(ent)

    req_set = {s.lower() for s in parsed.required_skills}
    pref_set = {s.lower() for s in parsed.preferred_skills}

    results: list[CandidateSearchResultOut] = []
    for idx, (cid, rrf) in enumerate(page_slice, start=payload.offset + 1):
        cand = candidates_by_id[cid]
        doc = doc_by_cid[cid]
        lr = lex_rank_map.get(cid)
        sr = sem_rank_map.get(cid)

        cand_skills = skills_by_cid.get(cid, [])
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

        # Build strictly grounded explanation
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
        if lr:
            parts.append(f"Lexical match rank #{lr[0]} (score {lr[1]}).")
        if sr:
            parts.append(f"Semantic similarity rank #{sr[0]} (score {sr[1]}).")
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
