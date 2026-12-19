import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.audit import AuditEvent

_REDACTED_KEYS = {"password", "password_hash", "token", "csrf_token", "secret", "cookie"}


def _sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if not metadata:
        return {}
    clean: dict[str, Any] = {}
    for k, v in metadata.items():
        if k.lower() in _REDACTED_KEYS:
            clean[k] = "[REDACTED]"
        else:
            clean[k] = v
    return clean


def record_audit_event(
    db: Session,
    *,
    actor_id: uuid.UUID | None,
    actor_role: str | None,
    action: str,
    entity_type: str,
    entity_id: str | uuid.UUID,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    """Append an audit event within the caller's transaction."""
    event = AuditEvent(
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        event_metadata=_sanitize_metadata(metadata),
    )
    db.add(event)
    return event
