from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles, resolve_authorized_tenant
from app.core.errors import AppError
from app.core.rate_limit import enforce_rate_limit
from app.models.identity import RoleName
from app.models.integrations import DataContract, IntegrationConnection, WebhookDelivery
from app.modules.integrations.contracts import (
    check_contract_compatibility,
    ensure_default_contracts,
    publish_contract_version,
    validate_records_against_contract,
)
from app.modules.integrations.service import (
    check_or_sync_integration,
    get_batch_quality_metrics,
    list_integration_connections,
    list_lineage_events,
    receive_signed_webhook,
    upsert_integration_connection,
)
from app.schemas.integrations import (
    ContractCompatibilityOut,
    ContractValidateRecordIn,
    ContractValidateResponseOut,
    DataContractCreateIn,
    DataContractOut,
    DataLineageEventOut,
    IntegrationConnectionIn,
    IntegrationConnectionOut,
    WebhookDeliveryOut,
)

router = APIRouter(prefix="/integrations", tags=["data-engineering-integrations"])


@router.get("/contracts", response_model=list[DataContractOut])
def get_contracts(
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> list[DataContractOut]:
    rows = ensure_default_contracts(db, tenant_key=tenant_key)
    return [DataContractOut.model_validate(r) for r in rows]


@router.post("/contracts", response_model=DataContractOut, status_code=status.HTTP_201_CREATED)
def create_contract_version(
    payload: DataContractCreateIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> DataContractOut:
    return publish_contract_version(
        db, payload=payload, actor_id=auth.user.id, tenant_key=tenant_key
    )


@router.post("/contracts/compatibility", response_model=ContractCompatibilityOut)
def check_compatibility(
    payload: DataContractCreateIn,
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> ContractCompatibilityOut:
    ensure_default_contracts(db, tenant_key=tenant_key)
    latest = db.scalar(
        select(DataContract)
        .where(
            DataContract.tenant_key == tenant_key,
            DataContract.entity_type == payload.entity_type,
        )
        .order_by(DataContract.version.desc())
    )
    if latest is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "CONTRACT_NOT_FOUND", "Contract not found.")
    return check_contract_compatibility(
        previous_schema=latest.schema_json or {},
        proposed_fields={k: v.model_dump() for k, v in payload.fields.items()},
        compatibility_mode=payload.compatibility_mode,
    )


@router.post("/contracts/validate", response_model=ContractValidateResponseOut)
def validate_contract_records(
    payload: ContractValidateRecordIn,
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> ContractValidateResponseOut:
    return validate_records_against_contract(
        db,
        entity_type=payload.entity_type,
        records=payload.records,
        version=payload.version,
        tenant_key=tenant_key,
    )


@router.get("/lineage", response_model=list[DataLineageEventOut])
def get_lineage(
    source_id: str | None = Query(default=None),
    target_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> list[DataLineageEventOut]:
    return list_lineage_events(
        db, tenant_key=tenant_key, source_id=source_id, target_id=target_id, limit=limit
    )


@router.get("/metrics")
def get_observability_metrics(
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return get_batch_quality_metrics(db, tenant_key=tenant_key)


@router.get("/connections", response_model=list[IntegrationConnectionOut])
def get_connections(
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> list[IntegrationConnectionOut]:
    return list_integration_connections(db, tenant_key=tenant_key)


@router.post(
    "/connections", response_model=IntegrationConnectionOut, status_code=status.HTTP_201_CREATED
)
def upsert_connection(
    payload: IntegrationConnectionIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> IntegrationConnectionOut:
    return upsert_integration_connection(
        db,
        payload=payload,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        tenant_key=tenant_key,
    )


@router.post("/connections/{provider_key}/sync")
def sync_connection(
    provider_key: str,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return check_or_sync_integration(
        db,
        provider_key=provider_key,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
        tenant_key=tenant_key,
    )


@router.get("/webhooks/deliveries", response_model=list[WebhookDeliveryOut])
def list_webhook_deliveries(
    limit: int = Query(default=50, ge=1, le=200),
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> list[WebhookDeliveryOut]:
    rows = db.scalars(
        select(WebhookDelivery)
        .where(WebhookDelivery.tenant_key == tenant_key)
        .order_by(WebhookDelivery.received_at.desc())
        .limit(limit)
    ).all()
    return [WebhookDeliveryOut.model_validate(r) for r in rows]


@router.post("/webhooks/{provider_key}", response_model=WebhookDeliveryOut)
async def receive_webhook(
    provider_key: str,
    request: Request,
    x_rolebridge_signature: str | None = Header(default=None),
    x_rolebridge_timestamp: str | None = Header(default=None),
    x_rolebridge_delivery_id: str | None = Header(default=None),
    _rl: None = Depends(enforce_rate_limit("webhook")),
    db: Session = Depends(get_db),
) -> WebhookDeliveryOut:
    raw_body = await request.body()
    return receive_signed_webhook(
        db,
        provider_key=provider_key,
        raw_body=raw_body,
        signature_header=x_rolebridge_signature,
        timestamp_header=x_rolebridge_timestamp,
        delivery_id=x_rolebridge_delivery_id,
        tenant_key=get_settings().organization_tenant_key,
    )


@router.delete("/connections/{provider_key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connection(
    provider_key: str,
    _auth: AuthContext = Depends(require_roles(RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> None:
    db.execute(
        delete(IntegrationConnection).where(
            IntegrationConnection.tenant_key == tenant_key,
            IntegrationConnection.provider_key == provider_key,
        )
    )
    db.commit()
