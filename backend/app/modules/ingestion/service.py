import csv
import io
import json
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import UploadFile, status
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import sanitize_spreadsheet_cell
from app.core.storage import (
    LocalPrivateStorage,
    StorageBackend,
    StorageError,
    create_private_storage,
)
from app.models.data_workspace import DataImport, DataImportRow, EtlPipelineRun, TalentRecord
from app.models.search import CandidateSearchDocument
from app.models.talent_graph import TalentGraphEdge, TalentGraphNode
from app.modules.audit.service import record_audit_event
from app.modules.background_jobs.service import enqueue_job
from app.modules.ingestion.etl import build_skill_alias_lookup, normalize_and_validate_record
from app.modules.ingestion.parsers import (
    ALLOWED_INGESTION_FORMATS,
    IngestionParseError,
    inspect_dataset_file,
    iter_dataset_rows,
    stream_and_validate_dataset_upload,
)
from app.modules.talent_graph.service import sync_talent_record_to_graph
from app.schemas.ingestion import (
    DataImportOut,
    DataImportRowOut,
    EtlAnalyticsOut,
    ImportConfigIn,
    ImportPreviewResponse,
    ImportValidationSummary,
)


def get_import_storage() -> StorageBackend:
    return create_private_storage(
        kind="imports",
        local_root=get_settings().data_import_storage_root,
        allowed_extensions=ALLOWED_INGESTION_FORMATS,
    )


@contextmanager
def _open_import_file(
    storage: StorageBackend, storage_key: str, file_format: str
) -> Iterator[Path]:
    if isinstance(storage, LocalPrivateStorage):
        yield storage.resolve_path(storage_key)
        return
    raw = storage.read_bytes(storage_key)
    with tempfile.NamedTemporaryFile(delete=False, suffix=f".{file_format}") as tmp:
        tmp.write(raw)
        tmp_path = Path(tmp.name)
    try:
        yield tmp_path
    finally:
        tmp_path.unlink(missing_ok=True)


def _to_import_out(imp: DataImport) -> DataImportOut:
    dur_ms: int | None = None
    if imp.started_at and imp.completed_at:
        s = imp.started_at if imp.started_at.tzinfo else imp.started_at.replace(tzinfo=UTC)
        c = imp.completed_at if imp.completed_at.tzinfo else imp.completed_at.replace(tzinfo=UTC)
        dur_ms = max(0, int((c - s).total_seconds() * 1000))
    return DataImportOut(
        id=imp.id,
        initiated_by=imp.initiated_by,
        original_filename=imp.original_filename,
        file_format=imp.file_format,
        file_size_bytes=imp.file_size_bytes,
        sha256_checksum=imp.sha256_checksum,
        detected_encoding=imp.detected_encoding,
        sheet_name=imp.sheet_name,
        available_sheets=list(imp.available_sheets_json or []),
        headers=list(imp.headers_json or []),
        mapping=dict(imp.mapping_json or {}),
        config=dict(imp.config_json or {}),
        status=imp.status,
        total_rows=imp.total_rows,
        processed_rows=imp.processed_rows,
        succeeded_rows=imp.succeeded_rows,
        inserted_rows=imp.inserted_rows,
        updated_rows=imp.updated_rows,
        failed_rows=imp.failed_rows,
        skipped_rows=imp.skipped_rows,
        duplicate_rows=imp.duplicate_rows,
        error_summary=imp.error_summary,
        background_job_id=imp.background_job_id,
        processing_duration_ms=dur_ms,
        started_at=imp.started_at,
        completed_at=imp.completed_at,
        cancelled_at=imp.cancelled_at,
        created_at=imp.created_at,
    )


async def upload_and_preview_import(
    db: Session,
    *,
    user_id: uuid.UUID,
    actor_role: str,
    file: UploadFile,
    storage: StorageBackend,
    tenant_key: str = "default",
) -> ImportPreviewResponse:
    settings = get_settings()
    try:
        validated = await stream_and_validate_dataset_upload(
            file, max_bytes=settings.data_import_max_bytes
        )
    except IngestionParseError:
        raise

    storage_key = f"{uuid.uuid4()}.{validated.file_format}"
    try:
        storage.save_from_temp(validated.temp_path, storage_key)
    except StorageError as exc:
        validated.temp_path.unlink(missing_ok=True)
        raise AppError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "IMPORT_STORAGE_FAILED",
            "Failed to persist uploaded dataset to private storage.",
        ) from exc

    try:
        with _open_import_file(storage, storage_key, validated.file_format) as stored_path:
            meta = inspect_dataset_file(stored_path, fmt=validated.file_format)
    except Exception:
        storage.delete(storage_key)
        raise

    if meta["estimated_total_rows"] > settings.data_import_max_rows:
        storage.delete(storage_key)
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "ROW_LIMIT_EXCEEDED",
            f"Dataset contains {meta['estimated_total_rows']} rows, exceeding limit of "
            f"{settings.data_import_max_rows}.",
        )

    imp = DataImport(
        id=uuid.uuid4(),
        initiated_by=user_id,
        tenant_key=tenant_key,
        original_filename=validated.original_filename,
        file_format=validated.file_format,
        file_size_bytes=validated.file_size_bytes,
        sha256_checksum=validated.sha256_checksum,
        storage_key=storage_key,
        detected_encoding=meta["detected_encoding"],
        sheet_name=meta["sheet_name"],
        available_sheets_json=meta["available_sheets"],
        headers_json=meta["headers"],
        preview_rows_json=meta["preview_rows"],
        mapping_json=meta["suggested_mapping"],
        config_json={},
        status="PREVIEWED",
        total_rows=meta["estimated_total_rows"],
    )
    db.add(imp)
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="DATA_IMPORT_PREVIEWED",
        entity_type="data_import",
        entity_id=imp.id,
        metadata={
            "filename": imp.original_filename,
            "file_format": imp.file_format,
            "estimated_rows": imp.total_rows,
        },
    )
    db.commit()
    db.refresh(imp)

    return ImportPreviewResponse(
        id=imp.id,
        original_filename=imp.original_filename,
        file_format=imp.file_format,
        file_size_bytes=imp.file_size_bytes,
        detected_encoding=imp.detected_encoding,
        sheet_name=imp.sheet_name,
        available_sheets=list(imp.available_sheets_json or []),
        headers=list(imp.headers_json or []),
        suggested_mapping=dict(imp.mapping_json or {}),
        preview_rows=list(imp.preview_rows_json or []),
        estimated_total_rows=imp.total_rows,
        status=imp.status,
    )


def select_import_sheet(
    db: Session,
    *,
    import_id: uuid.UUID,
    sheet_name: str,
    storage: StorageBackend,
    tenant_key: str = "default",
) -> ImportPreviewResponse:
    imp = db.get(DataImport, import_id)
    if imp is None or imp.tenant_key != tenant_key or not imp.storage_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")

    with _open_import_file(storage, imp.storage_key, imp.file_format) as stored_path:
        meta = inspect_dataset_file(stored_path, fmt=imp.file_format, sheet_name=sheet_name)
    imp.sheet_name = meta["sheet_name"]
    imp.headers_json = meta["headers"]
    imp.preview_rows_json = meta["preview_rows"]
    imp.mapping_json = meta["suggested_mapping"]
    imp.total_rows = meta["estimated_total_rows"]
    db.commit()
    db.refresh(imp)
    return ImportPreviewResponse(
        id=imp.id,
        original_filename=imp.original_filename,
        file_format=imp.file_format,
        file_size_bytes=imp.file_size_bytes,
        detected_encoding=imp.detected_encoding,
        sheet_name=imp.sheet_name,
        available_sheets=list(imp.available_sheets_json or []),
        headers=list(imp.headers_json or []),
        suggested_mapping=dict(imp.mapping_json or {}),
        preview_rows=list(imp.preview_rows_json or []),
        estimated_total_rows=imp.total_rows,
        status=imp.status,
    )


def validate_import_dataset(
    db: Session,
    *,
    import_id: uuid.UUID,
    config: ImportConfigIn,
    storage: StorageBackend,
    sample_limit: int = 500,
    tenant_key: str = "default",
) -> ImportValidationSummary:
    imp = db.get(DataImport, import_id)
    if imp is None or imp.tenant_key != tenant_key or not imp.storage_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")

    mapping = config.mapping or dict(imp.mapping_json or {})
    missing_req: list[str] = []
    mapped_targets = set(mapping.values())
    if "full_name" not in mapped_targets and "full_name" not in (imp.headers_json or []):
        missing_req.append("full_name")

    alias_lookup = build_skill_alias_lookup(db)

    from app.modules.integrations.contracts import (
        resolve_contract_fields,
        validate_record_against_fields,
    )

    _, contract_fields = resolve_contract_fields(
        db,
        entity_type="candidate",
        version=config.contract_version,
        schema_overrides=config.schema_overrides,
        tenant_key=imp.tenant_key,
    )

    seen_keys: set[str] = set()
    valid_count = 0
    invalid_count = 0
    dup_count = 0
    checked = 0
    sample_errors: list[dict[str, Any]] = []

    with _open_import_file(storage, imp.storage_key, imp.file_format) as stored_path:
        for row_num, raw_row, parse_err in iter_dataset_rows(
            stored_path,
            fmt=imp.file_format,
            encoding=imp.detected_encoding,
            sheet_name=config.sheet_name or imp.sheet_name,
        ):
            checked += 1
            if parse_err or raw_row is None:
                invalid_count += 1
                if len(sample_errors) < 20:
                    sample_errors.append(
                        {"row_number": row_num, "errors": [{"message": parse_err}]}
                    )
            else:
                etled = normalize_and_validate_record(
                    raw_row,
                    mapping=mapping,
                    alias_lookup=alias_lookup,
                    source_type="bulk_import_validation",
                )
                if not etled.errors:
                    contract_view = {
                        **etled.payload,
                        "skills": etled.payload.get("skills_json"),
                    }
                    c_issues = validate_record_against_fields(
                        contract_view, fields_spec=contract_fields, row_index=row_num
                    )
                    for ci in c_issues:
                        etled.errors.append(
                            {"field": ci.field, "code": ci.code, "message": ci.message}
                        )
                if etled.errors:
                    invalid_count += 1
                    if len(sample_errors) < 20:
                        sample_errors.append({"row_number": row_num, "errors": etled.errors})
                else:
                    ukey_val = etled.payload.get(config.unique_key)
                    if ukey_val:
                        sval = str(ukey_val).lower()
                        if sval in seen_keys:
                            dup_count += 1
                        seen_keys.add(sval)
                    valid_count += 1
            if checked >= sample_limit:
                break

    err_ratio = (invalid_count / checked) if checked > 0 else 1.0
    can_proceed = (not missing_req) and (
        config.on_invalid == "skip"
        and err_ratio <= config.critical_error_ratio
        or invalid_count == 0
    )

    return ImportValidationSummary(
        import_id=imp.id,
        total_checked=checked,
        valid_rows=valid_count,
        invalid_rows=invalid_count,
        duplicate_rows=dup_count,
        missing_required_fields=missing_req,
        sample_errors=sample_errors,
        can_proceed=can_proceed,
    )


def _flush_import_batch(
    db: Session,
    *,
    imp: DataImport,
    valid_batch: list[tuple[int, dict[str, Any], bool, bool]],
    error_rows_batch: list[dict[str, Any]],
    unique_key: str,
    import_mode: str,
    actor_id: uuid.UUID | None,
    sync_graph_ids: list[uuid.UUID],
) -> tuple[int, int, int, int, int, int, int]:
    """Commit one chunk safely using Core bulk SQL operations. Returns counters delta."""
    inserted = 0
    updated = 0
    skipped = 0
    dups = 0
    incomplete_cnt = 0
    contradict_cnt = 0
    now = datetime.now(UTC)

    # Fetch existing matching rows in a single batch query
    existing_map: dict[str, tuple[uuid.UUID, int]] = {}
    if valid_batch:
        keys = [
            str(item[1][unique_key]) for item in valid_batch if item[1].get(unique_key) is not None
        ]
        if keys:
            col = TalentRecord.external_key if unique_key == "external_key" else TalentRecord.email
            rows = db.execute(
                select(col, TalentRecord.id, TalentRecord.version).where(
                    TalentRecord.tenant_key == imp.tenant_key,
                    TalentRecord.deleted_at.is_(None),
                    col.in_(keys),
                )
            ).all()
            for k_val, rid, ver in rows:
                if k_val is not None:
                    existing_map[str(k_val).lower()] = (rid, int(ver))

    to_insert: list[dict[str, Any]] = []
    to_update: list[dict[str, Any]] = []

    for row_num, payload, is_inc, is_contra in valid_batch:
        if is_inc:
            incomplete_cnt += 1
        if is_contra:
            contradict_cnt += 1

        ukey_val = payload.get(unique_key)
        match = existing_map.get(str(ukey_val).lower()) if ukey_val else None

        if match is not None:
            rid, cur_ver = match
            if import_mode == "insert_only":
                skipped += 1
                dups += 1
                error_rows_batch.append(
                    {
                        "id": uuid.uuid4(),
                        "import_id": imp.id,
                        "row_number": row_num,
                        "etl_stage": "NORMALIZED",
                        "outcome": "DUPLICATE",
                        "raw_payload_json": payload["raw_data_json"],
                        "normalized_payload_json": {
                            k: (v.isoformat() if hasattr(v, "isoformat") else v)
                            for k, v in payload.items()
                            if k != "raw_data_json"
                        },
                        "errors_json": [
                            {
                                "code": "DUPLICATE_EXISTING_RECORD",
                                "message": f"Matched existing record by {unique_key}.",
                            }
                        ],
                        "created_at": now,
                    }
                )
                continue
            update_dict = {
                "id": rid,
                **payload,
                "source_import_id": imp.id,
                "source_row_number": row_num,
                "updated_by": actor_id,
                "updated_at": now,
                "version": cur_ver + 1,
            }
            to_update.append(update_dict)
            updated += 1
            sync_graph_ids.append(rid)
        else:
            if import_mode == "update_only":
                skipped += 1
                error_rows_batch.append(
                    {
                        "id": uuid.uuid4(),
                        "import_id": imp.id,
                        "row_number": row_num,
                        "etl_stage": "VALIDATED",
                        "outcome": "SKIPPED",
                        "raw_payload_json": payload["raw_data_json"],
                        "normalized_payload_json": None,
                        "errors_json": [
                            {
                                "code": "NO_EXISTING_RECORD_TO_UPDATE",
                                "message": "No matching record found for update_only mode.",
                            }
                        ],
                        "created_at": now,
                    }
                )
                continue
            new_id = uuid.uuid4()
            insert_dict = {
                "id": new_id,
                "tenant_key": imp.tenant_key,
                "source_import_id": imp.id,
                "source_row_number": row_num,
                "created_by": actor_id,
                "updated_by": actor_id,
                "version": 1,
                "created_at": now,
                "updated_at": now,
                **payload,
            }
            to_insert.append(insert_dict)
            inserted += 1
            if ukey_val:
                existing_map[str(ukey_val).lower()] = (new_id, 1)
            sync_graph_ids.append(new_id)

    if to_insert:
        db.execute(insert(TalentRecord.__table__), to_insert)
    if to_update:
        db.bulk_update_mappings(TalentRecord.__mapper__, to_update)
    if error_rows_batch:
        db.execute(insert(DataImportRow.__table__), error_rows_batch)

    return (
        inserted,
        updated,
        skipped,
        dups,
        incomplete_cnt,
        contradict_cnt,
        len(to_insert) + len(to_update),
    )


def execute_import_job(
    db: Session,
    *,
    import_id: uuid.UUID,
    storage: StorageBackend | None = None,
) -> DataImportOut:
    imp = db.get(DataImport, import_id)
    if imp is None or not imp.storage_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")

    if imp.status == "CANCELLED":
        return _to_import_out(imp)

    store = storage or get_import_storage()

    cfg = dict(imp.config_json or {})
    mapping = dict(imp.mapping_json or {})
    import_mode = str(cfg.get("import_mode") or "upsert")
    unique_key = str(cfg.get("unique_key") or "external_key")
    on_invalid = str(cfg.get("on_invalid") or "skip")
    batch_size = int(cfg.get("batch_size") or get_settings().data_import_batch_size)
    critical_ratio = float(cfg.get("critical_error_ratio") or 0.5)
    sync_graph = bool(cfg.get("sync_talent_graph", True))
    contract_ver_req = cfg.get("contract_version")
    schema_overrides = cfg.get("schema_overrides")

    from app.modules.integrations.contracts import (
        resolve_contract_fields,
        validate_record_against_fields,
    )

    resolved_contract_ver, contract_fields = resolve_contract_fields(
        db,
        entity_type="candidate",
        version=int(contract_ver_req) if contract_ver_req is not None else None,
        schema_overrides=schema_overrides if isinstance(schema_overrides, dict) else None,
        tenant_key=imp.tenant_key,
    )

    mapped_targets = set(mapping.values())
    if "full_name" not in mapped_targets and "full_name" not in (imp.headers_json or []):
        imp.status = "FAILED"
        imp.error_summary = "Required column mapping for 'full_name' is missing."
        imp.completed_at = datetime.now(UTC)
        db.commit()
        return _to_import_out(imp)

    t0 = time.perf_counter()
    imp.status = "RUNNING"
    imp.started_at = datetime.now(UTC)
    imp.processed_rows = 0
    imp.succeeded_rows = 0
    imp.inserted_rows = 0
    imp.updated_rows = 0
    imp.failed_rows = 0
    imp.skipped_rows = 0
    imp.duplicate_rows = 0
    db.commit()

    alias_lookup = build_skill_alias_lookup(db)
    seen_in_file: set[str] = set()
    valid_batch: list[tuple[int, dict[str, Any], bool, bool]] = []
    err_batch: list[dict[str, Any]] = []
    sync_graph_ids: list[uuid.UUID] = []

    raw_cnt = 0
    val_cnt = 0
    norm_cnt = 0
    inc_cnt = 0
    contra_cnt = 0
    failed_cnt = 0
    skipped_cnt = 0
    dup_cnt = 0
    ins_cnt = 0
    upd_cnt = 0
    cancelled = False
    critical_aborted = False

    def _commit_chunk() -> None:
        nonlocal ins_cnt, upd_cnt, skipped_cnt, dup_cnt, inc_cnt, contra_cnt, norm_cnt
        d_ins, d_upd, d_skip, d_dup, d_inc, d_contra, d_norm = _flush_import_batch(
            db,
            imp=imp,
            valid_batch=valid_batch,
            error_rows_batch=err_batch,
            unique_key=unique_key,
            import_mode=import_mode,
            actor_id=imp.initiated_by,
            sync_graph_ids=sync_graph_ids,
        )
        ins_cnt += d_ins
        upd_cnt += d_upd
        skipped_cnt += d_skip
        dup_cnt += d_dup
        inc_cnt += d_inc
        contra_cnt += d_contra
        norm_cnt += d_norm

        imp.processed_rows = raw_cnt
        imp.inserted_rows = ins_cnt
        imp.updated_rows = upd_cnt
        imp.succeeded_rows = ins_cnt + upd_cnt
        imp.failed_rows = failed_cnt
        imp.skipped_rows = skipped_cnt
        imp.duplicate_rows = dup_cnt
        db.commit()
        valid_batch.clear()
        err_batch.clear()

    max_rows = get_settings().data_import_max_rows
    now_ts = datetime.now(UTC)

    with _open_import_file(store, imp.storage_key, imp.file_format) as stored_path:
        for row_num, raw_row, parse_err in iter_dataset_rows(
            stored_path,
            fmt=imp.file_format,
            encoding=imp.detected_encoding,
            sheet_name=imp.sheet_name,
        ):
            if row_num > max_rows:
                break
            raw_cnt += 1

            if parse_err or raw_row is None:
                failed_cnt += 1
                err_batch.append(
                    {
                        "id": uuid.uuid4(),
                        "import_id": imp.id,
                        "row_number": row_num,
                        "etl_stage": "RAW",
                        "outcome": "FAILED",
                        "raw_payload_json": {"raw_error": parse_err or "Unparseable row"},
                        "normalized_payload_json": None,
                        "errors_json": [
                            {"code": "PARSE_ERROR", "message": parse_err or "Invalid row."}
                        ],
                        "created_at": now_ts,
                    }
                )
                if on_invalid == "fail_import":
                    critical_aborted = True
                    break
            else:
                etled = normalize_and_validate_record(
                    raw_row,
                    mapping=mapping,
                    alias_lookup=alias_lookup,
                    source_type="bulk_import",
                    actor_id=str(imp.initiated_by) if imp.initiated_by else None,
                    import_id=str(imp.id),
                    row_number=row_num,
                )
                if not etled.errors:
                    contract_view = {
                        **etled.payload,
                        "skills": etled.payload.get("skills_json"),
                    }
                    c_issues = validate_record_against_fields(
                        contract_view, fields_spec=contract_fields, row_index=row_num
                    )
                    for ci in c_issues:
                        etled.errors.append(
                            {"field": ci.field, "code": ci.code, "message": ci.message}
                        )
                if etled.errors:
                    failed_cnt += 1
                    err_batch.append(
                        {
                            "id": uuid.uuid4(),
                            "import_id": imp.id,
                            "row_number": row_num,
                            "etl_stage": "VALIDATED",
                            "outcome": "FAILED",
                            "raw_payload_json": etled.payload["raw_data_json"],
                            "normalized_payload_json": None,
                            "errors_json": etled.errors,
                            "created_at": now_ts,
                        }
                    )
                    if on_invalid == "fail_import":
                        critical_aborted = True
                        break
                else:
                    val_cnt += 1
                    ukey_val = etled.payload.get(unique_key)
                    if ukey_val:
                        s_key = str(ukey_val).lower()
                        if s_key in seen_in_file:
                            dup_cnt += 1
                            skipped_cnt += 1
                            err_batch.append(
                                {
                                    "id": uuid.uuid4(),
                                    "import_id": imp.id,
                                    "row_number": row_num,
                                    "etl_stage": "VALIDATED",
                                    "outcome": "DUPLICATE",
                                    "raw_payload_json": etled.payload["raw_data_json"],
                                    "normalized_payload_json": None,
                                    "errors_json": [
                                        {
                                            "code": "DUPLICATE_IN_FILE",
                                            "message": (
                                                f"Duplicate {unique_key} within uploaded file."
                                            ),
                                        }
                                    ],
                                    "created_at": now_ts,
                                }
                            )
                            continue
                        seen_in_file.add(s_key)

                    valid_batch.append(
                        (row_num, etled.payload, etled.is_incomplete, etled.is_contradictory)
                    )

            if (len(valid_batch) + len(err_batch)) >= batch_size:
                _commit_chunk()
                # Check cooperative cancellation between committed batches
                cur_status = db.scalar(
                    select(DataImport.status)
                    .where(DataImport.id == imp.id)
                    .execution_options(populate_existing=True)
                )
                if cur_status == "CANCELLED":
                    cancelled = True
                    break

    if (valid_batch or err_batch) and not cancelled and not critical_aborted:
        _commit_chunk()

    imp.total_rows = max(imp.total_rows, raw_cnt)
    imp.processed_rows = raw_cnt
    imp.failed_rows = failed_cnt
    imp.skipped_rows = skipped_cnt
    imp.duplicate_rows = dup_cnt
    imp.completed_at = datetime.now(UTC)

    if cancelled:
        imp.status = "CANCELLED"
        imp.cancelled_at = imp.cancelled_at or datetime.now(UTC)
    elif critical_aborted or (raw_cnt > 0 and (failed_cnt / raw_cnt) > critical_ratio):
        imp.status = "FAILED"
        imp.error_summary = (
            f"Import aborted or exceeded critical failure threshold "
            f"({failed_cnt}/{raw_cnt} failed)."
        )
    elif failed_cnt > 0:
        imp.status = "COMPLETED_WITH_ERRORS"
    else:
        imp.status = "COMPLETED"

    graph_edges_synced = 0
    if sync_graph and sync_graph_ids and not cancelled:
        if len(sync_graph_ids) <= 2500:
            cache: dict[tuple[str, str], uuid.UUID] = {}
            recs = db.scalars(select(TalentRecord).where(TalentRecord.id.in_(sync_graph_ids))).all()
            for r in recs:
                graph_edges_synced += sync_talent_record_to_graph(db, record=r, cache=cache)
        else:
            enqueue_job(
                db,
                job_type="talent_graph.sync_full",
                idempotency_key=f"tg_sync:{imp.id}",
                payload={"limit_records": len(sync_graph_ids), "tenant_key": imp.tenant_key},
            )

    duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
    from app.modules.integrations.service import record_lineage_event

    record_lineage_event(
        db,
        tenant_key=imp.tenant_key,
        source_type="data_import",
        source_id=str(imp.id),
        transformation_stage="NORMALIZED",
        target_type="etl_pipeline_run",
        target_id=str(imp.id),
        contract_entity="candidate",
        contract_version=resolved_contract_ver,
        status_val="FAILED" if imp.status == "FAILED" else "SUCCEEDED",
        metadata={
            "raw_count": raw_cnt,
            "validated_count": val_cnt,
            "normalized_count": norm_cnt,
            "failed_rows": failed_cnt,
            "duplicate_count": dup_cnt,
            "graph_edges_synced": graph_edges_synced,
            "schema_overrides_applied": bool(schema_overrides),
        },
    )
    db.add(
        EtlPipelineRun(
            id=uuid.uuid4(),
            trigger_type="bulk_import",
            source_import_id=imp.id,
            status=imp.status,
            raw_count=raw_cnt,
            validated_count=val_cnt,
            normalized_count=norm_cnt,
            duplicate_count=dup_cnt,
            incomplete_count=inc_cnt,
            contradictory_count=contra_cnt,
            graph_edges_synced=graph_edges_synced,
            search_docs_synced=0,
            duration_ms=duration_ms,
        )
    )
    if imp.initiated_by:
        record_audit_event(
            db,
            actor_id=imp.initiated_by,
            actor_role="SYSTEM",
            action="DATA_IMPORT_FINISHED",
            entity_type="data_import",
            entity_id=imp.id,
            metadata={
                "status": imp.status,
                "inserted": imp.inserted_rows,
                "updated": imp.updated_rows,
                "failed": imp.failed_rows,
                "duration_ms": duration_ms,
            },
        )
    db.commit()
    db.refresh(imp)
    return _to_import_out(imp)


def queue_import_execution(
    db: Session,
    *,
    import_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    config: ImportConfigIn,
    storage: StorageBackend,
    tenant_key: str = "default",
) -> DataImportOut:
    imp = db.get(DataImport, import_id)
    if imp is None or imp.tenant_key != tenant_key or not imp.storage_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")

    if config.mapping:
        imp.mapping_json = config.mapping
    if config.sheet_name:
        imp.sheet_name = config.sheet_name
    imp.config_json = config.model_dump(exclude={"mapping", "sheet_name"})
    imp.status = "QUEUED"

    job = enqueue_job(
        db,
        job_type="data.import_execute",
        idempotency_key=f"data_import:{imp.id}",
        payload={"import_id": str(imp.id)},
        max_attempts=1 if config.run_immediately else 3,
    )
    owned_inline_lease = False
    if config.run_immediately:
        if job.status == "RUNNING" and job.locked_by != "inline-exec":
            raise AppError(
                status.HTTP_409_CONFLICT,
                "IMPORT_ALREADY_RUNNING",
                "A background worker is already executing this import.",
            )
        if job.status == "PENDING":
            now_inline = datetime.now(UTC)
            job.status = "RUNNING"
            job.attempts += 1
            job.locked_by = "inline-exec"
            job.started_at = job.started_at or now_inline
            job.lease_expires_at = now_inline + timedelta(
                seconds=get_settings().worker_lease_seconds
            )
            owned_inline_lease = True
        elif job.locked_by == "inline-exec":
            owned_inline_lease = True

    imp.background_job_id = job.id
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="DATA_IMPORT_QUEUED",
        entity_type="data_import",
        entity_id=imp.id,
        metadata={"job_id": str(job.id), "import_mode": config.import_mode},
    )
    db.commit()

    if config.run_immediately:
        from app.modules.background_jobs.service import mark_job_failed, mark_job_succeeded

        try:
            res = execute_import_job(db, import_id=imp.id, storage=storage)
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

    db.refresh(imp)
    return _to_import_out(imp)


def cancel_import(
    db: Session,
    *,
    import_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    tenant_key: str = "default",
) -> DataImportOut:
    imp = db.get(DataImport, import_id)
    if imp is None or imp.tenant_key != tenant_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")
    if imp.status in {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED"}:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "IMPORT_ALREADY_FINISHED",
            "Completed or failed imports cannot be cancelled.",
        )
    imp.status = "CANCELLED"
    imp.cancelled_at = datetime.now(UTC)
    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="DATA_IMPORT_CANCELLED",
        entity_type="data_import",
        entity_id=imp.id,
    )
    db.commit()
    db.refresh(imp)
    return _to_import_out(imp)


def retry_failed_import_rows(
    db: Session,
    *,
    import_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_role: str,
    tenant_key: str = "default",
) -> DataImportOut:
    imp = db.get(DataImport, import_id)
    if imp is None or imp.tenant_key != tenant_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")

    failed_rows = db.scalars(
        select(DataImportRow).where(
            DataImportRow.import_id == imp.id,
            DataImportRow.outcome == "FAILED",
        )
    ).all()
    alias_lookup = build_skill_alias_lookup(db)
    mapping = dict(imp.mapping_json or {})
    cfg = dict(imp.config_json or {})
    unique_key = str(cfg.get("unique_key") or "external_key")
    import_mode = str(cfg.get("import_mode") or "upsert")

    recovered = 0
    sync_ids: list[uuid.UUID] = []
    valid_batch: list[tuple[int, dict[str, Any], bool, bool]] = []
    still_failed_ids: set[uuid.UUID] = set()

    for row in failed_rows:
        etled = normalize_and_validate_record(
            row.raw_payload_json or {},
            mapping=mapping,
            alias_lookup=alias_lookup,
            source_type="bulk_import_retry",
            actor_id=str(user_id),
            import_id=str(imp.id),
            row_number=row.row_number,
        )
        if etled.errors:
            row.errors_json = etled.errors
            still_failed_ids.add(row.id)
        else:
            valid_batch.append(
                (row.row_number, etled.payload, etled.is_incomplete, etled.is_contradictory)
            )
            row.outcome = "RETRIED_SUCCEEDED"
            row.retried_at = datetime.now(UTC)
            recovered += 1

    if valid_batch:
        d_ins, d_upd, _, _, _, _, _ = _flush_import_batch(
            db,
            imp=imp,
            valid_batch=valid_batch,
            error_rows_batch=[],
            unique_key=unique_key,
            import_mode=import_mode,
            actor_id=user_id,
            sync_graph_ids=sync_ids,
        )
        imp.inserted_rows += d_ins
        imp.updated_rows += d_upd
        imp.succeeded_rows += d_ins + d_upd
        imp.failed_rows = max(0, imp.failed_rows - recovered)
        if imp.failed_rows == 0:
            imp.status = "COMPLETED"

    record_audit_event(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="DATA_IMPORT_RETRY_FAILED_ROWS",
        entity_type="data_import",
        entity_id=imp.id,
        metadata={"recovered": recovered, "remaining_failed": len(still_failed_ids)},
    )
    db.commit()
    db.refresh(imp)
    return _to_import_out(imp)


def list_imports(
    db: Session, *, limit: int = 50, offset: int = 0, tenant_key: str = "default"
) -> list[DataImportOut]:
    rows = db.scalars(
        select(DataImport)
        .where(DataImport.tenant_key == tenant_key)
        .order_by(DataImport.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return [_to_import_out(r) for r in rows]


def get_import_detail(
    db: Session, *, import_id: uuid.UUID, tenant_key: str = "default"
) -> DataImportOut:
    imp = db.get(DataImport, import_id)
    if imp is None or imp.tenant_key != tenant_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")
    return _to_import_out(imp)


def list_import_rows(
    db: Session,
    *,
    import_id: uuid.UUID,
    outcome: str | None = None,
    limit: int = 50,
    offset: int = 0,
    tenant_key: str = "default",
) -> list[DataImportRowOut]:
    imp = db.get(DataImport, import_id)
    if imp is None or imp.tenant_key != tenant_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")
    stmt = (
        select(DataImportRow)
        .where(DataImportRow.import_id == import_id)
        .order_by(DataImportRow.row_number.asc())
        .offset(offset)
        .limit(limit)
    )
    if outcome:
        stmt = stmt.where(DataImportRow.outcome == outcome)
    rows = db.scalars(stmt).all()
    return [
        DataImportRowOut(
            id=r.id,
            import_id=r.import_id,
            row_number=r.row_number,
            etl_stage=r.etl_stage,
            outcome=r.outcome,
            raw_payload=dict(r.raw_payload_json or {}),
            normalized_payload=r.normalized_payload_json,
            errors=list(r.errors_json or []),
            retried_at=r.retried_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


def build_rejection_report(
    db: Session, *, import_id: uuid.UUID, fmt: str = "csv", tenant_key: str = "default"
) -> tuple[bytes, str, str]:
    imp = db.get(DataImport, import_id)
    if imp is None or imp.tenant_key != tenant_key:
        raise AppError(status.HTTP_404_NOT_FOUND, "IMPORT_NOT_FOUND", "Import record not found.")
    rows = db.scalars(
        select(DataImportRow)
        .where(DataImportRow.import_id == import_id)
        .order_by(DataImportRow.row_number.asc())
    ).all()
    if fmt == "jsonl":
        lines = [
            json.dumps(
                {
                    "row_number": r.row_number,
                    "outcome": r.outcome,
                    "etl_stage": r.etl_stage,
                    "errors": r.errors_json,
                    "raw_payload": r.raw_payload_json,
                }
            )
            for r in rows
        ]
        return (
            ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8"),
            "application/x-ndjson",
            f"rejection_{import_id}.jsonl",
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["row_number", "outcome", "etl_stage", "errors", "raw_payload"])
    for r in rows:
        writer.writerow(
            [
                sanitize_spreadsheet_cell(r.row_number),
                sanitize_spreadsheet_cell(r.outcome),
                sanitize_spreadsheet_cell(r.etl_stage),
                sanitize_spreadsheet_cell(json.dumps(r.errors_json)),
                sanitize_spreadsheet_cell(json.dumps(r.raw_payload_json)),
            ]
        )
    return buf.getvalue().encode("utf-8"), "text/csv", f"rejection_{import_id}.csv"


def get_etl_analytics(db: Session, *, tenant_key: str = "default") -> EtlAnalyticsOut:
    total_imports = int(
        db.scalar(select(func.count(DataImport.id)).where(DataImport.tenant_key == tenant_key)) or 0
    )
    completed_imports = int(
        db.scalar(
            select(func.count(DataImport.id)).where(
                DataImport.tenant_key == tenant_key,
                DataImport.status.in_(("COMPLETED", "COMPLETED_WITH_ERRORS")),
            )
        )
        or 0
    )
    failed_imports = int(
        db.scalar(
            select(func.count(DataImport.id)).where(
                DataImport.tenant_key == tenant_key, DataImport.status == "FAILED"
            )
        )
        or 0
    )
    cancelled_imports = int(
        db.scalar(
            select(func.count(DataImport.id)).where(
                DataImport.tenant_key == tenant_key, DataImport.status == "CANCELLED"
            )
        )
        or 0
    )
    total_dups = int(
        db.scalar(
            select(func.coalesce(func.sum(DataImport.duplicate_rows), 0)).where(
                DataImport.tenant_key == tenant_key
            )
        )
        or 0
    )

    total_recs = int(
        db.scalar(
            select(func.count(TalentRecord.id)).where(
                TalentRecord.tenant_key == tenant_key, TalentRecord.deleted_at.is_(None)
            )
        )
        or 0
    )
    active_recs = int(
        db.scalar(
            select(func.count(TalentRecord.id)).where(
                TalentRecord.tenant_key == tenant_key,
                TalentRecord.deleted_at.is_(None),
                TalentRecord.record_status == "ACTIVE",
            )
        )
        or 0
    )
    inc_recs = int(
        db.scalar(
            select(func.count(TalentRecord.id)).where(
                TalentRecord.tenant_key == tenant_key,
                TalentRecord.deleted_at.is_(None),
                TalentRecord.record_status == "INCOMPLETE",
            )
        )
        or 0
    )
    rev_recs = int(
        db.scalar(
            select(func.count(TalentRecord.id)).where(
                TalentRecord.tenant_key == tenant_key,
                TalentRecord.deleted_at.is_(None),
                TalentRecord.record_status == "NEEDS_REVIEW",
            )
        )
        or 0
    )
    avg_comp = float(
        db.scalar(
            select(func.coalesce(func.avg(TalentRecord.completeness_score), 0.0)).where(
                TalentRecord.tenant_key == tenant_key, TalentRecord.deleted_at.is_(None)
            )
        )
        or 0.0
    )
    avg_conf = float(
        db.scalar(
            select(func.coalesce(func.avg(TalentRecord.extraction_confidence), 0.0)).where(
                TalentRecord.tenant_key == tenant_key, TalentRecord.deleted_at.is_(None)
            )
        )
        or 0.0
    )
    avg_dur = float(
        db.scalar(select(func.coalesce(func.avg(EtlPipelineRun.duration_ms), 0.0))) or 0.0
    )

    tg_nodes = int(db.scalar(select(func.count(TalentGraphNode.id))) or 0)
    tg_edges = int(db.scalar(select(func.count(TalentGraphEdge.id))) or 0)
    search_docs = int(db.scalar(select(func.count(CandidateSearchDocument.id))) or 0)

    recent = db.scalars(
        select(EtlPipelineRun).order_by(EtlPipelineRun.created_at.desc()).limit(10)
    ).all()
    return EtlAnalyticsOut(
        total_imports=total_imports,
        completed_imports=completed_imports,
        failed_imports=failed_imports,
        cancelled_imports=cancelled_imports,
        total_talent_records=total_recs,
        active_records=active_recs,
        incomplete_records=inc_recs,
        needs_review_records=rev_recs,
        avg_completeness_score=round(avg_comp, 3),
        avg_extraction_confidence=round(avg_conf, 3),
        total_duplicate_rows_seen=total_dups,
        avg_import_duration_ms=round(avg_dur, 2),
        talent_graph_nodes=tg_nodes,
        talent_graph_edges=tg_edges,
        search_documents_count=search_docs,
        recent_runs=[
            {
                "id": str(r.id),
                "trigger_type": r.trigger_type,
                "status": r.status,
                "raw_count": r.raw_count,
                "validated_count": r.validated_count,
                "normalized_count": r.normalized_count,
                "duplicate_count": r.duplicate_count,
                "incomplete_count": r.incomplete_count,
                "contradictory_count": r.contradictory_count,
                "graph_edges_synced": r.graph_edges_synced,
                "duration_ms": r.duration_ms,
                "created_at": r.created_at.isoformat(),
            }
            for r in recent
        ],
    )
