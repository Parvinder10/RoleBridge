import secrets
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.rate_limit import login_backoff
from app.core.security import (
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    session_expiry_utc,
    verify_password,
)
from app.models.identity import Candidate, Role, RoleName, User, UserRole, UserSession
from app.modules.audit.service import record_audit_event
from app.schemas.auth import (
    AuthResponse,
    DemoConfigOut,
    LoginRequest,
    RegisterRequest,
    UserOut,
)


def _get_user_roles(db: Session, user_id: uuid.UUID) -> list[str]:
    return sorted(
        db.scalars(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user_id)
        ).all()
    )


def _build_user_out(db: Session, user: User) -> UserOut:
    roles = _get_user_roles(db, user.id)
    candidate = db.scalar(select(Candidate).where(Candidate.user_id == user.id))
    return UserOut(
        id=user.id,
        email=user.email,
        roles=roles,
        is_active=user.is_active,
        created_at=user.created_at,
        candidate_id=candidate.id if candidate else None,
    )


def _create_session(db: Session, user_id: uuid.UUID) -> tuple[str, str]:
    raw_token = generate_session_token()
    csrf_token = generate_csrf_token()
    session = UserSession(
        user_id=user_id,
        token_hash=hash_session_token(raw_token),
        csrf_token=csrf_token,
        expires_at=session_expiry_utc(),
    )
    db.add(session)
    return raw_token, csrf_token


def register_candidate(db: Session, payload: RegisterRequest) -> tuple[AuthResponse, str]:
    normalized_email = payload.email.lower().strip()
    existing = db.scalar(select(User).where(User.email == normalized_email))
    if existing is not None:
        raise AppError(status.HTTP_409_CONFLICT, "EMAIL_EXISTS", "Email is already registered.")

    candidate_role = db.scalar(select(Role).where(Role.name == RoleName.CANDIDATE.value))
    if candidate_role is None:
        raise AppError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "ROLE_SEED_MISSING",
            "Default CANDIDATE role is not seeded.",
        )

    user = User(email=normalized_email, password_hash=hash_password(payload.password))
    db.add(user)
    db.flush()

    # Self-registration always assigns CANDIDATE role regardless of any client input.
    db.add(UserRole(user_id=user.id, role_id=candidate_role.id))

    # Candidate profile is stored in its own table, separate from auth credentials.
    candidate = Candidate(
        user_id=user.id,
        full_name=payload.full_name.strip(),
        email=normalized_email,
    )
    db.add(candidate)
    db.flush()

    raw_token, csrf_token = _create_session(db, user.id)
    record_audit_event(
        db,
        actor_id=user.id,
        actor_role=RoleName.CANDIDATE.value,
        action="USER_REGISTERED",
        entity_type="user",
        entity_id=user.id,
        metadata={"candidate_id": str(candidate.id)},
    )
    db.commit()
    db.refresh(user)
    return AuthResponse(user=_build_user_out(db, user), csrf_token=csrf_token), raw_token


def login_user(
    db: Session, payload: LoginRequest, *, client_ip: str = "unknown"
) -> tuple[AuthResponse, str]:
    normalized_email = payload.email.lower().strip()
    login_backoff.check_not_locked(email=normalized_email, client_ip=client_ip)
    user = db.scalar(select(User).where(User.email == normalized_email))
    if (
        user is None
        or not user.is_active
        or not verify_password(payload.password, user.password_hash)
    ):
        login_backoff.record_failure(email=normalized_email, client_ip=client_ip)
        record_audit_event(
            db,
            actor_id=user.id if user else None,
            actor_role=None,
            action="LOGIN_FAILED",
            entity_type="user",
            entity_id=str(user.id) if user else "unknown",
            metadata={"reason": "invalid_credentials"},
        )
        db.commit()
        raise AppError(
            status.HTTP_401_UNAUTHORIZED, "INVALID_CREDENTIALS", "Invalid email or password."
        )

    login_backoff.record_success(email=normalized_email, client_ip=client_ip)
    raw_token, csrf_token = _create_session(db, user.id)
    roles = _get_user_roles(db, user.id)
    record_audit_event(
        db,
        actor_id=user.id,
        actor_role=roles[0] if roles else None,
        action="LOGIN_SUCCEEDED",
        entity_type="user",
        entity_id=user.id,
        metadata={},
    )
    db.commit()
    return AuthResponse(user=_build_user_out(db, user), csrf_token=csrf_token), raw_token


def logout_session(db: Session, session: UserSession, actor_role: str | None) -> None:
    session.revoked_at = datetime.now(UTC)
    record_audit_event(
        db,
        actor_id=session.user_id,
        actor_role=actor_role,
        action="LOGOUT",
        entity_type="user_session",
        entity_id=session.id,
        metadata={},
    )
    db.commit()


def assign_role_to_user(
    db: Session,
    *,
    target_user_id: uuid.UUID,
    role_name: RoleName,
    actor_id: uuid.UUID,
    actor_role: str,
) -> UserOut:
    target_user = db.get(User, target_user_id)
    if target_user is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "USER_NOT_FOUND", "Target user not found.")

    role = db.scalar(select(Role).where(Role.name == role_name.value))
    if role is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "ROLE_NOT_FOUND", "Role not found.")

    existing = db.scalar(
        select(UserRole).where(UserRole.user_id == target_user_id, UserRole.role_id == role.id)
    )
    if existing is None:
        db.add(UserRole(user_id=target_user_id, role_id=role.id, assigned_by=actor_id))
        record_audit_event(
            db,
            actor_id=actor_id,
            actor_role=actor_role,
            action="ROLE_ASSIGNED",
            entity_type="user",
            entity_id=target_user_id,
            metadata={"role": role_name.value},
        )
        db.commit()
    return _build_user_out(db, target_user)


def _demo_active_for_env() -> bool:
    settings = get_settings()
    if not settings.demo_login_enabled:
        return False
    return settings.app_env != "production" or settings.allow_demo_login_in_production


def get_demo_config() -> DemoConfigOut:
    enabled = _demo_active_for_env()
    return DemoConfigOut(
        demo_login_enabled=enabled,
        roles=["recruiter", "candidate"] if enabled else [],
    )


def demo_login(
    db: Session,
    *,
    role: Literal["recruiter", "candidate"],
    client_ip: str = "unknown",
) -> tuple[AuthResponse, str]:
    settings = get_settings()
    if not _demo_active_for_env():
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "DEMO_LOGIN_DISABLED",
            "Demo login is disabled in this environment.",
        )

    if role == "recruiter":
        target_email = settings.demo_recruiter_email.lower().strip()
        desired_roles = [RoleName.RECRUITER.value, RoleName.REVIEWER.value]
        create_candidate = False
        default_name = "Demo Recruiter"
    else:
        target_email = settings.demo_candidate_email.lower().strip()
        desired_roles = [RoleName.CANDIDATE.value]
        create_candidate = True
        default_name = "Demo Candidate"

    user = db.scalar(select(User).where(User.email == target_email))
    if user is None:
        try:
            with db.begin_nested():
                user = User(
                    email=target_email,
                    password_hash=hash_password(secrets.token_urlsafe(32)),
                )
                db.add(user)
                db.flush()
                for role_name in desired_roles:
                    role_row = db.scalar(select(Role).where(Role.name == role_name))
                    if role_row is None:
                        raise AppError(
                            status.HTTP_500_INTERNAL_SERVER_ERROR,
                            "ROLE_SEED_MISSING",
                            f"Required role '{role_name}' is not seeded.",
                        )
                    db.add(UserRole(user_id=user.id, role_id=role_row.id))
                if create_candidate:
                    db.add(Candidate(user_id=user.id, full_name=default_name, email=target_email))
                db.flush()
        except IntegrityError:
            user = db.scalar(select(User).where(User.email == target_email))
            if user is None:
                raise

    if not user.is_active:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "DEMO_ACCOUNT_INACTIVE",
            "Demo user account is inactive.",
        )

    roles = _get_user_roles(db, user.id)
    if RoleName.ADMIN.value in roles:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "DEMO_ADMIN_FORBIDDEN",
            "Demo login cannot issue administrative sessions.",
        )

    login_backoff.record_success(email=target_email, client_ip=client_ip)
    raw_token, csrf_token = _create_session(db, user.id)
    record_audit_event(
        db,
        actor_id=user.id,
        actor_role=roles[0] if roles else None,
        action="LOGIN_DEMO_SUCCEEDED",
        entity_type="user",
        entity_id=user.id,
        metadata={"demo_role": role},
    )
    db.commit()
    return AuthResponse(user=_build_user_out(db, user), csrf_token=csrf_token), raw_token
