from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles, resolve_authorized_tenant
from app.core.rate_limit import enforce_rate_limit
from app.core.storage import StorageBackend
from app.models.identity import RoleName
from app.modules.ingestion.service import (
    build_rejection_report,
    cancel_import,
    get_etl_analytics,
    get_import_detail,
    get_import_storage,
    list_import_rows,
    list_imports,
    queue_import_execution,
    retry_failed_import_rows,
    select_import_sheet,
    upload_and_preview_import,
    validate_import_dataset,
)
from app.schemas.ingestion import (
    DataImportOut,
    DataImportRowOut,
    EtlAnalyticsOut,
    ImportConfigIn,
    ImportPreviewResponse,
    ImportValidationSummary,
)

router = APIRouter(tags=["universal-ingestion"])


@router.post(
    "/imports/preview", response_model=ImportPreviewResponse, status_code=status.HTTP_201_CREATED
)
async def preview_import_upload(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    _rl: None = Depends(enforce_rate_limit("upload")),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_import_storage),
) -> ImportPreviewResponse:
    return await upload_and_preview_import(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        file=file,
        storage=storage,
        tenant_key=tenant_key,
    )


@router.post("/imports/{import_id}/sheet", response_model=ImportPreviewResponse)
def switch_import_sheet(
    import_id: UUID,
    sheet_name: str = Query(..., min_length=1, max_length=128),
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_import_storage),
) -> ImportPreviewResponse:
    return select_import_sheet(
        db,
        import_id=import_id,
        sheet_name=sheet_name,
        storage=storage,
        tenant_key=tenant_key,
    )


@router.post("/imports/{import_id}/validate", response_model=ImportValidationSummary)
def dry_run_validate_import(
    import_id: UUID,
    config: ImportConfigIn,
    _auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_import_storage),
) -> ImportValidationSummary:
    return validate_import_dataset(
        db,
        import_id=import_id,
        config=config,
        storage=storage,
        tenant_key=tenant_key,
    )


@router.post(
    "/imports/{import_id}/execute",
    response_model=DataImportOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def execute_import(
    import_id: UUID,
    config: ImportConfigIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_import_storage),
) -> DataImportOut:
    return queue_import_execution(
        db,
        import_id=import_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        config=config,
        storage=storage,
        tenant_key=tenant_key,
    )


@router.post("/imports/{import_id}/cancel", response_model=DataImportOut)
def cancel_import_run(
    import_id: UUID,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> DataImportOut:
    return cancel_import(
        db,
        import_id=import_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        tenant_key=tenant_key,
    )


@router.post("/imports/{import_id}/retry-failures", response_model=DataImportOut)
def retry_import_failures(
    import_id: UUID,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> DataImportOut:
    return retry_failed_import_rows(
        db,
        import_id=import_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        tenant_key=tenant_key,
    )


@router.get("/imports", response_model=list[DataImportOut])
def get_import_history(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> list[DataImportOut]:
    return list_imports(db, limit=limit, offset=offset, tenant_key=tenant_key)


@router.get("/imports/{import_id}", response_model=DataImportOut)
def read_import_status(
    import_id: UUID,
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> DataImportOut:
    return get_import_detail(db, import_id=import_id, tenant_key=tenant_key)


@router.get("/imports/{import_id}/rows", response_model=list[DataImportRowOut])
def read_import_rows(
    import_id: UUID,
    outcome: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> list[DataImportRowOut]:
    return list_import_rows(
        db,
        import_id=import_id,
        outcome=outcome,
        limit=limit,
        offset=offset,
        tenant_key=tenant_key,
    )


@router.get("/imports/{import_id}/rejection-report")
def download_rejection_report(
    import_id: UUID,
    fmt: str = Query(default="csv", pattern="^(csv|jsonl)$"),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> Response:
    content, media_type, filename = build_rejection_report(
        db, import_id=import_id, fmt=fmt, tenant_key=tenant_key
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/etl/analytics", response_model=EtlAnalyticsOut)
def read_etl_analytics(
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> EtlAnalyticsOut:
    return get_etl_analytics(db, tenant_key=tenant_key)
