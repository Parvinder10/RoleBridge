import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.network import validate_external_http_url
from app.models.data_workspace import DataImport, TalentRecord
from app.models.integrations import (
    DataLineageEvent,
    IntegrationConnection,
    WebhookDelivery,
)
from app.modules.audit.service import record_audit_event
from app.modules.ingestion.etl import normalize_skills_list
from app.modules.integrations.adapters import IntegrationAdapterError, ResilientHttpAdapter
from app.modules.integrations.contracts import validate_records_against_contract
from app.schemas.integrations import (
    DataLineageEventOut,
    IntegrationConnectionIn,
    IntegrationConnectionOut,
    WebhookDeliveryOut,
)


def record_lineage_event(
    db: Session,
    *,
    tenant_key: str = "default",
    source_type: str,
    source_id: str,
    source_row_ref: str | None = None,
    transformation_stage: str,
    target_type: str,
    target_id: str,
    contract_entity: str | None = None,
    contract_version: int | None = None,
    status_val: str = "SUCCEEDED",
    metadata: dict[str, Any] | None = None,
) -> DataLineageEvent:
    ev = DataLineageEvent(
        id=uuid.uuid4(),
        tenant_key=tenant_key,
        source_type=source_type,
        source_id=source_id,
        source_row_ref=source_row_ref,
        transformation_stage=transformation_stage,
        target_type=target_type,
        target_id=target_id,
        contract_entity=contract_entity,
        contract_version=contract_version,
        status=status_val,
        metadata_json=metadata or {},
    )
    db.add(ev)
    return ev


def list_lineage_events(
    db: Session,
    *,
    tenant_key: str = "default",
    source_id: str | None = None,
    target_id: str | None = None,
    limit: int = 100,
) -> list[DataLineageEventOut]:
    stmt = select(DataLineageEvent).where(DataLineageEvent.tenant_key == tenant_key)
    if source_id:
        stmt = stmt.where(DataLineageEvent.source_id == source_id)
    if target_id:
        stmt = stmt.where(DataLineageEvent.target_id == target_id)
    rows = db.scalars(stmt.order_by(DataLineageEvent.created_at.desc()).limit(limit)).all()
    return [DataLineageEventOut.model_validate(r) for r in rows]


def _connection_to_out(conn: IntegrationConnection) -> IntegrationConnectionOut:
    env_name = (conn.secret_env_var or "").strip()
    secret_configured = bool(env_name and os.environ.get(env_name, "").strip())
    return IntegrationConnectionOut(
        id=conn.id,
        tenant_key=conn.tenant_key,
        provider_key=conn.provider_key,
        adapter_type=conn.adapter_type,
        display_name=conn.display_name,
        endpoint_url=conn.endpoint_url,
        auth_mode=conn.auth_mode,
        secret_configured=secret_configured,
        secret_env_var=conn.secret_env_var,
        is_enabled=conn.is_enabled,
        config_json=conn.config_json or {},
        last_status=conn.last_status,
        last_checked_at=conn.last_checked_at,
        created_at=conn.created_at,
        updated_at=conn.updated_at,
    )


def upsert_integration_connection(
    db: Session,
    *,
    payload: IntegrationConnectionIn,
    actor_id: uuid.UUID,
    actor_role: str,
    tenant_key: str = "default",
) -> IntegrationConnectionOut:
    existing = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.tenant_key == tenant_key,
            IntegrationConnection.provider_key == payload.provider_key,
        )
    )
    endpoint_cleaned: str | None = None
    if payload.endpoint_url and payload.endpoint_url.strip():
        try:
            endpoint_cleaned = validate_external_http_url(
                payload.endpoint_url.strip(),
                require_https=(get_settings().app_env == "production"),
            )
        except ValueError as exc:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "UNSAFE_EXTERNAL_URL",
                str(exc),
            ) from exc

    env_name = (payload.secret_env_var or "").strip()
    secret_ok = bool(env_name and os.environ.get(env_name, "").strip())
    init_status = (
        "CONFIGURED"
        if (payload.is_enabled and (secret_ok or payload.auth_mode == "none"))
        else "UNCONFIGURED"
    )

    if existing is None:
        conn = IntegrationConnection(
            id=uuid.uuid4(),
            tenant_key=tenant_key,
            provider_key=payload.provider_key,
            adapter_type=payload.adapter_type,
            display_name=payload.display_name.strip(),
            endpoint_url=endpoint_cleaned,
            auth_mode=payload.auth_mode,
            secret_env_var=env_name or None,
            is_enabled=payload.is_enabled,
            config_json=payload.config_json,
            last_status=init_status,
            created_by=actor_id,
        )
        db.add(conn)
    else:
        conn = existing
        conn.adapter_type = payload.adapter_type
        conn.display_name = payload.display_name.strip()
        conn.endpoint_url = endpoint_cleaned
        conn.auth_mode = payload.auth_mode
        conn.secret_env_var = env_name or None
        conn.is_enabled = payload.is_enabled
        conn.config_json = payload.config_json
        conn.last_status = init_status

    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="INTEGRATION_CONNECTION_UPSERTED",
        entity_type="integration_connection",
        entity_id=conn.id,
        metadata={"provider_key": conn.provider_key, "adapter_type": conn.adapter_type},
    )
    db.commit()
    db.refresh(conn)
    return _connection_to_out(conn)


def list_integration_connections(
    db: Session, *, tenant_key: str = "default"
) -> list[IntegrationConnectionOut]:
    rows = db.scalars(
        select(IntegrationConnection)
        .where(IntegrationConnection.tenant_key == tenant_key)
        .order_by(IntegrationConnection.created_at.desc())
    ).all()
    return [_connection_to_out(r) for r in rows]


def check_or_sync_integration(
    db: Session,
    *,
    provider_key: str,
    actor_id: uuid.UUID,
    actor_role: str,
    tenant_key: str = "default",
    transport: Any = None,
) -> dict[str, Any]:
    conn = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.tenant_key == tenant_key,
            IntegrationConnection.provider_key == provider_key,
        )
    )
    if conn is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "INTEGRATION_NOT_FOUND", "Integration not found.")

    now = datetime.now(UTC)
    if not conn.endpoint_url:
        conn.last_status = "UNCONFIGURED"
        conn.last_checked_at = now
        db.commit()
        return {
            "provider_key": provider_key,
            "status": "UNCONFIGURED",
            "detail": "No endpoint_url configured for this integration adapter.",
        }

    headers: dict[str, str] = {}
    if conn.auth_mode != "none":
        env_name = (conn.secret_env_var or "").strip()
        secret = os.environ.get(env_name, "").strip() if env_name else ""
        if not secret:
            conn.last_status = "MISSING_CREDENTIALS"
            conn.last_checked_at = now
            db.commit()
            return {
                "provider_key": provider_key,
                "status": "MISSING_CREDENTIALS",
                "detail": (f"Required secret env var '{env_name or 'UNSET'}' is not configured."),
            }
        headers["Authorization"] = f"Bearer {secret}"

    if transport is None:
        try:
            validate_external_http_url(
                conn.endpoint_url,
                require_https=(get_settings().app_env == "production"),
            )
        except ValueError as exc:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "UNSAFE_EXTERNAL_URL",
                str(exc),
            ) from exc

    adapter = ResilientHttpAdapter(
        provider_key=provider_key,
        base_url=conn.endpoint_url,
        transport=transport,
    )
    try:
        items = adapter.fetch_paginated_items("/candidates", headers=headers)
    except IntegrationAdapterError as exc:
        conn.last_status = exc.code
        conn.last_checked_at = now
        db.commit()
        return {"provider_key": provider_key, "status": exc.code, "detail": exc.message}

    val_res = (
        validate_records_against_contract(
            db,
            entity_type="candidate",
            records=items,
            tenant_key=tenant_key,
        )
        if items
        else None
    )

    ingested = 0
    if items and val_res and val_res.invalid_count == 0:
        for idx, item in enumerate(items):
            ext_key = str(item.get("external_key") or f"{provider_key}:{idx}").strip()[:128]
            existing_rec = db.scalar(
                select(TalentRecord).where(
                    TalentRecord.tenant_key == tenant_key,
                    TalentRecord.external_key == ext_key,
                    TalentRecord.deleted_at.is_(None),
                )
            )
            skills_norm, _, _ = normalize_skills_list(item.get("skills"), {})
            if existing_rec is None:
                rec = TalentRecord(
                    id=uuid.uuid4(),
                    tenant_key=tenant_key,
                    external_key=ext_key,
                    full_name=str(item["full_name"]).strip()[:200],
                    email=str(item["email"]).strip()[:320] if item.get("email") else None,
                    skills_json=skills_norm,
                    etl_stage="NORMALIZED",
                    record_status="ACTIVE",
                    raw_data_json=item,
                    field_provenance_json={
                        "source_type": "integration_sync",
                        "provider": provider_key,
                    },
                    created_by=actor_id,
                )
                db.add(rec)
                db.flush()
                record_lineage_event(
                    db,
                    tenant_key=tenant_key,
                    source_type="integration_sync",
                    source_id=provider_key,
                    source_row_ref=ext_key,
                    transformation_stage="CONTRACT_VALIDATED",
                    target_type="talent_record",
                    target_id=str(rec.id),
                    contract_entity="candidate",
                    contract_version=val_res.contract_version,
                )
                ingested += 1

    conn.last_status = "SYNCED"
    conn.last_checked_at = now
    record_audit_event(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="INTEGRATION_SYNC_EXECUTED",
        entity_type="integration_connection",
        entity_id=conn.id,
        metadata={"provider_key": provider_key, "fetched": len(items), "ingested": ingested},
    )
    db.commit()
    return {
        "provider_key": provider_key,
        "status": "SYNCED",
        "fetched_count": len(items),
        "ingested_count": ingested,
    }


def receive_signed_webhook(
    db: Session,
    *,
    provider_key: str,
    raw_body: bytes,
    signature_header: str | None,
    timestamp_header: str | None,
    delivery_id: str | None,
    tenant_key: str = "default",
) -> WebhookDeliveryOut:
    if not delivery_id or not delivery_id.strip():
        raise AppError(
            status.HTTP_400_BAD_REQUEST, "DELIVERY_ID_REQUIRED", "Missing X-RoleBridge-Delivery-Id."
        )

    conn = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.tenant_key == tenant_key,
            IntegrationConnection.provider_key == provider_key,
        )
    )
    if conn is None or not conn.is_enabled:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "WEBHOOK_PROVIDER_UNAVAILABLE",
            f"Enabled webhook connection not found for '{provider_key}'.",
        )

    env_name = (conn.secret_env_var or "").strip()
    secret = os.environ.get(env_name, "").strip() if env_name else ""
    if not secret:
        raise AppError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "WEBHOOK_SECRET_UNCONFIGURED",
            "Webhook signing secret environment variable is not configured.",
        )

    # Replay protection: reject stale or missing timestamp (> 300s skew)
    try:
        ts_val = int(timestamp_header or "0")
    except ValueError:
        ts_val = 0
    if abs(int(time.time()) - ts_val) > 300:
        raise AppError(
            status.HTTP_401_UNAUTHORIZED,
            "WEBHOOK_TIMESTAMP_EXPIRED",
            "Webhook timestamp outside valid 300-second replay window.",
        )

    signed_payload = f"{ts_val}.".encode() + raw_body
    expected_sig = "sha256=" + hmac.new(secret.encode(), signed_payload, hashlib.sha256).hexdigest()
    sig_ok = bool(signature_header and hmac.compare_digest(signature_header.strip(), expected_sig))
    body_sha = hashlib.sha256(raw_body).hexdigest()

    if not sig_ok:
        rec = WebhookDelivery(
            id=uuid.uuid4(),
            tenant_key=tenant_key,
            provider_key=provider_key,
            delivery_id=f"invalid:{uuid.uuid4().hex[:12]}",
            event_type="unknown",
            signature_valid=False,
            status="REJECTED",
            payload_sha256=body_sha,
            error_message="Invalid HMAC-SHA256 webhook signature.",
        )
        db.add(rec)
        db.commit()
        raise AppError(
            status.HTTP_401_UNAUTHORIZED, "INVALID_WEBHOOK_SIGNATURE", "Invalid webhook signature."
        )

    try:
        payload_dict = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppError(
            status.HTTP_400_BAD_REQUEST, "INVALID_WEBHOOK_JSON", "Malformed JSON webhook body."
        ) from exc

    # Idempotency / replay check on (tenant_key, provider_key, delivery_id)
    dup = db.scalar(
        select(WebhookDelivery).where(
            WebhookDelivery.tenant_key == tenant_key,
            WebhookDelivery.provider_key == provider_key,
            WebhookDelivery.delivery_id == delivery_id.strip(),
        )
    )
    if dup is not None:
        return WebhookDeliveryOut.model_validate(dup)

    event_type = str(payload_dict.get("event_type") or "candidate.upsert")
    records = payload_dict.get("records") or []
    if not isinstance(records, list):
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_WEBHOOK_RECORDS",
            "'records' must be a list.",
        )

    val_res = (
        validate_records_against_contract(
            db,
            entity_type="candidate",
            records=records,
            tenant_key=tenant_key,
        )
        if records
        else None
    )

    if val_res and val_res.invalid_count > 0:
        dlv = WebhookDelivery(
            id=uuid.uuid4(),
            tenant_key=tenant_key,
            provider_key=provider_key,
            delivery_id=delivery_id.strip(),
            event_type=event_type,
            signature_valid=True,
            status="REJECTED",
            payload_sha256=body_sha,
            records_affected=0,
            error_message=(
                f"{val_res.invalid_count} record(s) failed candidate "
                f"data contract v{val_res.contract_version}."
            ),
        )
        db.add(dlv)
        db.commit()
        db.refresh(dlv)
        return WebhookDeliveryOut.model_validate(dlv)

    affected = 0
    for idx, item in enumerate(records):
        ext_key = str(item.get("external_key") or f"{provider_key}:{delivery_id}:{idx}")[:128]
        tr = db.scalar(
            select(TalentRecord).where(
                TalentRecord.tenant_key == tenant_key,
                TalentRecord.external_key == ext_key,
                TalentRecord.deleted_at.is_(None),
            )
        )
        skills_norm, _, _ = normalize_skills_list(item.get("skills"), {})
        if tr is None:
            tr = TalentRecord(
                id=uuid.uuid4(),
                tenant_key=tenant_key,
                external_key=ext_key,
                full_name=str(item["full_name"]).strip()[:200],
                email=str(item["email"]).strip()[:320] if item.get("email") else None,
                skills_json=skills_norm,
                etl_stage="NORMALIZED",
                record_status="ACTIVE",
                raw_data_json=item,
                field_provenance_json={"source_type": "webhook_inbound", "provider": provider_key},
            )
            db.add(tr)
            db.flush()
        else:
            tr.full_name = str(item["full_name"]).strip()[:200]
            if skills_norm:
                tr.skills_json = skills_norm
            tr.version += 1
        record_lineage_event(
            db,
            tenant_key=tenant_key,
            source_type="webhook_inbound",
            source_id=f"{provider_key}:{delivery_id}",
            source_row_ref=ext_key,
            transformation_stage="WEBHOOK_INGEST",
            target_type="talent_record",
            target_id=str(tr.id),
            contract_entity="candidate",
            contract_version=val_res.contract_version if val_res else 1,
        )
        affected += 1

    dlv = WebhookDelivery(
        id=uuid.uuid4(),
        tenant_key=tenant_key,
        provider_key=provider_key,
        delivery_id=delivery_id.strip(),
        event_type=event_type,
        signature_valid=True,
        status="PROCESSED",
        payload_sha256=body_sha,
        records_affected=affected,
    )
    try:
        db.add(dlv)
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(WebhookDelivery).where(
                WebhookDelivery.tenant_key == tenant_key,
                WebhookDelivery.provider_key == provider_key,
                WebhookDelivery.delivery_id == delivery_id.strip(),
            )
        )
        if existing is not None:
            return WebhookDeliveryOut.model_validate(existing)
        raise
    db.refresh(dlv)
    return WebhookDeliveryOut.model_validate(dlv)


def get_batch_quality_metrics(db: Session, *, tenant_key: str = "default") -> dict[str, Any]:
    total_imports = db.scalar(
        select(func.count(DataImport.id)).where(DataImport.tenant_key == tenant_key)
    )
    total_records = db.scalar(
        select(func.count(TalentRecord.id)).where(
            TalentRecord.tenant_key == tenant_key, TalentRecord.deleted_at.is_(None)
        )
    )
    lineage_total = db.scalar(
        select(func.count(DataLineageEvent.id)).where(DataLineageEvent.tenant_key == tenant_key)
    )
    return {
        "tenant_key": tenant_key,
        "total_imports": int(total_imports or 0),
        "active_talent_records": int(total_records or 0),
        "lineage_events_count": int(lineage_total or 0),
    }
