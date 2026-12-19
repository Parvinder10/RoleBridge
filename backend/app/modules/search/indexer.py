import hashlib
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.embeddings import EmbeddingError, get_embedding_provider
from app.models.identity import Candidate
from app.models.profiles import CandidateProfileEntry, CandidateSkill, ProfileExtraction
from app.models.resumes import Resume
from app.models.search import CandidateSearchDocument


def sync_candidate_search_document(db: Session, *, candidate_id: uuid.UUID) -> None:
    """Rebuild or incrementally update a candidate's search document and embedding."""
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    if is_pg:
        # Serialize concurrent search-index upserts for the same candidate on PostgreSQL.
        db.execute(select(Candidate.id).where(Candidate.id == candidate_id).with_for_update())

    latest_ext = db.scalar(
        select(ProfileExtraction)
        .join(Resume, Resume.id == ProfileExtraction.resume_id)
        .where(
            ProfileExtraction.candidate_id == candidate_id,
            ProfileExtraction.status == "COMPLETED",
            Resume.deleted_at.is_(None),
            Resume.status == "VALIDATED",
        )
        .order_by(ProfileExtraction.created_at.desc())
    )

    if latest_ext is None:
        db.execute(
            delete(CandidateSearchDocument).where(
                CandidateSearchDocument.candidate_id == candidate_id
            )
        )
        return

    skills = db.scalars(
        select(CandidateSkill).where(CandidateSkill.profile_extraction_id == latest_ext.id)
    ).all()
    entries = db.scalars(
        select(CandidateProfileEntry).where(
            CandidateProfileEntry.profile_extraction_id == latest_ext.id
        )
    ).all()

    skill_parts = []
    for sk in skills:
        skill_parts.append(sk.normalized_name)
        if sk.original_text.lower() != sk.normalized_name.lower():
            skill_parts.append(sk.original_text)
    weighted_skills = " ".join(skill_parts).strip()

    title_parts = []
    detail_parts = []
    for ent in entries:
        if ent.title:
            title_parts.append(ent.title)
        if ent.organization:
            title_parts.append(ent.organization)
        if ent.description:
            detail_parts.append(ent.description)
        if ent.start_date_text:
            detail_parts.append(ent.start_date_text)
        if ent.end_date_text:
            detail_parts.append(ent.end_date_text)

    weighted_titles = " ".join(title_parts).strip()
    weighted_details = " ".join(detail_parts).strip()
    searchable_text = "\n".join(
        p for p in (weighted_skills, weighted_titles, weighted_details) if p
    ).strip()

    content_hash = hashlib.sha256(searchable_text.encode("utf-8")).hexdigest()

    existing = db.scalar(
        select(CandidateSearchDocument).where(CandidateSearchDocument.candidate_id == candidate_id)
    )

    embedding_vec = existing.embedding if existing else None
    emb_provider = existing.embedding_provider if existing else None
    emb_model = existing.embedding_model if existing else None
    emb_version = existing.embedding_model_version if existing else None
    emb_dim = existing.embedding_dimension if existing else None
    emb_status = existing.embedding_status if existing else "MISSING"

    try:
        provider = get_embedding_provider()
        needs_reembed = (
            existing is None
            or existing.content_hash != content_hash
            or existing.embedding is None
            or existing.embedding_model != provider.model_name
            or existing.embedding_model_version != provider.model_version
            or existing.embedding_status != "READY"
        )
        if needs_reembed and searchable_text:
            embedding_vec = provider.embed_texts([searchable_text])[0]
            emb_provider = provider.provider_name
            emb_model = provider.model_name
            emb_version = provider.model_version
            emb_dim = provider.dimension
            emb_status = "READY"
    except EmbeddingError:
        embedding_vec = None
        emb_status = "FAILED"

    now = datetime.now(UTC)
    if existing is None:
        doc = CandidateSearchDocument(
            candidate_id=candidate_id,
            profile_extraction_id=latest_ext.id,
            resume_id=latest_ext.resume_id,
            weighted_skills_text=weighted_skills,
            weighted_titles_text=weighted_titles,
            weighted_details_text=weighted_details,
            searchable_text=searchable_text,
            content_hash=content_hash,
            embedding=embedding_vec,
            embedding_provider=emb_provider,
            embedding_model=emb_model,
            embedding_model_version=emb_version,
            embedding_dimension=emb_dim,
            embedding_status=emb_status,
            updated_at=now,
        )
        db.add(doc)
        db.flush()
    else:
        doc = existing
        doc.profile_extraction_id = latest_ext.id
        doc.resume_id = latest_ext.resume_id
        doc.weighted_skills_text = weighted_skills
        doc.weighted_titles_text = weighted_titles
        doc.weighted_details_text = weighted_details
        doc.searchable_text = searchable_text
        doc.content_hash = content_hash
        doc.embedding = embedding_vec
        doc.embedding_provider = emb_provider
        doc.embedding_model = emb_model
        doc.embedding_model_version = emb_version
        doc.embedding_dimension = emb_dim
        doc.embedding_status = emb_status
        doc.updated_at = now
        db.flush()

    if is_pg:
        doc.search_tsv = db.scalar(
            select(
                func.setweight(
                    func.to_tsvector(text("'english'::regconfig"), weighted_skills),
                    text("'A'::\"char\""),
                )
                .op("||")(
                    func.setweight(
                        func.to_tsvector(text("'english'::regconfig"), weighted_titles),
                        text("'B'::\"char\""),
                    )
                )
                .op("||")(
                    func.setweight(
                        func.to_tsvector(text("'english'::regconfig"), weighted_details),
                        text("'C'::\"char\""),
                    )
                )
            )
        )
    else:
        doc.search_tsv = searchable_text.lower()
