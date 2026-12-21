from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

ContractEntityType = Literal["candidate", "job", "application", "skill", "credential", "evidence"]
CompatibilityMode = Literal["BACKWARD", "STRICT"]


class ContractFieldSpec(BaseModel):
    field_type: Literal["string", "number", "integer", "boolean", "array", "date", "uuid"]
    required: bool = False
    nullable: bool = True
    unique: bool = False
    allowed_values: list[str] | None = None
    min_value: float | None = None
    max_value: float | None = None


class DataContractCreateIn(BaseModel):
    entity_type: ContractEntityType
    compatibility_mode: CompatibilityMode = "BACKWARD"
    description: str | None = Field(default=None, max_length=500)
    fields: dict[str, ContractFieldSpec]


class DataContractOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    tenant_key: str
    entity_type: str
    version: int
    compatibility_mode: str
    status: str
    contract_schema: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("schema_json", "contract_schema"),
        serialization_alias="schema_json",
    )
    description: str | None
    created_at: datetime


class ContractCompatibilityOut(BaseModel):
    compatible: bool
    breaking_changes: list[str] = Field(default_factory=list)
    non_breaking_changes: list[str] = Field(default_factory=list)


class ContractValidateRecordIn(BaseModel):
    entity_type: ContractEntityType
    version: int | None = Field(default=None, ge=1)
    records: list[dict[str, Any]] = Field(min_length=1, max_length=500)


class ContractValidationIssueOut(BaseModel):
    row_index: int
    field: str
    code: str
    message: str


class ContractValidateResponseOut(BaseModel):
    entity_type: str
    contract_version: int
    valid_count: int
    invalid_count: int
    issues: list[ContractValidationIssueOut] = Field(default_factory=list)


class DataLineageEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_key: str
    source_type: str
    source_id: str
    source_row_ref: str | None
    transformation_stage: str
    target_type: str
    target_id: str
    contract_entity: str | None
    contract_version: int | None
    status: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class IntegrationConnectionIn(BaseModel):
    provider_key: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_-]+$")
    adapter_type: Literal["ats_rest", "webhook_inbound", "webhook_outbound", "storage", "registry"]
    display_name: str = Field(min_length=2, max_length=150)
    endpoint_url: str | None = Field(default=None, max_length=512)
    auth_mode: Literal["hmac_webhook", "bearer_env", "api_key_env", "none"] = "hmac_webhook"
    secret_env_var: str | None = Field(default=None, max_length=128)
    is_enabled: bool = False
    config_json: dict[str, Any] = Field(default_factory=dict)


class IntegrationConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_key: str
    provider_key: str
    adapter_type: str
    display_name: str
    endpoint_url: str | None
    auth_mode: str
    secret_configured: bool = False
    secret_env_var: str | None
    is_enabled: bool
    config_json: dict[str, Any] = Field(default_factory=dict)
    last_status: str
    last_checked_at: datetime | None
    created_at: datetime
    updated_at: datetime


class WebhookDeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_key: str
    provider_key: str
    delivery_id: str
    event_type: str
    signature_valid: bool
    status: str
    payload_sha256: str
    records_affected: int
    error_message: str | None
    received_at: datetime
