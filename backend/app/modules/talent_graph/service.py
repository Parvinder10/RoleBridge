import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.data_workspace import TalentRecord
from app.models.identity import Candidate, RoleName
from app.models.jobs import JobRequirement, JobVersion, SkillTaxonomy
from app.models.profiles import CandidateProfileEntry, CandidateSkill, ProfileExtraction
from app.models.resumes import Resume
from app.models.talent_graph import TalentGraphEdge, TalentGraphNode
from app.schemas.talent_graph import (
    GraphEdgeOut,
    GraphSyncResponse,
    RelatedSkillDiscoveryResponse,
    RelatedSkillItemOut,
    RoleFitCandidateOut,
    RoleMatchResponse,
    SkillDemandAnalyticsResponse,
    SkillDemandItemOut,
    SubjectGraphProfileOut,
)


def _norm_key(prefix: str, value: str) -> str:
    return f"{prefix}:{value.strip().lower()}"[:255]


def _upsert_node(
    db: Session,
    *,
    node_type: str,
    canonical_key: str,
    label: str,
    entity_id: uuid.UUID | None = None,
    properties: dict[str, Any] | None = None,
    cache: dict[tuple[str, str], uuid.UUID] | None = None,
) -> uuid.UUID:
    key_tuple = (node_type, canonical_key)
    if cache is not None and key_tuple in cache:
        return cache[key_tuple]

    now = datetime.now(UTC)
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    if is_pg:
        new_id = uuid.uuid4()
        stmt = (
            pg_insert(TalentGraphNode)
            .values(
                id=new_id,
                node_type=node_type,
                canonical_key=canonical_key,
                label=label[:255],
                entity_id=entity_id,
                properties_json=properties or {},
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=["node_type", "canonical_key"],
                set_={
                    "label": label[:255],
                    "entity_id": entity_id,
                    "properties_json": properties or {},
                    "updated_at": now,
                },
            )
            .returning(TalentGraphNode.id)
        )
        node_id = db.execute(stmt).scalar_one()
    else:
        existing = db.scalar(
            select(TalentGraphNode).where(
                TalentGraphNode.node_type == node_type,
                TalentGraphNode.canonical_key == canonical_key,
            )
        )
        if existing is None:
            existing = TalentGraphNode(
                id=uuid.uuid4(),
                node_type=node_type,
                canonical_key=canonical_key,
                label=label[:255],
                entity_id=entity_id,
                properties_json=properties or {},
            )
            db.add(existing)
            db.flush()
        else:
            existing.label = label[:255]
            if entity_id is not None:
                existing.entity_id = entity_id
            if properties:
                existing.properties_json = properties
            db.flush()
        node_id = existing.id

    if cache is not None:
        cache[key_tuple] = node_id
    return node_id


def _upsert_edge(
    db: Session,
    *,
    source_node_id: uuid.UUID,
    edge_type: str,
    target_node_id: uuid.UUID,
    provenance_status: str,
    source_system: str,
    source_record_id: uuid.UUID | None = None,
    confidence: float = 1.0,
    metadata: dict[str, Any] | None = None,
) -> None:
    now = datetime.now(UTC)
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    if is_pg:
        stmt = (
            pg_insert(TalentGraphEdge)
            .values(
                id=uuid.uuid4(),
                source_node_id=source_node_id,
                edge_type=edge_type,
                target_node_id=target_node_id,
                provenance_status=provenance_status,
                source_system=source_system,
                source_record_id=source_record_id,
                confidence=confidence,
                metadata_json=metadata or {},
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=["source_node_id", "edge_type", "target_node_id", "source_system"],
                set_={
                    "provenance_status": provenance_status,
                    "source_record_id": source_record_id,
                    "confidence": confidence,
                    "metadata_json": metadata or {},
                    "updated_at": now,
                },
            )
        )
        db.execute(stmt)
        return

    existing = db.scalar(
        select(TalentGraphEdge).where(
            TalentGraphEdge.source_node_id == source_node_id,
            TalentGraphEdge.edge_type == edge_type,
            TalentGraphEdge.target_node_id == target_node_id,
            TalentGraphEdge.source_system == source_system,
        )
    )
    if existing is None:
        db.add(
            TalentGraphEdge(
                id=uuid.uuid4(),
                source_node_id=source_node_id,
                edge_type=edge_type,
                target_node_id=target_node_id,
                provenance_status=provenance_status,
                source_system=source_system,
                source_record_id=source_record_id,
                confidence=confidence,
                metadata_json=metadata or {},
            )
        )
    else:
        existing.provenance_status = provenance_status
        existing.source_record_id = source_record_id
        existing.confidence = confidence
        existing.metadata_json = metadata or {}
    db.flush()


def sync_taxonomy_graph(db: Session, cache: dict[tuple[str, str], uuid.UUID]) -> int:
    rows = db.scalars(select(SkillTaxonomy)).all()
    by_id = {str(r.id): r for r in rows}
    edge_count = 0
    for row in rows:
        src_id = _upsert_node(
            db,
            node_type="skill",
            canonical_key=_norm_key("skill", row.canonical_name),
            label=row.canonical_name,
            entity_id=row.id,
            properties={"category": row.category, "source_dataset": row.source_dataset},
            cache=cache,
        )
        for rel_id in row.related_skill_ids or []:
            target_tax = by_id.get(str(rel_id))
            if target_tax is None:
                continue
            dst_id = _upsert_node(
                db,
                node_type="skill",
                canonical_key=_norm_key("skill", target_tax.canonical_name),
                label=target_tax.canonical_name,
                entity_id=target_tax.id,
                properties={"category": target_tax.category},
                cache=cache,
            )
            _upsert_edge(
                db,
                source_node_id=src_id,
                edge_type="RELATED_SKILL",
                target_node_id=dst_id,
                provenance_status="VERIFIED",
                source_system=f"{row.source_dataset}_v{row.source_version}",
                source_record_id=row.id,
                confidence=1.0,
                metadata={"relation": "taxonomy_related"},
            )
            edge_count += 1
    return edge_count


def sync_job_version_to_graph(
    db: Session,
    *,
    job_version_id: uuid.UUID,
    cache: dict[tuple[str, str], uuid.UUID] | None = None,
) -> int:
    local_cache = cache if cache is not None else {}
    jv = db.get(JobVersion, job_version_id)
    if jv is None:
        return 0
    role_node_id = _upsert_node(
        db,
        node_type="job_role",
        canonical_key=f"job_version:{jv.id}",
        label=jv.title,
        entity_id=jv.id,
        properties={
            "job_id": str(jv.job_id),
            "version": jv.version_number,
            "is_published": jv.is_published,
        },
        cache=local_cache,
    )
    reqs = db.scalars(select(JobRequirement).where(JobRequirement.job_version_id == jv.id)).all()
    edge_count = 0
    for req in reqs:
        if req.requirement_type == "skill":
            skill_id = _upsert_node(
                db,
                node_type="skill",
                canonical_key=_norm_key("skill", req.label),
                label=req.label,
                entity_id=req.skill_id,
                cache=local_cache,
            )
            edge_type = "REQUIRES_SKILL" if req.priority == "required" else "PREFERS_SKILL"
            _upsert_edge(
                db,
                source_node_id=role_node_id,
                edge_type=edge_type,
                target_node_id=skill_id,
                provenance_status="VERIFIED",
                source_system="job_version",
                source_record_id=req.id,
                confidence=1.0,
                metadata={"min_years": float(req.min_years) if req.min_years is not None else None},
            )
            edge_count += 1
        elif req.requirement_type in {"education", "certification"}:
            qual_id = _upsert_node(
                db,
                node_type="qualification"
                if req.requirement_type == "education"
                else "certification",
                canonical_key=_norm_key(req.requirement_type, req.label),
                label=req.label,
                cache=local_cache,
            )
            _upsert_edge(
                db,
                source_node_id=role_node_id,
                edge_type="REQUIRES_QUALIFICATION",
                target_node_id=qual_id,
                provenance_status="VERIFIED",
                source_system="job_version",
                source_record_id=req.id,
                confidence=1.0,
                metadata={"priority": req.priority},
            )
            edge_count += 1
    return edge_count


def sync_candidate_profile_to_graph(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    cache: dict[tuple[str, str], uuid.UUID] | None = None,
) -> int:
    local_cache = cache if cache is not None else {}
    cand = db.get(Candidate, candidate_id)
    if cand is None or cand.full_name == "[ANONYMIZED]":
        remove_subject_from_graph(db, node_type="candidate", entity_id=candidate_id)
        return 0

    latest_ext = db.scalar(
        select(ProfileExtraction)
        .join(Resume, Resume.id == ProfileExtraction.resume_id)
        .where(
            ProfileExtraction.candidate_id == candidate_id,
            ProfileExtraction.status == "COMPLETED",
            Resume.deleted_at.is_(None),
        )
        .order_by(ProfileExtraction.created_at.desc())
    )
    cand_node_id = _upsert_node(
        db,
        node_type="candidate",
        canonical_key=f"candidate:{cand.id}",
        label=cand.full_name,
        entity_id=cand.id,
        properties={"source": "candidate_profile"},
        cache=local_cache,
    )
    # Remove stale candidate edges so deletions/edits synchronize accurately
    db.execute(delete(TalentGraphEdge).where(TalentGraphEdge.source_node_id == cand_node_id))

    edge_count = 0
    skills = (
        db.scalars(
            select(CandidateSkill).where(CandidateSkill.profile_extraction_id == latest_ext.id)
        ).all()
        if latest_ext is not None
        else []
    )
    for sk in skills:
        prov = (
            "VERIFIED"
            if sk.review_status in {"CORRECTED", "CONFIRMED"}
            else ("INFERRED" if sk.evidence_type == "INFERRED" else "EXTRACTED")
        )
        sk_id = _upsert_node(
            db,
            node_type="skill",
            canonical_key=_norm_key("skill", sk.normalized_name),
            label=sk.normalized_name,
            entity_id=sk.skill_taxonomy_id,
            cache=local_cache,
        )
        _upsert_edge(
            db,
            source_node_id=cand_node_id,
            edge_type="HAS_SKILL",
            target_node_id=sk_id,
            provenance_status=prov,
            source_system="resume_extraction",
            source_record_id=sk.id,
            confidence=0.95 if prov == "VERIFIED" else 0.85,
            metadata={"original_text": sk.original_text, "resume_id": str(sk.resume_id)},
        )
        edge_count += 1

    entries = (
        db.scalars(
            select(CandidateProfileEntry).where(
                CandidateProfileEntry.profile_extraction_id == latest_ext.id
            )
        ).all()
        if latest_ext is not None
        else []
    )
    for ent in entries:
        prov = (
            "VERIFIED"
            if ent.review_status in {"CORRECTED", "CONFIRMED"}
            else ("INFERRED" if ent.evidence_type == "INFERRED" else "EXTRACTED")
        )
        label = ent.title or ent.organization or ent.source_snippet[:120]
        if ent.entry_type == "education":
            dst_id = _upsert_node(
                db,
                node_type="qualification",
                canonical_key=_norm_key("qualification", label),
                label=label,
                cache=local_cache,
            )
            _upsert_edge(
                db,
                source_node_id=cand_node_id,
                edge_type="HOLDS_QUALIFICATION",
                target_node_id=dst_id,
                provenance_status=prov,
                source_system="resume_extraction",
                source_record_id=ent.id,
                confidence=0.9 if prov == "VERIFIED" else 0.8,
                metadata={"organization": ent.organization},
            )
            edge_count += 1
        elif ent.entry_type == "certification":
            dst_id = _upsert_node(
                db,
                node_type="certification",
                canonical_key=_norm_key("certification", label),
                label=label,
                cache=local_cache,
            )
            _upsert_edge(
                db,
                source_node_id=cand_node_id,
                edge_type="HOLDS_CERTIFICATION",
                target_node_id=dst_id,
                provenance_status=prov,
                source_system="resume_extraction",
                source_record_id=ent.id,
                confidence=0.9 if prov == "VERIFIED" else 0.8,
            )
            edge_count += 1
        elif ent.entry_type == "project":
            dst_id = _upsert_node(
                db,
                node_type="project",
                canonical_key=_norm_key("project", label),
                label=label,
                cache=local_cache,
            )
            _upsert_edge(
                db,
                source_node_id=cand_node_id,
                edge_type="BUILT_PROJECT",
                target_node_id=dst_id,
                provenance_status=prov,
                source_system="resume_extraction",
                source_record_id=ent.id,
                confidence=0.85,
            )
            edge_count += 1
        elif ent.entry_type == "experience":
            if ent.organization:
                emp_id = _upsert_node(
                    db,
                    node_type="employer",
                    canonical_key=_norm_key("employer", ent.organization),
                    label=ent.organization,
                    cache=local_cache,
                )
                _upsert_edge(
                    db,
                    source_node_id=cand_node_id,
                    edge_type="WORKED_AT_EMPLOYER",
                    target_node_id=emp_id,
                    provenance_status=prov,
                    source_system="resume_extraction",
                    source_record_id=ent.id,
                    confidence=0.9 if prov == "VERIFIED" else 0.85,
                    metadata={
                        "title": ent.title,
                        "start": ent.start_date_text,
                        "end": ent.end_date_text,
                    },
                )
                edge_count += 1
            if ent.title:
                exp_id = _upsert_node(
                    db,
                    node_type="experience",
                    canonical_key=_norm_key("experience", ent.title),
                    label=ent.title,
                    cache=local_cache,
                )
                _upsert_edge(
                    db,
                    source_node_id=cand_node_id,
                    edge_type="WORKED_IN_ROLE",
                    target_node_id=exp_id,
                    provenance_status=prov,
                    source_system="resume_extraction",
                    source_record_id=ent.id,
                    confidence=0.85,
                )
                edge_count += 1

    from app.models.credentials import CandidateCredential

    creds = db.scalars(
        select(CandidateCredential).where(CandidateCredential.candidate_id == cand.id)
    ).all()
    for cred in creds:
        if cred.status in ("rejected", "expired", "unable_to_verify"):
            continue
        if cred.status == "verified":
            c_prov = "VERIFIED"
            c_conf = 0.98
        else:
            c_prov = "EXTRACTED"
            c_conf = cred.confidence if cred.confidence is not None else 0.75

        n_type = "qualification" if cred.credential_type == "education" else "certification"
        e_type = (
            "HOLDS_QUALIFICATION" if cred.credential_type == "education" else "HOLDS_CERTIFICATION"
        )
        dst_id = _upsert_node(
            db,
            node_type=n_type,
            canonical_key=_norm_key(n_type, cred.title),
            label=cred.title,
            cache=local_cache,
        )
        _upsert_edge(
            db,
            source_node_id=cand_node_id,
            edge_type=e_type,
            target_node_id=dst_id,
            provenance_status=c_prov,
            source_system="credential_verification",
            source_record_id=cred.id,
            confidence=c_conf,
            metadata={"credential_status": cred.status, "issuer": cred.issuer},
        )
        edge_count += 1
    return edge_count


def sync_talent_record_to_graph(
    db: Session,
    *,
    record: TalentRecord,
    cache: dict[tuple[str, str], uuid.UUID] | None = None,
) -> int:
    local_cache = cache if cache is not None else {}
    if record.deleted_at is not None or record.record_status == "ANONYMIZED":
        remove_subject_from_graph(db, node_type="talent_record", entity_id=record.id)
        return 0

    src_type = str((record.field_provenance_json or {}).get("source_type") or "workspace")
    prov = (
        "VERIFIED"
        if record.record_status == "ACTIVE" and src_type == "manual_workspace"
        else ("EXTRACTED" if "document" in src_type else "EXPLICITLY_PROVIDED")
    )
    source_sys = "manual_workspace" if "manual" in src_type else "bulk_import"

    rec_node_id = _upsert_node(
        db,
        node_type="talent_record",
        canonical_key=f"talent_record:{record.id}",
        label=record.full_name,
        entity_id=record.id,
        properties={
            "current_title": record.current_title,
            "employer": record.employer,
            "location": record.location,
            "years_experience": record.years_experience,
            "record_status": record.record_status,
        },
        cache=local_cache,
    )
    db.execute(delete(TalentGraphEdge).where(TalentGraphEdge.source_node_id == rec_node_id))

    edge_count = 0
    for skill in record.skills_json or []:
        s_clean = str(skill).strip()
        if not s_clean:
            continue
        sk_id = _upsert_node(
            db,
            node_type="skill",
            canonical_key=_norm_key("skill", s_clean),
            label=s_clean,
            cache=local_cache,
        )
        _upsert_edge(
            db,
            source_node_id=rec_node_id,
            edge_type="HAS_SKILL",
            target_node_id=sk_id,
            provenance_status=prov,
            source_system=source_sys,
            source_record_id=record.id,
            confidence=record.extraction_confidence,
        )
        edge_count += 1

    for qual in record.qualifications_json or []:
        q_clean = str(qual).strip()
        if not q_clean:
            continue
        q_id = _upsert_node(
            db,
            node_type="qualification",
            canonical_key=_norm_key("qualification", q_clean),
            label=q_clean,
            cache=local_cache,
        )
        _upsert_edge(
            db,
            source_node_id=rec_node_id,
            edge_type="HOLDS_QUALIFICATION",
            target_node_id=q_id,
            provenance_status=prov,
            source_system=source_sys,
            source_record_id=record.id,
            confidence=record.extraction_confidence,
        )
        edge_count += 1

    for cert in record.certifications_json or []:
        c_clean = str(cert).strip()
        if not c_clean:
            continue
        c_id = _upsert_node(
            db,
            node_type="certification",
            canonical_key=_norm_key("certification", c_clean),
            label=c_clean,
            cache=local_cache,
        )
        _upsert_edge(
            db,
            source_node_id=rec_node_id,
            edge_type="HOLDS_CERTIFICATION",
            target_node_id=c_id,
            provenance_status=prov,
            source_system=source_sys,
            source_record_id=record.id,
            confidence=record.extraction_confidence,
        )
        edge_count += 1

    for proj in record.projects_json or []:
        p_clean = str(proj).strip()
        if not p_clean:
            continue
        p_id = _upsert_node(
            db,
            node_type="project",
            canonical_key=_norm_key("project", p_clean),
            label=p_clean,
            cache=local_cache,
        )
        _upsert_edge(
            db,
            source_node_id=rec_node_id,
            edge_type="BUILT_PROJECT",
            target_node_id=p_id,
            provenance_status=prov,
            source_system=source_sys,
            source_record_id=record.id,
            confidence=record.extraction_confidence,
        )
        edge_count += 1

    if record.employer:
        emp_id = _upsert_node(
            db,
            node_type="employer",
            canonical_key=_norm_key("employer", record.employer),
            label=record.employer,
            cache=local_cache,
        )
        _upsert_edge(
            db,
            source_node_id=rec_node_id,
            edge_type="WORKED_AT_EMPLOYER",
            target_node_id=emp_id,
            provenance_status=prov,
            source_system=source_sys,
            source_record_id=record.id,
            confidence=record.extraction_confidence,
            metadata={"years_experience": record.years_experience},
        )
        edge_count += 1

    if record.current_title:
        exp_id = _upsert_node(
            db,
            node_type="experience",
            canonical_key=_norm_key("experience", record.current_title),
            label=record.current_title,
            cache=local_cache,
        )
        _upsert_edge(
            db,
            source_node_id=rec_node_id,
            edge_type="WORKED_IN_ROLE",
            target_node_id=exp_id,
            provenance_status=prov,
            source_system=source_sys,
            source_record_id=record.id,
            confidence=record.extraction_confidence,
        )
        edge_count += 1

    return edge_count


def remove_subject_from_graph(db: Session, *, node_type: str, entity_id: uuid.UUID) -> None:
    node = db.scalar(
        select(TalentGraphNode).where(
            TalentGraphNode.node_type == node_type,
            TalentGraphNode.entity_id == entity_id,
        )
    )
    if node is not None:
        db.execute(
            delete(TalentGraphEdge).where(
                (TalentGraphEdge.source_node_id == node.id)
                | (TalentGraphEdge.target_node_id == node.id)
            )
        )
        db.delete(node)
        db.flush()


def sync_full_talent_graph(
    db: Session, *, limit_records: int = 5000, tenant_key: str = "default"
) -> GraphSyncResponse:
    cache: dict[tuple[str, str], uuid.UUID] = {}
    edges_upserted = sync_taxonomy_graph(db, cache)

    jvs = db.scalars(select(JobVersion).where(JobVersion.is_published.is_(True))).all()
    for jv in jvs:
        edges_upserted += sync_job_version_to_graph(db, job_version_id=jv.id, cache=cache)

    cands = db.scalars(select(Candidate)).all()
    for cand in cands:
        edges_upserted += sync_candidate_profile_to_graph(db, candidate_id=cand.id, cache=cache)

    recs = db.scalars(
        select(TalentRecord)
        .where(
            TalentRecord.tenant_key == tenant_key,
            TalentRecord.deleted_at.is_(None),
            TalentRecord.record_status != "ANONYMIZED",
        )
        .order_by(TalentRecord.updated_at.desc())
        .limit(limit_records)
    ).all()
    for rec in recs:
        edges_upserted += sync_talent_record_to_graph(db, record=rec, cache=cache)

    db.commit()
    return GraphSyncResponse(
        nodes_upserted=len(cache),
        edges_upserted=edges_upserted,
        candidates_synced=len(cands),
        talent_records_synced=len(recs),
        jobs_synced=len(jvs),
    )


def get_subject_graph_profile(
    db: Session,
    *,
    subject_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: set[str],
    tenant_key: str = "default",
) -> SubjectGraphProfileOut:
    node = db.scalar(
        select(TalentGraphNode).where(
            TalentGraphNode.entity_id == subject_id,
            TalentGraphNode.node_type.in_(("candidate", "talent_record")),
        )
    )
    if node is not None and node.node_type == "talent_record":
        tr_check = db.get(TalentRecord, subject_id)
        if tr_check is not None and tr_check.tenant_key != tenant_key:
            node = None
    if node is None:
        cand = db.get(Candidate, subject_id)
        if cand is not None:
            sync_candidate_profile_to_graph(db, candidate_id=cand.id)
            db.commit()
        else:
            rec = db.get(TalentRecord, subject_id)
            if rec is not None and rec.tenant_key == tenant_key and rec.deleted_at is None:
                sync_talent_record_to_graph(db, record=rec)
                db.commit()
        node = db.scalar(
            select(TalentGraphNode).where(
                TalentGraphNode.entity_id == subject_id,
                TalentGraphNode.node_type.in_(("candidate", "talent_record")),
            )
        )
        if node is not None and node.node_type == "talent_record":
            tr_check = db.get(TalentRecord, subject_id)
            if tr_check is not None and tr_check.tenant_key != tenant_key:
                node = None
    if node is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "GRAPH_SUBJECT_NOT_FOUND",
            "Subject not found in Talent Graph.",
        )

    is_privileged = bool(
        roles & {RoleName.ADMIN.value, RoleName.RECRUITER.value, RoleName.REVIEWER.value}
    )
    if not is_privileged:
        if node.node_type != "candidate":
            raise AppError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Insufficient permissions.")
        cand = db.get(Candidate, subject_id)
        if cand is None or cand.user_id != user_id:
            raise AppError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Access denied.")

    rows = db.execute(
        select(TalentGraphEdge, TalentGraphNode)
        .join(TalentGraphNode, TalentGraphNode.id == TalentGraphEdge.target_node_id)
        .where(TalentGraphEdge.source_node_id == node.id)
        .order_by(TalentGraphEdge.confidence.desc())
    ).all()

    grouped: dict[str, list[GraphEdgeOut]] = defaultdict(list)
    for edge, target in rows:
        item = GraphEdgeOut(
            id=edge.id,
            edge_type=edge.edge_type,
            target_node_type=target.node_type,
            target_label=target.label,
            target_entity_id=target.entity_id,
            provenance_status=edge.provenance_status,
            source_system=edge.source_system,
            source_record_id=edge.source_record_id,
            confidence=edge.confidence,
            metadata=edge.metadata_json or {},
            updated_at=edge.updated_at,
        )
        if edge.edge_type == "HAS_SKILL":
            grouped["skills"].append(item)
        elif edge.edge_type == "HOLDS_QUALIFICATION":
            grouped["qualifications"].append(item)
        elif edge.edge_type == "WORKED_IN_ROLE":
            grouped["experience"].append(item)
        elif edge.edge_type == "WORKED_AT_EMPLOYER":
            grouped["employers"].append(item)
        elif edge.edge_type == "BUILT_PROJECT":
            grouped["projects"].append(item)
        elif edge.edge_type == "HOLDS_CERTIFICATION":
            grouped["certifications"].append(item)

    return SubjectGraphProfileOut(
        subject_id=subject_id,
        subject_type=node.node_type,
        label=node.label,
        properties=node.properties_json or {},
        skills=grouped["skills"],
        qualifications=grouped["qualifications"],
        experience=grouped["experience"],
        employers=grouped["employers"],
        projects=grouped["projects"],
        certifications=grouped["certifications"],
        total_edges=len(rows),
    )


def match_candidates_to_job_version(
    db: Session,
    *,
    job_version_id: uuid.UUID,
    min_years: float | None = None,
    qualification: str | None = None,
    provenance: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> RoleMatchResponse:
    jv = db.get(JobVersion, job_version_id)
    if jv is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "JOB_VERSION_NOT_FOUND", "Job version not found.")

    reqs = db.scalars(select(JobRequirement).where(JobRequirement.job_version_id == jv.id)).all()
    req_skills_required = [
        r for r in reqs if r.requirement_type == "skill" and r.priority == "required"
    ]
    req_skills_preferred = [
        r for r in reqs if r.requirement_type == "skill" and r.priority == "preferred"
    ]
    req_quals = [r for r in reqs if r.requirement_type in {"education", "certification"}]
    req_min_years = max(
        (
            float(r.min_years)
            for r in reqs
            if r.requirement_type == "experience" and r.min_years is not None
        ),
        default=0.0,
    )
    effective_min_years = min_years if min_years is not None else req_min_years

    # Build related-skill lookup (never silently treated as equivalent!)
    taxonomy_rows = db.scalars(select(SkillTaxonomy)).all()
    tax_by_id = {str(t.id): t.canonical_name for t in taxonomy_rows}
    related_map: dict[str, set[str]] = defaultdict(set)
    for t in taxonomy_rows:
        for rel_id in t.related_skill_ids or []:
            rel_name = tax_by_id.get(str(rel_id))
            if rel_name:
                related_map[t.canonical_name.lower()].add(rel_name)
                related_map[rel_name.lower()].add(t.canonical_name)

    subject_nodes = db.scalars(
        select(TalentGraphNode).where(TalentGraphNode.node_type.in_(("candidate", "talent_record")))
    ).all()
    subject_ids = [n.id for n in subject_nodes]

    edges_by_src: dict[uuid.UUID, list[tuple[TalentGraphEdge, TalentGraphNode]]] = defaultdict(list)
    if subject_ids:
        all_edges = db.execute(
            select(TalentGraphEdge, TalentGraphNode)
            .join(TalentGraphNode, TalentGraphNode.id == TalentGraphEdge.target_node_id)
            .where(TalentGraphEdge.source_node_id.in_(subject_ids))
        ).all()
        for e, t in all_edges:
            edges_by_src[e.source_node_id].append((e, t))

    matches: list[RoleFitCandidateOut] = []
    for node in subject_nodes:
        props = node.properties_json or {}
        yrs = props.get("years_experience")
        if effective_min_years and (yrs is None or float(yrs) < effective_min_years):
            continue

        node_edges = edges_by_src.get(node.id, [])
        if provenance:
            node_edges_filtered = [x for x in node_edges if x[0].provenance_status == provenance]
            if not node_edges_filtered:
                continue

        skills_dict: dict[str, tuple[TalentGraphEdge, TalentGraphNode]] = {}
        qual_labels: list[str] = []
        prov_counts: Counter[str] = Counter()
        employer_label: str | None = props.get("employer")
        title_label: str | None = props.get("current_title")

        for e, t in node_edges:
            prov_counts[e.provenance_status] += 1
            if e.edge_type == "HAS_SKILL":
                skills_dict[t.label.lower()] = (e, t)
            elif e.edge_type in {"HOLDS_QUALIFICATION", "HOLDS_CERTIFICATION"}:
                qual_labels.append(t.label)
            elif e.edge_type == "WORKED_AT_EMPLOYER" and not employer_label:
                employer_label = t.label
            elif e.edge_type == "WORKED_IN_ROLE" and not title_label:
                title_label = t.label

        if qualification:
            q_lower = qualification.lower()
            if not any(q_lower in ql.lower() for ql in qual_labels):
                continue

        matched_req: list[dict[str, Any]] = []
        related_hints: list[dict[str, Any]] = []
        missing_req: list[str] = []

        for r in req_skills_required:
            r_lower = r.label.lower()
            if r_lower in skills_dict:
                e, t = skills_dict[r_lower]
                matched_req.append(
                    {
                        "skill": r.label,
                        "provenance_status": e.provenance_status,
                        "confidence": e.confidence,
                    }
                )
            else:
                missing_req.append(r.label)
                rel_candidates = related_map.get(r_lower, set())
                hit_rels = [rel for rel in rel_candidates if rel.lower() in skills_dict]
                if hit_rels:
                    related_hints.append(
                        {
                            "required_skill": r.label,
                            "related_candidate_skills": sorted(hit_rels),
                            "provenance_status": "INFERRED",
                            "note": "Related skill does NOT satisfy strict requirement.",
                        }
                    )

        matched_pref = [r.label for r in req_skills_preferred if r.label.lower() in skills_dict]

        qual_met = True
        missing_quals: list[str] = []
        for rq in req_quals:
            if not any(rq.label.lower() in ql.lower() for ql in qual_labels):
                qual_met = False
                missing_quals.append(rq.label)

        req_cov = len(matched_req) / len(req_skills_required) if req_skills_required else 1.0
        pref_cov = len(matched_pref) / len(req_skills_preferred) if req_skills_preferred else 0.0
        fit_score = round(0.8 * req_cov + 0.2 * pref_cov, 4)

        if matched_req or matched_pref or not req_skills_required:
            matches.append(
                RoleFitCandidateOut(
                    subject_id=node.entity_id or node.id,
                    subject_type=node.node_type,
                    full_name=node.label,
                    current_title=title_label,
                    employer=employer_label,
                    years_experience=float(yrs) if yrs is not None else None,
                    matched_required_skills=matched_req,
                    related_skill_hints=related_hints,
                    missing_required_skills=missing_req,
                    matched_preferred_skills=matched_pref,
                    experience_match={
                        "required_min_years": req_min_years,
                        "candidate_years": float(yrs) if yrs is not None else None,
                        "satisfied": None
                        if req_min_years == 0
                        else (yrs is not None and float(yrs) >= req_min_years),
                    },
                    qualification_match={"satisfied": qual_met, "missing": missing_quals},
                    fit_score=fit_score,
                    provenance_summary=dict(prov_counts),
                    explanation=(
                        f"Matched {len(matched_req)}/{len(req_skills_required)} required skills, "
                        f"{len(matched_pref)}/{len(req_skills_preferred)} preferred skills; "
                        f"{len(missing_req)} skill gap(s)."
                    ),
                )
            )

    matches.sort(key=lambda m: (-m.fit_score, len(m.missing_required_skills), m.full_name))
    total = len(matches)
    return RoleMatchResponse(
        job_version_id=jv.id,
        job_title=jv.title,
        total_candidates_evaluated=total,
        items=matches[offset : offset + limit],
    )


def discover_related_skills(db: Session, *, skill_name: str) -> RelatedSkillDiscoveryResponse:
    sk_node = db.scalar(
        select(TalentGraphNode).where(
            TalentGraphNode.node_type == "skill",
            TalentGraphNode.canonical_key == _norm_key("skill", skill_name),
        )
    )
    items: list[RelatedSkillItemOut] = []
    seen: set[str] = {skill_name.strip().lower()}

    if sk_node is not None:
        rel_rows = db.execute(
            select(TalentGraphEdge, TalentGraphNode)
            .join(TalentGraphNode, TalentGraphNode.id == TalentGraphEdge.target_node_id)
            .where(
                TalentGraphEdge.source_node_id == sk_node.id,
                TalentGraphEdge.edge_type == "RELATED_SKILL",
            )
        ).all()
        for e, t in rel_rows:
            if t.label.lower() not in seen:
                seen.add(t.label.lower())
                items.append(
                    RelatedSkillItemOut(
                        skill_name=t.label,
                        relationship="taxonomy_related",
                        provenance_status=e.provenance_status,
                        co_occurrence_count=0,
                    )
                )

        # Also find co-occurring skills across candidates & talent records
        holders = db.scalars(
            select(TalentGraphEdge.source_node_id).where(
                TalentGraphEdge.target_node_id == sk_node.id,
                TalentGraphEdge.edge_type == "HAS_SKILL",
            )
        ).all()
        if holders:
            co_rows = db.execute(
                select(TalentGraphNode.label)
                .join(TalentGraphEdge, TalentGraphNode.id == TalentGraphEdge.target_node_id)
                .where(
                    TalentGraphEdge.source_node_id.in_(holders),
                    TalentGraphEdge.edge_type == "HAS_SKILL",
                )
            ).all()
            co_counts = Counter(row[0] for row in co_rows if row[0].lower() not in seen)
            for label, cnt in co_counts.most_common(10):
                items.append(
                    RelatedSkillItemOut(
                        skill_name=label,
                        relationship="co_occurring",
                        provenance_status="INFERRED",
                        co_occurrence_count=cnt,
                    )
                )

    return RelatedSkillDiscoveryResponse(skill_name=skill_name, related_skills=items)


def compute_skill_demand_analytics(db: Session) -> SkillDemandAnalyticsResponse:
    rows = db.execute(
        select(TalentGraphEdge.edge_type, TalentGraphEdge.provenance_status, TalentGraphNode.label)
        .join(TalentGraphNode, TalentGraphNode.id == TalentGraphEdge.target_node_id)
        .where(
            TalentGraphNode.node_type.in_(("skill", "employer")),
            TalentGraphEdge.edge_type.in_(
                ("REQUIRES_SKILL", "PREFERS_SKILL", "HAS_SKILL", "WORKED_AT_EMPLOYER")
            ),
        )
    ).all()

    req_demand: Counter[str] = Counter()
    pref_demand: Counter[str] = Counter()
    verified_supply: Counter[str] = Counter()
    extracted_supply: Counter[str] = Counter()
    employer_counts: Counter[str] = Counter()

    for edge_type, prov, label in rows:
        if edge_type == "REQUIRES_SKILL":
            req_demand[label] += 1
        elif edge_type == "PREFERS_SKILL":
            pref_demand[label] += 1
        elif edge_type == "HAS_SKILL":
            if prov in {"VERIFIED", "EXPLICITLY_PROVIDED"}:
                verified_supply[label] += 1
            else:
                extracted_supply[label] += 1
        elif edge_type == "WORKED_AT_EMPLOYER":
            employer_counts[label] += 1

    all_skills = sorted(
        set(req_demand.keys())
        | set(pref_demand.keys())
        | set(verified_supply.keys())
        | set(extracted_supply.keys())
    )
    items = []
    for sk in all_skills:
        rd = req_demand[sk]
        pd = pref_demand[sk]
        vs = verified_supply[sk]
        es = extracted_supply[sk]
        tot = vs + es
        items.append(
            SkillDemandItemOut(
                skill_name=sk,
                required_demand_count=rd,
                preferred_demand_count=pd,
                verified_or_explicit_supply=vs,
                extracted_supply=es,
                total_supply=tot,
                supply_gap=max(0, rd - tot),
            )
        )
    items.sort(key=lambda x: (-x.required_demand_count, -x.total_supply, x.skill_name))

    top_employers = [
        {"employer": emp, "talent_count": cnt} for emp, cnt in employer_counts.most_common(10)
    ]
    return SkillDemandAnalyticsResponse(items=items, top_employers=top_employers)
