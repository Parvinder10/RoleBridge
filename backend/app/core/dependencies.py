import hmac
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Depends, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import AppError
from app.core.security import hash_session_token
from app.models.identity import Role, RoleName, User, UserRole, UserSession


@dataclass
class AuthContext:
    user: User
    session: UserSession
    roles: set[str]

    @property
    def primary_role(self) -> str:
        for role in (RoleName.ADMIN, RoleName.RECRUITER, RoleName.REVIEWER, RoleName.CANDIDATE):
            if role.value in self.roles:
                return role.value
        return next(iter(self.roles), RoleName.CANDIDATE.value)


def get_current_auth(
    request: Request,
    db: Session = Depends(get_db),
) -> AuthContext:
    settings = get_settings()
    req_tenant = (request.headers.get("X-Tenant-Key") or "").strip()
    server_tenant = settings.organization_tenant_key.strip() or "default"
    if req_tenant and req_tenant != server_tenant:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "CROSS_TENANT_ACCESS_DENIED",
            "Cross-organization tenant switching is not authorized.",
        )

    raw_token = request.cookies.get(settings.session_cookie_name)
    if not raw_token:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "UNAUTHORIZED", "Authentication required.")

    token_hash = hash_session_token(raw_token)
    session = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash))
    if session is None or session.revoked_at is not None:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "UNAUTHORIZED", "Invalid or revoked session.")

    now = datetime.now(UTC)
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at <= now:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "UNAUTHORIZED", "Session expired.")

    # Enforce CSRF token on state-changing requests authenticated via cookies.
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        csrf_header = request.headers.get("X-CSRF-Token")
        if not csrf_header or not hmac.compare_digest(csrf_header, session.csrf_token):
            raise AppError(
                status.HTTP_403_FORBIDDEN, "CSRF_FAILED", "Missing or invalid CSRF token."
            )

    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "UNAUTHORIZED", "User account inactive.")

    role_names = set(
        db.scalars(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user.id)
        ).all()
    )
    return AuthContext(user=user, session=session, roles=role_names)


def resolve_authorized_tenant(
    request: Request,
    _auth: AuthContext = Depends(get_current_auth),
) -> str:
    """Resolve organization scope strictly from server configuration, never from client headers."""
    settings = get_settings()
    server_tenant = settings.organization_tenant_key.strip() or "default"
    req_tenant = (request.headers.get("X-Tenant-Key") or "").strip()
    if req_tenant and req_tenant != server_tenant:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "CROSS_TENANT_ACCESS_DENIED",
            "Cross-organization tenant switching is not authorized.",
        )
    return server_tenant


def require_roles(*allowed_roles: RoleName):
    allowed = {r.value for r in allowed_roles}

    def _checker(auth: AuthContext = Depends(get_current_auth)) -> AuthContext:
        if not (auth.roles & allowed):
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "Insufficient permissions for this action.",
            )
        return auth

    return _checker
