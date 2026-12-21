from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import hash_password, hash_session_token, verify_password
from app.models.audit import AuditEvent
from app.models.identity import Candidate, RoleName, User, UserSession
from app.modules.audit.service import record_audit_event
from tests.conftest import create_user_with_role


def test_argon2id_hashing_and_verification() -> None:
    hashed = hash_password("MySecurePassword123!")
    assert hashed.startswith("$argon2id$")
    assert verify_password("MySecurePassword123!", hashed) is True
    assert verify_password("WrongPassword123!", hashed) is False


def test_production_config_rejects_insecure_defaults() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production", cookie_secure=False)
    with pytest.raises(ValidationError):
        Settings(app_env="production", cookie_secure=True, cors_origins="*")


def test_register_creates_separate_candidate_and_ignores_role_escalation(
    client: TestClient, db_session: Session
) -> None:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice.candidate@example.com",
            "password": "StrongPassword123!",
            "full_name": "Alice Candidate",
            "role": "ADMIN",  # Must be ignored by backend
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["user"]["roles"] == ["CANDIDATE"]
    assert data["user"]["candidate_id"] is not None

    # Duplicate registration must return 409 EMAIL_EXISTS
    dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": "ALICE.CANDIDATE@example.com",
            "password": "StrongPassword123!",
            "full_name": "Alice Duplicate",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "EMAIL_EXISTS"

    user = db_session.scalar(select(User).where(User.email == "alice.candidate@example.com"))
    assert user is not None
    assert user.password_hash != "StrongPassword123!"
    assert user.password_hash.startswith("$argon2id$")

    candidate = db_session.scalar(select(Candidate).where(Candidate.user_id == user.id))
    assert candidate is not None
    assert candidate.full_name == "Alice Candidate"


def test_login_logout_csrf_cookies_and_session_invalidation(
    client: TestClient, db_session: Session
) -> None:
    create_user_with_role(
        db_session,
        email="recruiter1@example.com",
        password="RecruiterPassword123!",
        role_name=RoleName.RECRUITER,
    )

    # Failed login
    bad = client.post(
        "/api/v1/auth/login",
        json={"email": "recruiter1@example.com", "password": "WrongPassword"},
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Successful login + verify Set-Cookie security attributes
    ok = client.post(
        "/api/v1/auth/login",
        json={"email": "recruiter1@example.com", "password": "RecruiterPassword123!"},
    )
    assert ok.status_code == 200
    set_cookies = ok.headers.get_list("set-cookie")
    session_cookie_hdr = next(c for c in set_cookies if c.startswith("rb_session="))
    assert "HttpOnly" in session_cookie_hdr
    assert "SameSite=lax" in session_cookie_hdr
    assert "Path=/" in session_cookie_hdr

    csrf_token = ok.json()["csrf_token"]
    assert "rb_session" in client.cookies

    # Mutating request without CSRF header must fail
    no_csrf = client.post("/api/v1/auth/logout")
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "CSRF_FAILED"

    # Mutating request with invalid CSRF header must fail
    bad_csrf = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "wrong-csrf"})
    assert bad_csrf.status_code == 403
    assert bad_csrf.json()["error"]["code"] == "CSRF_FAILED"

    # Logout with valid CSRF header revokes session
    logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token})
    assert logout.status_code == 204

    # Subsequent /me request fails
    me_after = client.get("/api/v1/auth/me")
    assert me_after.status_code == 401

    # Audit events logged without raw password
    events = db_session.scalars(
        select(AuditEvent).where(
            AuditEvent.action.in_(["LOGIN_FAILED", "LOGIN_SUCCEEDED", "LOGOUT"])
        )
    ).all()
    assert len(events) >= 3
    for ev in events:
        assert "RecruiterPassword123!" not in str(ev.event_metadata)


def test_expired_and_tampered_session_rejected(client: TestClient, db_session: Session) -> None:
    user = create_user_with_role(
        db_session,
        email="expired.user@example.com",
        password="ExpiredPassword123!",
        role_name=RoleName.CANDIDATE,
    )
    raw_token = "expired-raw-token-value"
    db_session.add(
        UserSession(
            user_id=user.id,
            token_hash=hash_session_token(raw_token),
            csrf_token="csrf-123",
            expires_at=datetime.now(UTC) - timedelta(minutes=5),
        )
    )
    db_session.commit()

    client.cookies.set("rb_session", raw_token)
    assert client.get("/api/v1/auth/me").status_code == 401

    client.cookies.set("rb_session", "completely-tampered-token")
    assert client.get("/api/v1/auth/me").status_code == 401


def test_rbac_boundaries_reviewer_recruiter_admin(client: TestClient, db_session: Session) -> None:
    admin = create_user_with_role(
        db_session,
        email="admin@example.com",
        password="AdminPassword123!",
        role_name=RoleName.ADMIN,
    )
    reviewer = create_user_with_role(
        db_session,
        email="reviewer@example.com",
        password="ReviewerPassword123!",
        role_name=RoleName.REVIEWER,
    )
    target = create_user_with_role(
        db_session,
        email="target.user@example.com",
        password="TargetPassword123!",
        role_name=RoleName.CANDIDATE,
    )

    # Candidate cannot assign roles or view audit events
    login_cand = client.post(
        "/api/v1/auth/login",
        json={"email": "target.user@example.com", "password": "TargetPassword123!"},
    )
    cand_csrf = login_cand.json()["csrf_token"]

    assign_forbidden = client.post(
        f"/api/v1/auth/users/{target.id}/roles",
        json={"role": "ADMIN"},
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert assign_forbidden.status_code == 403
    assert client.get("/api/v1/audit/events").status_code == 403

    # Reviewer can list jobs but cannot create jobs or view audit events
    login_rev = client.post(
        "/api/v1/auth/login",
        json={"email": "reviewer@example.com", "password": "ReviewerPassword123!"},
    )
    rev_csrf = login_rev.json()["csrf_token"]
    assert client.get("/api/v1/jobs").status_code == 200
    assert (
        client.post(
            "/api/v1/jobs",
            json={
                "title": "Unauthorized Job",
                "description_text": "Reviewer should not be able to create jobs.",
            },
            headers={"X-CSRF-Token": rev_csrf},
        ).status_code
        == 403
    )
    assert client.get("/api/v1/audit/events").status_code == 403

    # Admin can assign REVIEWER role and view audit events
    login_admin = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.com", "password": "AdminPassword123!"},
    )
    admin_csrf = login_admin.json()["csrf_token"]

    assign_ok = client.post(
        f"/api/v1/auth/users/{target.id}/roles",
        json={"role": "REVIEWER"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert assign_ok.status_code == 200
    assert "REVIEWER" in assign_ok.json()["roles"]

    audit_ok = client.get("/api/v1/audit/events")
    assert audit_ok.status_code == 200
    assert any(e["action"] == "ROLE_ASSIGNED" for e in audit_ok.json())
    assert admin.id is not None and reviewer.id is not None


def test_audit_metadata_redacts_sensitive_keys(db_session: Session) -> None:
    ev = record_audit_event(
        db_session,
        actor_id=None,
        actor_role=None,
        action="TEST_REDACTION",
        entity_type="test",
        entity_id="1",
        metadata={
            "password": "secret-password",
            "token": "secret-token",
            "safe_field": "visible",
        },
    )
    db_session.commit()
    assert ev.event_metadata["password"] == "[REDACTED]"
    assert ev.event_metadata["token"] == "[REDACTED]"
    assert ev.event_metadata["safe_field"] == "visible"


def test_logout_deletes_cookies_with_matching_attributes(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    create_user_with_role(
        db_session,
        email="cookie.test@example.com",
        password="CookiePassword123!",
        role_name=RoleName.CANDIDATE,
    )

    # Case 1: COOKIE_DOMAIN unset
    monkeypatch.delenv("COOKIE_DOMAIN", raising=False)
    get_settings.cache_clear()
    login1 = client.post(
        "/api/v1/auth/login",
        json={"email": "cookie.test@example.com", "password": "CookiePassword123!"},
    )
    assert login1.status_code == 200
    csrf1 = login1.json()["csrf_token"]

    logout1 = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf1})
    assert logout1.status_code == 204
    del_headers1 = logout1.headers.get_list("set-cookie")
    sess_del1 = next(h for h in del_headers1 if h.startswith("rb_session="))
    csrf_del1 = next(h for h in del_headers1 if h.startswith("rb_csrf="))
    assert "Max-Age=0" in sess_del1 and "Path=/" in sess_del1 and "HttpOnly" in sess_del1
    assert "SameSite=lax" in sess_del1 and "Domain=" not in sess_del1
    assert "Max-Age=0" in csrf_del1 and "Path=/" in csrf_del1 and "SameSite=lax" in csrf_del1

    # Case 2: COOKIE_DOMAIN configured (use matching host base_url so httpx sends domain cookie)
    try:
        monkeypatch.setenv("COOKIE_DOMAIN", ".example.com")
        get_settings.cache_clear()
        with TestClient(client.app, base_url="http://app.example.com") as domain_client:
            login2 = domain_client.post(
                "/api/v1/auth/login",
                json={"email": "cookie.test@example.com", "password": "CookiePassword123!"},
            )
            assert login2.status_code == 200
            csrf2 = login2.json()["csrf_token"]

            logout2 = domain_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf2})
            assert logout2.status_code == 204
            del_headers2 = logout2.headers.get_list("set-cookie")
            sess_del2 = next(h for h in del_headers2 if h.startswith("rb_session="))
            csrf_del2 = next(h for h in del_headers2 if h.startswith("rb_csrf="))
            assert (
                "Domain=.example.com" in sess_del2
                and "Max-Age=0" in sess_del2
                and "Path=/" in sess_del2
            )
            assert (
                "Domain=.example.com" in csrf_del2
                and "Max-Age=0" in csrf_del2
                and "Path=/" in csrf_del2
            )
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_demo_login_respects_config_and_forbids_admin(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    # Disabled by default
    cfg_off = client.get("/api/v1/auth/demo-config")
    assert cfg_off.status_code == 200
    assert cfg_off.json()["demo_login_enabled"] is False
    denied = client.post("/api/v1/auth/demo-login", json={"role": "recruiter"})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "DEMO_LOGIN_DISABLED"

    # Enable demo login for non-admin demo roles only
    monkeypatch.setenv("DEMO_LOGIN_ENABLED", "true")
    monkeypatch.setenv("DEMO_RECRUITER_EMAIL", "demo.rec@example.com")
    monkeypatch.setenv("DEMO_CANDIDATE_EMAIL", "demo.cand@example.com")
    get_settings.cache_clear()
    try:
        cfg_on = client.get("/api/v1/auth/demo-config")
        assert cfg_on.status_code == 200
        assert cfg_on.json()["demo_login_enabled"] is True

        rec = client.post("/api/v1/auth/demo-login", json={"role": "recruiter"})
        assert rec.status_code == 200
        rec_data = rec.json()
        assert set(rec_data["user"]["roles"]) == {"RECRUITER", "REVIEWER"}
        assert "ADMIN" not in rec_data["user"]["roles"]

        cand = client.post("/api/v1/auth/demo-login", json={"role": "candidate"})
        assert cand.status_code == 200
        cand_data = cand.json()
        assert cand_data["user"]["roles"] == ["CANDIDATE"]
        assert cand_data["user"]["candidate_id"] is not None

        # Reject invalid admin role input
        bad_role = client.post("/api/v1/auth/demo-login", json={"role": "admin"})
        assert bad_role.status_code == 400

        # Defense-in-depth: refuse if configured demo account ever holds ADMIN
        admin_demo = create_user_with_role(
            db_session,
            email="admin.demo@example.com",
            password="StrongPassword123!",
            role_name=RoleName.ADMIN,
        )
        monkeypatch.setenv("DEMO_RECRUITER_EMAIL", admin_demo.email)
        get_settings.cache_clear()
        blocked = client.post("/api/v1/auth/demo-login", json={"role": "recruiter"})
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "DEMO_ADMIN_FORBIDDEN"
    finally:
        for key in ("DEMO_LOGIN_ENABLED", "DEMO_RECRUITER_EMAIL", "DEMO_CANDIDATE_EMAIL"):
            monkeypatch.delenv(key, raising=False)
        get_settings.cache_clear()


def test_demo_login_production_guard_and_cross_tenant_rejection(
    client: TestClient, db_session: Session, monkeypatch
) -> None:
    from app.core.rate_limit import rate_limiter

    rate_limiter.clear()

    # Production settings reject DEMO_LOGIN_ENABLED=true without explicit opt-in flag
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            app_secret_key="b" * 64,
            database_url="postgresql+psycopg://user:secret@db.example:5432/rolebridge",
            cookie_secure=True,
            cors_origins="https://app.example.com",
            allowed_hosts="api.example.com",
            storage_backend="supabase",
            supabase_url="https://proj.supabase.co",
            supabase_service_role_key="service-role-secret",
            demo_login_enabled=True,
            allow_demo_login_in_production=False,
        )

    # Explicit opt-in allows production demo login on isolated sandboxes
    prod_demo_opt_in = Settings(
        app_env="production",
        app_secret_key="b" * 64,
        database_url="postgresql+psycopg://user:secret@db.example:5432/rolebridge",
        cookie_secure=True,
        cors_origins="https://app.example.com",
        allowed_hosts="api.example.com",
        storage_backend="supabase",
        supabase_url="https://proj.supabase.co",
        supabase_service_role_key="service-role-secret",
        demo_login_enabled=True,
        allow_demo_login_in_production=True,
    )
    assert prod_demo_opt_in.demo_login_enabled is True
    assert prod_demo_opt_in.allow_demo_login_in_production is True

    # Even if demo_login_enabled=True in production without allow_demo_login_in_production,
    # runtime endpoints deny demo sessions and config reports disabled.
    prod_settings = Settings.model_construct(
        app_env="production",
        app_secret_key="b" * 64,
        database_url="postgresql+psycopg://user:secret@db.example:5432/rolebridge",
        cookie_secure=True,
        cors_origins="https://app.example.com",
        allowed_hosts="testserver",
        storage_backend="supabase",
        supabase_url="https://proj.supabase.co",
        supabase_service_role_key="service-role-secret",
        demo_login_enabled=True,
        allow_demo_login_in_production=False,
        organization_tenant_key="default",
        demo_recruiter_email="demo.recruiter@rolebridge.demo",
        demo_candidate_email="demo.candidate@rolebridge.demo",
    )
    monkeypatch.setattr("app.modules.auth.service.get_settings", lambda: prod_settings)
    assert client.get("/api/v1/auth/demo-config").json()["demo_login_enabled"] is False
    denied = client.post("/api/v1/auth/demo-login", json={"role": "recruiter"})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "DEMO_LOGIN_DISABLED"

    # Mismatched client X-Tenant-Key headers are rejected globally (403 CROSS_TENANT_ACCESS_DENIED)
    rec = create_user_with_role(
        db_session,
        email="rec.tenant@example.com",
        password="StrongPassword123!",
        role_name=RoleName.RECRUITER,
    )
    login = client.post(
        "/api/v1/auth/login",
        json={"email": rec.email, "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    csrf = login.cookies.get("rb_csrf")

    for method, url, payload in (
        ("GET", "/api/v1/jobs", None),
        ("GET", "/api/v1/workspace/records", None),
        ("GET", "/api/v1/integrations/contracts", None),
        ("GET", "/api/v1/imports", None),
        ("GET", "/api/v1/mlops/overview", None),
        ("POST", "/api/v1/search/candidates", {"query": "Python", "mode": "lexical"}),
    ):
        headers = {"X-Tenant-Key": "other_org"}
        if method == "POST":
            headers["X-CSRF-Token"] = csrf
        resp = client.request(method, url, headers=headers, json=payload)
        assert resp.status_code == 403, f"Expected 403 on {url}, got {resp.status_code}"
        assert resp.json()["error"]["code"] == "CROSS_TENANT_ACCESS_DENIED"

    assert (
        client.get("/api/v1/workspace/records", headers={"X-Tenant-Key": "default"}).status_code
        == 200
    )


def test_demo_login_rate_limit_session_revocation_and_no_secret_leak(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.rate_limit import rate_limiter

    monkeypatch.setenv("DEMO_LOGIN_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_AUTH_MAX", "2")
    get_settings.cache_clear()
    rate_limiter.clear()
    try:
        d1 = client.post("/api/v1/auth/demo-login", json={"role": "recruiter"})
        assert d1.status_code == 200
        assert "password_hash" not in d1.text
        d1_csrf = d1.json()["csrf_token"]
        assert client.get("/api/v1/background-jobs").status_code == 403
        lo_res = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": d1_csrf})
        assert lo_res.status_code == 204
        assert client.get("/api/v1/auth/me").status_code == 401

        d2 = client.post("/api/v1/auth/demo-login", json={"role": "candidate"})
        assert d2.status_code == 200
        d3 = client.post("/api/v1/auth/demo-login", json={"role": "candidate"})
        assert d3.status_code == 429
        assert "Retry-After" in d3.headers
    finally:
        monkeypatch.delenv("DEMO_LOGIN_ENABLED", raising=False)
        monkeypatch.delenv("RATE_LIMIT_AUTH_MAX", raising=False)
        get_settings.cache_clear()
        rate_limiter.clear()
