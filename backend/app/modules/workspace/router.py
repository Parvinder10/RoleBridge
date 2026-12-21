from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, require_roles, resolve_authorized_tenant
from app.core.storage import StorageBackend
from app.models.data_workspace import DataExport
from app.models.identity import RoleName
from app.modules.workspace.service import (
    bulk_delete_workspace_records,
    bulk_update_workspace_records,
    create_workspace_record,
    download_export_bytes,
    get_export_storage,
    list_workspace_records,
    paste_workspace_rows,
    queue_export,
    update_workspace_record,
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

router = APIRouter(prefix="/workspace", tags=["data-workspace"])


@router.get("/records", response_model=TalentRecordPageOut)
def get_workspace_records(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None),
    record_status: str | None = Query(default=None),
    location: str | None = Query(default=None),
    employer: str | None = Query(default=None),
    skill: str | None = Query(default=None),
    min_years: float | None = Query(default=None, ge=0.0, le=70.0),
    max_years: float | None = Query(default=None, ge=0.0, le=70.0),
    sort_by: str = Query(default="created_at"),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    _auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> TalentRecordPageOut:
    return list_workspace_records(
        db,
        limit=limit,
        offset=offset,
        search=search,
        record_status=record_status,
        location=location,
        employer=employer,
        skill=skill,
        min_years=min_years,
        max_years=max_years,
        sort_by=sort_by,
        sort_dir=sort_dir,
        tenant_key=tenant_key,
    )


@router.post("/records", response_model=TalentRecordOut, status_code=status.HTTP_201_CREATED)
def post_workspace_record(
    payload: TalentRecordCreateIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> TalentRecordOut:
    return create_workspace_record(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
        tenant_key=tenant_key,
    )


@router.patch("/records/{record_id}", response_model=TalentRecordOut)
def patch_workspace_record(
    record_id: UUID,
    payload: TalentRecordUpdateIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> TalentRecordOut:
    return update_workspace_record(
        db,
        record_id=record_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
        tenant_key=tenant_key,
    )


@router.post("/records/bulk-update")
def bulk_update_records(
    payload: BulkUpdateIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> dict:
    return bulk_update_workspace_records(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
        tenant_key=tenant_key,
    )


@router.post("/records/paste", status_code=status.HTTP_201_CREATED)
def paste_records(
    payload: PasteRowsIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> dict:
    return paste_workspace_rows(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
        tenant_key=tenant_key,
    )


@router.post("/records/bulk-delete")
def bulk_delete_records(
    payload: BulkDeleteIn,
    auth: AuthContext = Depends(require_roles(RoleName.RECRUITER, RoleName.ADMIN)),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> dict:
    return bulk_delete_workspace_records(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        payload=payload,
        tenant_key=tenant_key,
    )


@router.post("/exports", response_model=DataExportOut, status_code=status.HTTP_202_ACCEPTED)
def request_workspace_export(
    payload: ExportRequestIn,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_export_storage),
) -> DataExportOut:
    return queue_export(
        db,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        payload=payload,
        storage=storage,
        tenant_key=tenant_key,
    )


@router.get("/exports", response_model=list[DataExportOut])
def list_exports(
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
) -> list[DataExportOut]:
    stmt = (
        select(DataExport)
        .where(DataExport.tenant_key == tenant_key)
        .order_by(DataExport.created_at.desc())
        .limit(25)
    )
    if RoleName.ADMIN.value not in auth.roles:
        stmt = stmt.where(DataExport.requested_by == auth.user.id)
    rows = db.scalars(stmt).all()
    return [
        DataExportOut(
            id=r.id,
            export_format=r.export_format,
            status=r.status,
            row_count=r.row_count,
            file_size_bytes=r.file_size_bytes,
            include_sensitive=r.include_sensitive,
            background_job_id=r.background_job_id,
            error_message=r.error_message,
            created_at=r.created_at,
            completed_at=r.completed_at,
        )
        for r in rows
    ]


@router.get("/exports/{export_id}/download")
def download_export(
    export_id: UUID,
    auth: AuthContext = Depends(
        require_roles(RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN)
    ),
    tenant_key: str = Depends(resolve_authorized_tenant),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_export_storage),
) -> Response:
    content, media, filename = download_export_bytes(
        db,
        export_id=export_id,
        user_id=auth.user.id,
        actor_role=auth.primary_role,
        roles=auth.roles,
        storage=storage,
        tenant_key=tenant_key,
    )
    return Response(
        content=content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
