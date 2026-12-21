import csv
import io
import json
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import openpyxl
from fastapi import status
from sqlalchemy import asc, desc, func, or_, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import sanitize_spreadsheet_cell
from app.core.storage import StorageBackend, StorageError, create_private_storage
from app.models.data_workspace import DataExport, TalentRecord
from app.models.identity import RoleName
from app.modules.audit.service import record_audit_event
from app.modules.background_jobs.service import enqueue_job
from app.modules.ingestion.etl import build_skill_alias_lookup, normalize_and_validate_record
from app.modules.search.indexer import sync_candidate_search_document
from app.modules.talent_graph.service import (
    remove_subject_from_graph,
    sync_candidate_profile_to_graph,
    sync_talent_record_to_graph,
)
from app.schemas.workspace import (
    BulkDeleteIn,
    BulkUpdateIn,
    DataExportOut,
    ExportRequestIn,
    PasteRowsIn,
    TalentRecordCreateIn,
    TalentRecordOut,
    TalentRecordPageOut,
    TalentRecordUpdateIn,
)

ALLOWED_EXPORT_FORMATS = frozenset({"csv", "xlsx", "json", "jsonl"})
_SORTABLE_COLUMNS = {
    "created_at": TalentRecord.created_at,
    "updated_at": TalentRecord.updated_at,
    "full_name": TalentRecord.full_name,
    "email": TalentRecord.email,
    "current_title": TalentRecord.current_title,
    "employer": TalentRecord.employer,
    "location": TalentRecord.location,
    "years_experience": TalentRecord.years_experience,
    "record_status": TalentRecord.record_status,
    "completeness_score": TalentRecord.completeness_score,
    "version": TalentRecord.version,
}


def get_export_storage() -> StorageBackend:
    return create_private_storage(
        kind="exports",
        local_root=get_settings().data_export_storage_root,
        allowed_extensions=ALLOWED_EXPORT_FORMATS,
    )


def _to_record_out(rec: TalentRecord) -> TalentRecordOut:
    return TalentRecordOut(
        id=rec.id,
        external_key=rec.external_key,
        candidate_id=rec.candidate_id,
        source_import_id=rec.source_import_id,
        full_name=rec.full_name,
        email=rec.email,
        current_title=rec.current_title,
        employer=rec.employer,
        location=rec.location,
        years_experience=rec.years_experience,
        skills=list(rec.skills_json or []),
        qualifications=list(rec.qualifications_json or []),
        certifications=list(rec.certifications_json or []),
        projects=list(rec.projects_json or []),
        availability_date=rec.availability_date,
        record_status=rec.record_status,
        etl_stage=rec.etl_stage,
        extraction_confidence=rec.extraction_confidence,
        completeness_score=rec.completeness_score,
        data_quality_flags=list(rec.data_quality_flags_json or []),
        field_provenance=dict(rec.field_provenance_json or {}),
        version=rec.version,
        created_by=rec.created_by,
        updated_by=rec.updated_by,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


def _to_export_out(exp: DataExport) -> DataExportOut:
    return DataExportOut(
        id=exp.id,
        export_format=exp.export_format,
        status=exp.status,
        row_count=exp.row_count,
        file_size_bytes=exp.file_size_bytes,
        include_sensitive=exp.include_sensitive,
        background_job_id=exp.background_job_id,
        error_message=exp.error_message,
        created_at=exp.created_at,
        completed_at=exp.completed_at,
    )


def _apply_workspace_filters(
    stmt,
    *,
    is_pg: bool,
    tenant_key: str = "default",
    search: str | None = None,
    record_status: str | None = None,
    location: str | None = None,
    employer: str | None = None,
    skill: str | None = None,
    min_years: float | None = None,
    max_years: float | None = None,
    selected_ids: list[uuid.UUID] | None = None,
):
    stmt = stmt.where(TalentRecord.tenant_key == tenant_key, TalentRecord.deleted_at.is_(None))
    if selected_ids:
        stmt = stmt.where(TalentRecord.id.in_(selected_ids))
    if record_status:
        stmt = stmt.where(TalentRecord.record_status == record_status)
    if location:
        stmt = stmt.where(TalentRecord.location.ilike(f"%{location.strip()}%"))
    if employer:
        stmt = stmt.where(TalentRecord.employer.ilike(f"%{employer.strip()}%"))
    if min_years is not None:
        stmt = stmt.where(TalentRecord.years_experience >= min_years)
    if max_years is not None:
        stmt = stmt.where(TalentRecord.years_experience <= max_years)
    if skill:
        sk_clean = skill.strip()
        if is_pg:
            stmt = stmt.where(TalentRecord.skills_json.contains([sk_clean]))
        else:
            stmt = stmt.where(
                func.lower(func.cast(TalentRecord.skills_json, TalentRecord.full_name.type)).like(
                    f"%{sk_clean.lower()}%"
                )
            )
    if search and search.strip():
        q = search.strip()
        if is_pg:
            stmt = stmt.where(
                text(
                    "to_tsvector('english', coalesce(full_name,'') || ' ' || "
                    "coalesce(email,'') || ' ' || coalesce(current_title,'') || ' ' || "
                    "coalesce(employer,'') || ' ' || coalesce(location,'')) "
                    "@@ plainto_tsquery('english', :q)"
                ).bindparams(q=q)
            )
        else:
            pat = f"%{q}%"
            stmt = stmt.where(
                or_(
                    TalentRecord.full_name.ilike(pat),
                    TalentRecord.email.ilike(pat),
                    TalentRecord.current_title.ilike(pat),
                    TalentRecord.employer.ilike(pat),
                    TalentRecord.location.ilike(pat),
                )
            )
    return stmt


def list_workspace_records(
    db: Session,
    *,
    limit: int = 50,
    offset: int = 0,
    search: str | None = None,
    record_status: str | None = None,
    location: str | None = None,
    employer: str | None = None,
    skill: str | None = None,
    min_years: float | None = None,
    max_years: float | None = None,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    tenant_key: str = "default",
) -> TalentRecordPageOut:
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    count_stmt = _apply_workspace_filters(
        select(func.count(TalentRecord.id)),
        is_pg=is_pg,
        tenant_key=tenant_key,
        search=search,
        record_status=record_status,
        location=location,
        employer=employer,
        skill=skill,
        min_years=min_years,
        max_years=max_years,
    )
    total = int(db.scalar(count_stmt) or 0)

    col = _SORTABLE_COLUMNS.get(sort_by, TalentRecord.created_at)
    order_expr = asc(col) if sort_dir == "asc" else desc(col)

    items_stmt = _apply_workspace_filters(
        select(TalentRecord),
        is_pg=is_pg,
        tenant_key=tenant_key,
        search=search,
        record_status=record_status,
        location=location,
        employer=employer,
        skill=skill,
        min_years=min_years,
        max_years=max_years,
    )
    rows = db.scalars(
        items_stmt.order_by(order_expr, TalentRecord.id.desc()).offset(offset).limit(limit)
    ).all()

    return TalentRecordPageOut(
        items=[_to_record_out(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(rows)) < total,
    )


def create_workspace_record(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    payload: TalentRecordCreateIn,
    tenant_key: str = "default",
) -> TalentRecordOut:
    alias_lookup = build_skill_alias_lookup(db)
    etled = normalize_and_validate_record(
        payload.model_dump(),
        mapping={},
        alias_lookup=alias_lookup,
        source_type="manual_workspace",
        actor_id=str(user_id),
    )
    if etled.errors:
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "RECORD_VALIDATION_FAILED",
            "; ".join(e["message"] for e in etled.errors),
        )

    ext_key = etled.payload.get("external_key")
    if ext_key:
        dup = db.scalar(
            select(TalentRecord.id).where(
                TalentRecord.tenant_key == tenant_key,
                TalentRecord.external_key == ext_key,
                TalentRecord.deleted_at.is_(None),
            )
        )
        if dup is not None:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "DUPLICATE_EXTERNAL_KEY",
                f"Record with external_key '{ext_key}' already exists.",
            )

    rec = TalentRecord(
        id=uuid.uuid4(),
        tenant_key=tenant_key,
        created_by=user_id,
        updated_by=user_id,
        version=1,
        **etled.payload,
    )
    db.add(rec)
    db.flush()
    sync_talent_record_to_graph(db, record=rec)
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="WORKSPACE_RECORD_CREATED",
        entity_type="talent_record",
        entity_id=rec.id,
        metadata={"full_name": rec.full_name, "external_key": rec.external_key},
    )
    db.commit()
    db.refresh(rec)
    return _to_record_out(rec)


def update_workspace_record(
    db: Session,
    *,
    record_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    payload: TalentRecordUpdateIn,
    tenant_key: str = "default",
) -> TalentRecordOut:
    rec = db.scalar(
        select(TalentRecord).where(
            TalentRecord.id == record_id,
            TalentRecord.tenant_key == tenant_key,
            TalentRecord.deleted_at.is_(None),
        )
    )
    if rec is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "RECORD_NOT_FOUND", "Talent record not found.")

    if rec.version != payload.expected_version:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "CONCURRENT_EDIT_CONFLICT",
            f"Record was modified by another user (expected v{payload.expected_version}, "
            f"current v{rec.version}). Reload before saving.",
        )

    merged = {
        "external_key": rec.external_key,
        "full_name": rec.full_name,
        "email": rec.email,
        "current_title": rec.current_title,
        "employer": rec.employer,
        "location": rec.location,
        "years_experience": rec.years_experience,
        "skills": list(rec.skills_json or []),
        "qualifications": list(rec.qualifications_json or []),
        "certifications": list(rec.certifications_json or []),
        "projects": list(rec.projects_json or []),
        "availability_date": rec.availability_date,
        "record_status": rec.record_status,
    }
    updates = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    for k, v in updates.items():
        merged[k] = v

    alias_lookup = build_skill_alias_lookup(db)
    etled = normalize_and_validate_record(
        merged,
        mapping={},
        alias_lookup=alias_lookup,
        source_type="manual_workspace",
        actor_id=str(user_id),
    )
    if etled.errors:
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "RECORD_VALIDATION_FAILED",
            "; ".join(e["message"] for e in etled.errors),
        )

    new_ext = etled.payload.get("external_key")
    if new_ext and new_ext != rec.external_key:
        dup = db.scalar(
            select(TalentRecord.id).where(
                TalentRecord.tenant_key == rec.tenant_key,
                TalentRecord.external_key == new_ext,
                TalentRecord.deleted_at.is_(None),
                TalentRecord.id != rec.id,
            )
        )
        if dup is not None:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "DUPLICATE_EXTERNAL_KEY",
                f"Record with external_key '{new_ext}' already exists.",
            )

    for k, v in etled.payload.items():
        setattr(rec, k, v)
    rec.version += 1
    rec.updated_by = user_id
    rec.updated_at = datetime.now(UTC)

    db.flush()
    sync_talent_record_to_graph(db, record=rec)
    if rec.candidate_id is not None:
        sync_candidate_profile_to_graph(db, candidate_id=rec.candidate_id)
        sync_candidate_search_document(db, candidate_id=rec.candidate_id)

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="WORKSPACE_RECORD_UPDATED",
        entity_type="talent_record",
        entity_id=rec.id,
        metadata={"changed_fields": sorted(updates.keys()), "new_version": rec.version},
    )
    db.commit()
    db.refresh(rec)
    return _to_record_out(rec)


def bulk_update_workspace_records(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    payload: BulkUpdateIn,
    tenant_key: str = "default",
) -> dict[str, Any]:
    alias_lookup = build_skill_alias_lookup(db)
    updated_count = 0
    errors: list[dict[str, Any]] = []

    try:
        # 1. Explicit optimistic batch cell edits (inline grid multi-cell edits)
        if payload.batch_edits:
            ids = [item.id for item in payload.batch_edits]
            recs = {
                r.id: r
                for r in db.scalars(
                    select(TalentRecord).where(
                        TalentRecord.id.in_(ids),
                        TalentRecord.tenant_key == tenant_key,
                        TalentRecord.deleted_at.is_(None),
                    )
                ).all()
            }
            for item in payload.batch_edits:
                rec = recs.get(item.id)
                if rec is None:
                    raise AppError(
                        status.HTTP_404_NOT_FOUND,
                        "RECORD_NOT_FOUND",
                        f"Record {item.id} not found.",
                    )
                if rec.version != item.expected_version:
                    raise AppError(
                        status.HTTP_409_CONFLICT,
                        "CONCURRENT_EDIT_CONFLICT",
                        f"Version conflict on record {rec.id}: expected {item.expected_version}, "
                        f"got {rec.version}.",
                    )
                merged = {
                    "external_key": rec.external_key,
                    "full_name": rec.full_name,
                    "email": rec.email,
                    "current_title": rec.current_title,
                    "employer": rec.employer,
                    "location": rec.location,
                    "years_experience": rec.years_experience,
                    "skills": list(rec.skills_json or []),
                    "qualifications": list(rec.qualifications_json or []),
                    "certifications": list(rec.certifications_json or []),
                    "projects": list(rec.projects_json or []),
                    "availability_date": rec.availability_date,
                    "record_status": rec.record_status,
                }
                merged.update(item.changes)
                etled = normalize_and_validate_record(
                    merged,
                    mapping={},
                    alias_lookup=alias_lookup,
                    source_type="manual_workspace",
                    actor_id=str(user_id),
                )
                if etled.errors:
                    errors.append({"record_id": str(rec.id), "errors": etled.errors})
                    continue
                for k, v in etled.payload.items():
                    setattr(rec, k, v)
                rec.version += 1
                rec.updated_by = user_id
                rec.updated_at = datetime.now(UTC)
                sync_talent_record_to_graph(db, record=rec)
                updated_count += 1

            if errors:
                db.rollback()
                raise AppError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "BULK_VALIDATION_FAILED",
                    json.dumps(errors[:10]),
                )

        # 2. Apply column value updates or find/replace across selected record_ids
        if payload.record_ids and (payload.updates or payload.find_replace):
            recs = db.scalars(
                select(TalentRecord).where(
                    TalentRecord.id.in_(payload.record_ids),
                    TalentRecord.tenant_key == tenant_key,
                    TalentRecord.deleted_at.is_(None),
                )
            ).all()
            for rec in recs:
                merged = {
                    "external_key": rec.external_key,
                    "full_name": rec.full_name,
                    "email": rec.email,
                    "current_title": rec.current_title,
                    "employer": rec.employer,
                    "location": rec.location,
                    "years_experience": rec.years_experience,
                    "skills": list(rec.skills_json or []),
                    "qualifications": list(rec.qualifications_json or []),
                    "certifications": list(rec.certifications_json or []),
                    "projects": list(rec.projects_json or []),
                    "availability_date": rec.availability_date,
                    "record_status": rec.record_status,
                }
                for k, v in payload.updates.items():
                    merged[k] = v
                if payload.find_replace:
                    fr = payload.find_replace
                    cur = str(merged.get(fr.field) or "")
                    merged[fr.field] = cur.replace(fr.find_text, fr.replace_text)

                etled = normalize_and_validate_record(
                    merged,
                    mapping={},
                    alias_lookup=alias_lookup,
                    source_type="manual_workspace_bulk",
                    actor_id=str(user_id),
                )
                if etled.errors:
                    db.rollback()
                    raise AppError(
                        status.HTTP_422_UNPROCESSABLE_CONTENT,
                        "BULK_VALIDATION_FAILED",
                        f"Validation failed on record {rec.id}: {etled.errors[0]['message']}",
                    )
                for k, v in etled.payload.items():
                    setattr(rec, k, v)
                rec.version += 1
                rec.updated_by = user_id
                rec.updated_at = datetime.now(UTC)
                sync_talent_record_to_graph(db, record=rec)
                updated_count += 1

        record_audit_event(
            db,
            actor_id=user_id,
            actor_role=actor_role,
            action="WORKSPACE_BULK_UPDATED",
            entity_type="talent_record",
            entity_id="bulk",
            metadata={"updated_count": updated_count},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {"updated_count": updated_count}


def paste_workspace_rows(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    payload: PasteRowsIn,
    tenant_key: str = "default",
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    if payload.format == "json":
        parsed = json.loads(payload.raw_tsv_or_json)
        if not isinstance(parsed, list):
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "INVALID_PASTE_JSON",
                "JSON paste must be a list of objects.",
            )
        rows = [r for r in parsed if isinstance(r, dict)]
    else:
        delimiter = "\t" if payload.format == "tsv" else ","
        reader = csv.DictReader(io.StringIO(payload.raw_tsv_or_json.strip()), delimiter=delimiter)
        rows = [dict(r) for r in reader]

    if not rows:
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "EMPTY_PASTE",
            "No valid rows found in pasted text.",
        )

    alias_lookup = build_skill_alias_lookup(db)
    created: list[TalentRecord] = []
    for idx, raw in enumerate(rows, start=1):
        etled = normalize_and_validate_record(
            raw,
            mapping={},
            alias_lookup=alias_lookup,
            source_type="manual_workspace_paste",
            actor_id=str(user_id),
            row_number=idx,
        )
        if etled.errors:
            db.rollback()
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "PASTE_VALIDATION_FAILED",
                f"Row {idx} invalid: {etled.errors[0]['message']}",
            )
        rec = TalentRecord(
            id=uuid.uuid4(),
            tenant_key=tenant_key,
            created_by=user_id,
            updated_by=user_id,
            version=1,
            **etled.payload,
        )
        db.add(rec)
        created.append(rec)

    db.flush()
    cache: dict[tuple[str, str], uuid.UUID] = {}
    for rec in created:
        sync_talent_record_to_graph(db, record=rec, cache=cache)

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="WORKSPACE_ROWS_PASTED",
        entity_type="talent_record",
        entity_id="paste",
        metadata={"inserted_count": len(created)},
    )
    db.commit()
    return {"inserted_count": len(created), "ids": [str(r.id) for r in created]}


def bulk_delete_workspace_records(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    payload: BulkDeleteIn,
    tenant_key: str = "default",
) -> dict[str, Any]:
    recs = db.scalars(
        select(TalentRecord).where(
            TalentRecord.id.in_(payload.record_ids),
            TalentRecord.tenant_key == tenant_key,
            TalentRecord.deleted_at.is_(None),
        )
    ).all()
    if not payload.confirm:
        return {"affected_count": len(recs), "confirmed": False}

    now = datetime.now(UTC)
    for rec in recs:
        rec.deleted_at = now
        rec.record_status = "ARCHIVED"
        rec.updated_by = user_id
        rec.version += 1
        remove_subject_from_graph(db, node_type="talent_record", entity_id=rec.id)

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="WORKSPACE_BULK_DELETED",
        entity_type="talent_record",
        entity_id="bulk",
        metadata={"deleted_count": len(recs)},
    )
    db.commit()
    return {"affected_count": len(recs), "confirmed": True}


def execute_export_job(
    db: Session,
    *,
    export_id: uuid.UUID,
    storage: StorageBackend | None = None,
) -> DataExportOut:
    exp = db.get(DataExport, export_id)
    if exp is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "EXPORT_NOT_FOUND", "Export job not found.")

    store = storage or get_export_storage()
    exp.status = "RUNNING"
    db.commit()

    f = dict(exp.filters_json or {})
    selected_ids = [uuid.UUID(x) for x in f.get("selected_ids", [])]
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"

    stmt = _apply_workspace_filters(
        select(TalentRecord),
        is_pg=is_pg,
        tenant_key=exp.tenant_key,
        search=f.get("search"),
        record_status=f.get("record_status"),
        location=f.get("location"),
        employer=f.get("employer"),
        skill=f.get("skill"),
        min_years=f.get("min_years"),
        selected_ids=selected_ids or None,
    ).order_by(TalentRecord.created_at.desc())

    storage_key = f"{uuid.uuid4()}.{exp.export_format}"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=f".{exp.export_format}")
    tmp_path = Path(tmp.name)
    tmp.close()

    headers = [
        "id",
        "external_key",
        "full_name",
        "current_title",
        "employer",
        "location",
        "years_experience",
        "skills",
        "qualifications",
        "certifications",
        "projects",
        "availability_date",
        "record_status",
        "completeness_score",
    ]
    if exp.include_sensitive:
        headers.insert(3, "email")
        headers.append("extraction_confidence")

    def _row_dict(r: TalentRecord) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": str(r.id),
            "external_key": r.external_key or "",
            "full_name": r.full_name,
            "current_title": r.current_title or "",
            "employer": r.employer or "",
            "location": r.location or "",
            "years_experience": r.years_experience if r.years_experience is not None else "",
            "skills": "; ".join(r.skills_json or []),
            "qualifications": "; ".join(r.qualifications_json or []),
            "certifications": "; ".join(r.certifications_json or []),
            "projects": "; ".join(r.projects_json or []),
            "availability_date": r.availability_date.isoformat() if r.availability_date else "",
            "record_status": r.record_status,
            "completeness_score": r.completeness_score,
        }
        if exp.include_sensitive:
            d["email"] = r.email or ""
            d["extraction_confidence"] = r.extraction_confidence
        return d

    def _spreadsheet_row_dict(r: TalentRecord) -> dict[str, Any]:
        return {k: sanitize_spreadsheet_cell(v) for k, v in _row_dict(r).items()}

    row_count = 0
    try:
        if exp.export_format == "csv":
            with tmp_path.open("w", encoding="utf-8", newline="") as fp:
                writer = csv.DictWriter(fp, fieldnames=headers)
                writer.writeheader()
                for rec in db.scalars(stmt).yield_per(2000):
                    writer.writerow(_spreadsheet_row_dict(rec))
                    row_count += 1
        elif exp.export_format == "jsonl":
            with tmp_path.open("w", encoding="utf-8") as fp:
                for rec in db.scalars(stmt).yield_per(2000):
                    fp.write(json.dumps(_row_dict(rec)) + "\n")
                    row_count += 1
        elif exp.export_format == "json":
            with tmp_path.open("w", encoding="utf-8") as fp:
                fp.write("[")
                first = True
                for rec in db.scalars(stmt).yield_per(2000):
                    if not first:
                        fp.write(",\n")
                    fp.write(json.dumps(_row_dict(rec)))
                    first = False
                    row_count += 1
                fp.write("]")
        elif exp.export_format == "xlsx":
            wb = openpyxl.Workbook(write_only=True)
            ws = wb.create_sheet(title="RoleBridge_Export")
            ws.append(headers)
            for rec in db.scalars(stmt).yield_per(2000):
                d = _spreadsheet_row_dict(rec)
                ws.append([d[h] for h in headers])
                row_count += 1
            wb.save(tmp_path)

        size_bytes = tmp_path.stat().st_size
        store.save_from_temp(tmp_path, storage_key)
        exp.storage_key = storage_key
        exp.row_count = row_count
        exp.file_size_bytes = size_bytes
        exp.status = "COMPLETED"
        exp.completed_at = datetime.now(UTC)
        db.commit()
    except StorageError as exc:
        tmp_path.unlink(missing_ok=True)
        exp.storage_key = None
        exp.status = "FAILED"
        exp.error_message = "Private storage persistence failed."
        exp.completed_at = datetime.now(UTC)
        db.commit()
        raise AppError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "EXPORT_STORAGE_FAILED",
            "Failed to persist export file to private storage.",
        ) from exc
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        exp.storage_key = None
        exp.status = "FAILED"
        exp.error_message = f"{type(exc).__name__}: {exc}"[:500]
        exp.completed_at = datetime.now(UTC)
        db.commit()
        raise

    db.refresh(exp)
    return _to_export_out(exp)


def queue_export(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    payload: ExportRequestIn,
    storage: StorageBackend,
    tenant_key: str = "default",
) -> DataExportOut:
    # Restrict sensitive-field export (emails/confidence) strictly to ADMIN or RECRUITER
    if (
        payload.include_sensitive
        and RoleName.ADMIN.value not in roles
        and RoleName.RECRUITER.value not in roles
    ):
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "SENSITIVE_EXPORT_FORBIDDEN",
            "Only RECRUITER or ADMIN roles may include sensitive fields in exports.",
        )

    exp = DataExport(
        id=uuid.uuid4(),
        requested_by=user_id,
        tenant_key=tenant_key,
        export_format=payload.export_format,
        filters_json={
            "selected_ids": [str(x) for x in payload.selected_ids],
            "search": payload.search,
            "record_status": payload.record_status,
            "location": payload.location,
            "employer": payload.employer,
            "skill": payload.skill,
            "min_years": payload.min_years,
        },
        include_sensitive=payload.include_sensitive,
        status="QUEUED",
    )
    db.add(exp)
    db.flush()

    job = enqueue_job(
        db,
        job_type="data.export_execute",
        idempotency_key=f"data_export:{exp.id}",
        payload={"export_id": str(exp.id)},
        max_attempts=1 if payload.run_immediately else 3,
    )
    owned_inline_lease = False
    if payload.run_immediately and job.status == "PENDING":
        now_inline = datetime.now(UTC)
        job.status = "RUNNING"
        job.attempts += 1
        job.locked_by = "inline-exec"
        job.started_at = job.started_at or now_inline
        job.lease_expires_at = now_inline + timedelta(seconds=get_settings().worker_lease_seconds)
        owned_inline_lease = True

    exp.background_job_id = job.id
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="WORKSPACE_EXPORT_QUEUED",
        entity_type="data_export",
        entity_id=exp.id,
        metadata={"format": exp.export_format, "include_sensitive": exp.include_sensitive},
    )
    db.commit()

    if payload.run_immediately:
        from app.modules.background_jobs.service import mark_job_failed, mark_job_succeeded

        try:
            res = execute_export_job(db, export_id=exp.id, storage=storage)
        except Exception as exc:
            if owned_inline_lease:
                mark_job_failed(
                    db,
                    job_id=job.id,
                    worker_id="inline-exec",
                    error_message=f"{type(exc).__name__}: {exc}",
                )
            raise
        if owned_inline_lease:
            mark_job_succeeded(db, job_id=job.id, worker_id="inline-exec")
        return res

    db.refresh(exp)
    return _to_export_out(exp)


def download_export_bytes(
    db: Session,
    *,
    export_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
    storage: StorageBackend,
    tenant_key: str = "default",
) -> tuple[bytes, str, str]:
    exp = db.get(DataExport, export_id)
    if (
        exp is None
        or exp.tenant_key != tenant_key
        or exp.status != "COMPLETED"
        or not exp.storage_key
    ):
        raise AppError(
            status.HTTP_404_NOT_FOUND, "EXPORT_NOT_READY", "Completed export file not found."
        )
    if RoleName.ADMIN.value not in roles and exp.requested_by != user_id:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "You do not have permission to download this export.",
        )

    try:
        raw = storage.read_bytes(exp.storage_key)
    except StorageError as exc:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "EXPORT_UNAVAILABLE",
            "Export file could not be retrieved from private storage.",
        ) from exc
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="WORKSPACE_EXPORT_DOWNLOADED",
        entity_type="data_export",
        entity_id=exp.id,
        metadata={"format": exp.export_format, "row_count": exp.row_count},
    )
    db.commit()
    media = {
        "csv": "text/csv",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "json": "application/json",
        "jsonl": "application/x-ndjson",
    }.get(exp.export_format, "application/octet-stream")
    return raw, media, f"rolebridge_export_{exp.id}.{exp.export_format}"
