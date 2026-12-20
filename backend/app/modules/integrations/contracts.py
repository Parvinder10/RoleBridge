import re
import uuid
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.integrations import DataContract
from app.schemas.integrations import (
    ContractCompatibilityOut,
    ContractValidateResponseOut,
    ContractValidationIssueOut,
    DataContractCreateIn,
    DataContractOut,
)

DEFAULT_CONTRACTS: dict[str, dict[str, Any]] = {
    "candidate": {
        "fields": {
            "external_key": {
                "field_type": "string",
                "required": False,
                "nullable": True,
                "unique": True,
            },
            "full_name": {"field_type": "string", "required": True, "nullable": False},
            "email": {"field_type": "string", "required": False, "nullable": True, "unique": True},
            "years_experience": {
                "field_type": "number",
                "required": False,
                "nullable": True,
                "min_value": 0,
                "max_value": 70,
            },
            "skills": {"field_type": "array", "required": False, "nullable": True},
        }
    },
    "job": {
        "fields": {
            "job_id": {"field_type": "uuid", "required": False, "nullable": True, "unique": True},
            "title": {"field_type": "string", "required": True, "nullable": False},
            "status": {
                "field_type": "string",
                "required": True,
                "nullable": False,
                "allowed_values": ["draft", "open", "closed", "archived"],
            },
        }
    },
    "application": {
        "fields": {
            "application_id": {
                "field_type": "uuid",
                "required": True,
                "nullable": False,
                "unique": True,
            },
            "candidate_id": {"field_type": "uuid", "required": True, "nullable": False},
            "job_id": {"field_type": "uuid", "required": True, "nullable": False},
            "stage": {"field_type": "string", "required": True, "nullable": False},
        }
    },
    "skill": {
        "fields": {
            "normalized_name": {"field_type": "string", "required": True, "nullable": False},
            "evidence_type": {
                "field_type": "string",
                "required": True,
                "nullable": False,
                "allowed_values": ["DIRECT", "NORMALIZED", "INFERRED"],
            },
        }
    },
    "credential": {
        "fields": {
            "credential_type": {
                "field_type": "string",
                "required": True,
                "nullable": False,
                "allowed_values": [
                    "education",
                    "certification",
                    "license",
                    "employment",
                    "identity_doc",
                ],
            },
            "title": {"field_type": "string", "required": True, "nullable": False},
            "status": {
                "field_type": "string",
                "required": True,
                "nullable": False,
                "allowed_values": [
                    "pending",
                    "evidence_received",
                    "under_review",
                    "verified",
                    "rejected",
                    "expired",
                    "unable_to_verify",
                ],
            },
        }
    },
    "evidence": {
        "fields": {
            "evidence_block_id": {
                "field_type": "uuid",
                "required": True,
                "nullable": False,
                "unique": True,
            },
            "source_snippet": {"field_type": "string", "required": True, "nullable": False},
            "page_number": {
                "field_type": "integer",
                "required": False,
                "nullable": True,
                "min_value": 1,
            },
        }
    },
}

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def ensure_default_contracts(db: Session, *, tenant_key: str = "default") -> list[DataContract]:
    """Seed v1 data contracts for any entity types missing in DB (idempotent)."""
    existing = db.scalars(select(DataContract).where(DataContract.tenant_key == tenant_key)).all()
    present = {(c.entity_type, c.version) for c in existing}
    created: list[DataContract] = []
    for entity_type, schema in DEFAULT_CONTRACTS.items():
        if (entity_type, 1) not in present:
            row = DataContract(
                id=uuid.uuid4(),
                tenant_key=tenant_key,
                entity_type=entity_type,
                version=1,
                compatibility_mode="BACKWARD",
                status="ACTIVE",
                schema_json=schema,
                description=f"Default v1 schema contract for {entity_type} records.",
            )
            db.add(row)
            created.append(row)
    if created:
        db.commit()
    return db.scalars(
        select(DataContract)
        .where(DataContract.tenant_key == tenant_key)
        .order_by(DataContract.entity_type.asc(), DataContract.version.desc())
    ).all()


def check_contract_compatibility(
    *,
    previous_schema: dict[str, Any],
    proposed_fields: dict[str, dict[str, Any]],
    compatibility_mode: str,
) -> ContractCompatibilityOut:
    prev_fields = previous_schema.get("fields", {}) or {}
    breaking: list[str] = []
    non_breaking: list[str] = []

    for fname, old_spec in prev_fields.items():
        if fname not in proposed_fields:
            breaking.append(f"Removed existing field '{fname}'.")
            continue
        new_spec = proposed_fields[fname]
        if old_spec.get("field_type") != new_spec.get("field_type"):
            breaking.append(
                f"Changed type of '{fname}' from '{old_spec.get('field_type')}' "
                f"to '{new_spec.get('field_type')}'."
            )
        if not old_spec.get("required") and new_spec.get("required"):
            breaking.append(f"Field '{fname}' tightened from optional to required.")
        if old_spec.get("nullable", True) and not new_spec.get("nullable", True):
            breaking.append(f"Field '{fname}' tightened from nullable to non-nullable.")
        old_enum = old_spec.get("allowed_values")
        new_enum = new_spec.get("allowed_values")
        if old_enum and new_enum and not set(old_enum).issubset(set(new_enum)):
            breaking.append(f"Narrowed allowed_values on '{fname}'.")

    for fname, new_spec in proposed_fields.items():
        if fname not in prev_fields:
            if new_spec.get("required"):
                breaking.append(f"Added new required field '{fname}' without default.")
            else:
                non_breaking.append(f"Added optional field '{fname}'.")

    if compatibility_mode == "STRICT" and non_breaking:
        # Under STRICT mode any schema evolution that isn't an exact match must be flagged cleanly
        compatible = len(breaking) == 0 and len(non_breaking) == 0
        if non_breaking:
            breaking.extend([f"STRICT mode disallows change: {m}" for m in non_breaking])
            non_breaking = []
    else:
        compatible = len(breaking) == 0

    return ContractCompatibilityOut(
        compatible=compatible,
        breaking_changes=breaking,
        non_breaking_changes=non_breaking,
    )


def publish_contract_version(
    db: Session,
    *,
    payload: DataContractCreateIn,
    actor_id: uuid.UUID,
    tenant_key: str = "default",
) -> DataContractOut:
    ensure_default_contracts(db, tenant_key=tenant_key)
    latest = db.scalar(
        select(DataContract)
        .where(
            DataContract.tenant_key == tenant_key,
            DataContract.entity_type == payload.entity_type,
        )
        .order_by(DataContract.version.desc())
    )
    proposed = {k: v.model_dump() for k, v in payload.fields.items()}
    if latest is not None:
        compat = check_contract_compatibility(
            previous_schema=latest.schema_json or {},
            proposed_fields=proposed,
            compatibility_mode=payload.compatibility_mode,
        )
        if not compat.compatible:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "BREAKING_CONTRACT_CHANGE",
                "Proposed contract fails compatibility check and was rejected safely.",
                {"breaking_changes": compat.breaking_changes},
            )
        next_ver = latest.version + 1
    else:
        next_ver = 1

    max_ver = db.scalar(
        select(func.coalesce(func.max(DataContract.version), 0)).where(
            DataContract.tenant_key == tenant_key,
            DataContract.entity_type == payload.entity_type,
        )
    )
    next_ver = max(next_ver, int(max_ver or 0) + 1)

    contract = DataContract(
        id=uuid.uuid4(),
        tenant_key=tenant_key,
        entity_type=payload.entity_type,
        version=next_ver,
        compatibility_mode=payload.compatibility_mode,
        status="ACTIVE",
        schema_json={"fields": proposed},
        description=payload.description,
        created_by=actor_id,
    )
    db.add(contract)
    db.commit()
    db.refresh(contract)
    return DataContractOut.model_validate(contract)


def resolve_contract_fields(
    db: Session,
    *,
    entity_type: str,
    version: int | None = None,
    schema_overrides: dict[str, dict[str, Any]] | None = None,
    tenant_key: str = "default",
) -> tuple[int, dict[str, dict[str, Any]]]:
    ensure_default_contracts(db, tenant_key=tenant_key)
    stmt = select(DataContract).where(
        DataContract.tenant_key == tenant_key,
        DataContract.entity_type == entity_type,
    )
    if version is not None:
        stmt = stmt.where(DataContract.version == version)
    else:
        stmt = stmt.order_by(DataContract.version.desc())
    contract = db.scalar(stmt)
    if contract is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            "CONTRACT_NOT_FOUND",
            f"Data contract not found for {entity_type} v{version or 'latest'}.",
        )
    fields_spec: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in ((contract.schema_json or {}).get("fields") or {}).items()
    }
    if schema_overrides:
        for fname, override in schema_overrides.items():
            if isinstance(override, dict):
                merged = dict(fields_spec.get(fname, {}))
                merged.update(override)
                fields_spec[fname] = merged
    return contract.version, fields_spec


def validate_record_against_fields(
    rec: dict[str, Any],
    *,
    fields_spec: dict[str, dict[str, Any]],
    row_index: int = 0,
    seen_unique: dict[str, set[str]] | None = None,
) -> list[ContractValidationIssueOut]:
    issues: list[ContractValidationIssueOut] = []
    for fname, spec in fields_spec.items():
        val = rec.get(fname)
        is_missing = fname not in rec or val is None or (isinstance(val, str) and not val.strip())
        if spec.get("required") and is_missing:
            issues.append(
                ContractValidationIssueOut(
                    row_index=row_index,
                    field=fname,
                    code="REQUIRED_FIELD_MISSING",
                    message=f"Required field '{fname}' is missing or empty.",
                )
            )
            continue
        if val is None or (isinstance(val, str) and not val.strip()):
            if not spec.get("nullable", True):
                issues.append(
                    ContractValidationIssueOut(
                        row_index=row_index,
                        field=fname,
                        code="NULL_NOT_ALLOWED",
                        message=f"Field '{fname}' cannot be null.",
                    )
                )
            continue

        ftype = spec.get("field_type")
        ok_type = True
        num_val: float | None = None
        if ftype == "string":
            ok_type = isinstance(val, str)
        elif ftype == "boolean":
            ok_type = isinstance(val, bool)
        elif ftype == "integer":
            ok_type = isinstance(val, int) and not isinstance(val, bool)
            if ok_type:
                num_val = float(val)
        elif ftype == "number":
            ok_type = isinstance(val, (int, float)) and not isinstance(val, bool)
            if ok_type:
                num_val = float(val)
        elif ftype == "array":
            ok_type = isinstance(val, list)
        elif ftype == "date":
            ok_type = isinstance(val, str) and bool(_ISO_DATE_RE.match(val.strip()))
        elif ftype == "uuid":
            try:
                uuid.UUID(str(val))
            except ValueError:
                ok_type = False

        if not ok_type:
            issues.append(
                ContractValidationIssueOut(
                    row_index=row_index,
                    field=fname,
                    code="TYPE_MISMATCH",
                    message=f"Expected {ftype} for '{fname}'.",
                )
            )
            continue

        allowed = spec.get("allowed_values")
        if allowed and str(val) not in allowed:
            issues.append(
                ContractValidationIssueOut(
                    row_index=row_index,
                    field=fname,
                    code="INVALID_ENUM_VALUE",
                    message=f"Value '{val}' for '{fname}' not in allowed values {allowed}.",
                )
            )

        if num_val is not None:
            min_v = spec.get("min_value")
            max_v = spec.get("max_value")
            if min_v is not None and num_val < float(min_v):
                issues.append(
                    ContractValidationIssueOut(
                        row_index=row_index,
                        field=fname,
                        code="BELOW_MINIMUM",
                        message=f"Field '{fname}' must be >= {min_v}.",
                    )
                )
            if max_v is not None and num_val > float(max_v):
                issues.append(
                    ContractValidationIssueOut(
                        row_index=row_index,
                        field=fname,
                        code="ABOVE_MAXIMUM",
                        message=f"Field '{fname}' must be <= {max_v}.",
                    )
                )

        if seen_unique is not None and fname in seen_unique:
            norm_val = str(val).strip().lower()
            if norm_val in seen_unique[fname]:
                issues.append(
                    ContractValidationIssueOut(
                        row_index=row_index,
                        field=fname,
                        code="DUPLICATE_UNIQUE_KEY",
                        message=f"Duplicate unique key '{val}' on field '{fname}'.",
                    )
                )
            else:
                seen_unique[fname].add(norm_val)
    return issues


def validate_records_against_contract(
    db: Session,
    *,
    entity_type: str,
    records: list[dict[str, Any]],
    version: int | None = None,
    tenant_key: str = "default",
) -> ContractValidateResponseOut:
    contract_ver, fields_spec = resolve_contract_fields(
        db, entity_type=entity_type, version=version, tenant_key=tenant_key
    )
    issues: list[ContractValidationIssueOut] = []
    seen_unique: dict[str, set[str]] = {
        k: set() for k, spec in fields_spec.items() if spec.get("unique")
    }
    invalid_rows: set[int] = set()

    for idx, rec in enumerate(records):
        row_issues = validate_record_against_fields(
            rec, fields_spec=fields_spec, row_index=idx, seen_unique=seen_unique
        )
        if row_issues:
            invalid_rows.add(idx)
            issues.extend(row_issues)

    return ContractValidateResponseOut(
        entity_type=entity_type,
        contract_version=contract_ver,
        valid_count=len(records) - len(invalid_rows),
        invalid_count=len(invalid_rows),
        issues=issues,
    )
