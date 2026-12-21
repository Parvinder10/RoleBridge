from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth, require_roles
from app.core.rate_limit import enforce_rate_limit, get_client_ip
from app.models.identity import RoleName
from app.modules.auth.service import (
    _build_user_out,
    assign_role_to_user,
    demo_login,
    get_demo_config,
    login_user,
    logout_session,
    register_candidate,
)
from app.schemas.auth import (
    AuthResponse,
    DemoConfigOut,
    DemoLoginRequest,
    LoginRequest,
    RegisterRequest,
    RoleAssignmentRequest,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_auth_cookies(response: Response, raw_token: str, csrf_token: str) -> None:
    settings = get_settings()
    cookie_kwargs = {
        "max_age": settings.session_ttl_seconds,
        "secure": settings.cookie_secure,
        "samesite": settings.cookie_samesite,
        "path": "/",
    }
    if settings.cookie_domain:
        cookie_kwargs["domain"] = settings.cookie_domain

    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        **cookie_kwargs,
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        httponly=False,
        **cookie_kwargs,
    )


def _clear_auth_cookies(response: Response) -> None:
    settings = get_settings()
    delete_kwargs: dict[str, object] = {
        "path": "/",
        "secure": settings.cookie_secure,
        "samesite": settings.cookie_samesite,
    }
    if settings.cookie_domain:
        delete_kwargs["domain"] = settings.cookie_domain

    response.delete_cookie(key=settings.session_cookie_name, httponly=True, **delete_kwargs)
    response.delete_cookie(key=settings.csrf_cookie_name, httponly=False, **delete_kwargs)


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    response: Response,
    _rl: None = Depends(enforce_rate_limit("auth")),
    db: Session = Depends(get_db),
) -> AuthResponse:
    auth_resp, raw_token = register_candidate(db, payload)
    _set_auth_cookies(response, raw_token, auth_resp.csrf_token)
    return auth_resp


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    _rl: None = Depends(enforce_rate_limit("auth")),
    db: Session = Depends(get_db),
) -> AuthResponse:
    auth_resp, raw_token = login_user(db, payload, client_ip=get_client_ip(request))
    _set_auth_cookies(response, raw_token, auth_resp.csrf_token)
    return auth_resp


@router.get("/demo-config", response_model=DemoConfigOut)
def demo_config() -> DemoConfigOut:
    return get_demo_config()


@router.post("/demo-login", response_model=AuthResponse)
def login_demo(
    payload: DemoLoginRequest,
    request: Request,
    response: Response,
    _rl: None = Depends(enforce_rate_limit("auth")),
    db: Session = Depends(get_db),
) -> AuthResponse:
    auth_resp, raw_token = demo_login(
        db,
        role=payload.role,
        client_ip=get_client_ip(request),
    )
    _set_auth_cookies(response, raw_token, auth_resp.csrf_token)
    return auth_resp


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> None:
    logout_session(db, auth.session, auth.primary_role)
    _clear_auth_cookies(response)


@router.get("/me", response_model=UserOut)
def me(
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> UserOut:
    out = _build_user_out(db, auth.user)
    out.csrf_token = auth.session.csrf_token
    return out


@router.post("/users/{user_id}/roles", response_model=UserOut)
def assign_role(
    user_id: UUID,
    payload: RoleAssignmentRequest,
    auth: AuthContext = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> UserOut:
    return assign_role_to_user(
        db,
        target_user_id=user_id,
        role_name=payload.role,
        actor_id=auth.user.id,
        actor_role=auth.primary_role,
    )
