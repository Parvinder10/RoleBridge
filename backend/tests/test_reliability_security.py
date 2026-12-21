import io
import json
import logging
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import create_db_engine
from app.core.rate_limit import get_client_ip
from app.main import create_app
from app.models.identity import RoleName
from tests.conftest import create_user_with_role


def test_security_headers_and_hsts_when_cookie_secure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    res = client.get("/api/v1/health/live")
    assert res.status_code == 200
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in res.headers["Permissions-Policy"]
    assert "X-Request-ID" in res.headers
    assert "Strict-Transport-Security" not in res.headers

    monkeypatch.setenv("COOKIE_SECURE", "true")
    get_settings.cache_clear()
    try:
        res_tls = client.get("/api/v1/health/live")
        assert res_tls.status_code == 200
        assert "max-age=31536000" in res_tls.headers["Strict-Transport-Security"]
    finally:
        monkeypatch.delenv("COOKIE_SECURE", raising=False)
        get_settings.cache_clear()


def test_unhandled_exception_returns_structured_500_with_request_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app()
    boom_router = APIRouter()

    @boom_router.get("/api/v1/_test_boom")
    def _boom() -> None:
        raise RuntimeError("sensitive_db_connection_string_should_never_leak")

    app.include_router(boom_router)

    with caplog.at_level(logging.ERROR, logger="rolebridge.errors"):
        with TestClient(app, raise_server_exceptions=False) as c:
            res = c.get("/api/v1/_test_boom")

    assert res.status_code == 500
    body = res.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert body["error"]["request_id"] == res.headers["X-Request-ID"]
    assert "sensitive_db_connection_string_should_never_leak" not in res.text


def test_request_summary_logging_excludes_sensitive_data(
    client: TestClient,
    db_session: Session,
) -> None:
    email = f"logcheck.{uuid.uuid4().hex[:6]}@example.com"
    password = "VerySecretPassword123!"
    create_user_with_role(db_session, email=email, password=password, role_name=RoleName.CANDIDATE)

    from app.core.logging import JsonFormatter

    captured: list[logging.LogRecord] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    access_logger = logging.getLogger("rolebridge.access")
    handler = _ListHandler()
    access_logger.addHandler(handler)
    try:
        res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert res.status_code == 200
    finally:
        access_logger.removeHandler(handler)

    assert len(captured) >= 1
    formatted = JsonFormatter().format(captured[-1])
    parsed = json.loads(formatted)
    assert parsed["method"] == "POST"
    assert parsed["path"] == "/api/v1/auth/login"
    assert parsed["status_code"] == 200
    assert isinstance(parsed["latency_ms"], float)
    assert "request_id" in parsed
    assert password not in formatted
    assert email not in formatted


def test_trusted_proxy_ip_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    # Untrusted peer cannot spoof X-Forwarded-For
    req_untrusted = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.99"),
        headers={"X-Forwarded-For": "198.51.100.1"},
    )
    assert get_client_ip(req_untrusted) == "203.0.113.99"

    # Trusted proxy resolves right-most untrusted hop
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.1, 10.0.0.2")
    get_settings.cache_clear()
    try:
        req_trusted = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.1"),
            headers={"X-Forwarded-For": "198.51.100.5, 10.0.0.2"},
        )
        assert get_client_ip(req_trusted) == "198.51.100.5"
    finally:
        monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
        get_settings.cache_clear()


    # Trusted proxy CIDR resolves right-most untrusted valid hop and rejects malformed values
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.0/8, 172.16.0.0/12")
    get_settings.cache_clear()
    try:
        req_cidr = SimpleNamespace(
            client=SimpleNamespace(host="10.31.95.117"),
            headers={"X-Forwarded-For": "not-an-ip, 198.51.100.42, 172.16.0.10"},
        )
        assert get_client_ip(req_cidr) == "198.51.100.42"
    finally:
        monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
        get_settings.cache_clear()


def test_access_log_redacts_sensitive_query_params_and_silences_uvicorn_access(
    client: TestClient,
) -> None:
    from app.core.logging import JsonFormatter

    captured: list[logging.LogRecord] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    access_logger = logging.getLogger("rolebridge.access")
    handler = _ListHandler()
    access_logger.addHandler(handler)
    try:
        res = client.get(
            "/api/v1/health/live?limit=25&token=secret999&email=alice@example.com&search=Alice"
        )
        assert res.status_code == 200
    finally:
        access_logger.removeHandler(handler)

    formatted = JsonFormatter().format(captured[-1])
    parsed = json.loads(formatted)
    assert parsed["path"] == "/api/v1/health/live"
    assert "limit=25" in parsed["query"]
    assert "token=[REDACTED]" in parsed["query"]
    assert "email=[REDACTED]" in parsed["query"]
    assert "search=[REDACTED]" in parsed["query"]
    assert "secret999" not in formatted
    assert "alice@example.com" not in formatted
    assert "Alice" not in formatted
    assert logging.getLogger("uvicorn.access").disabled is True


def test_rate_limiting_with_retry_after_on_auth_upload_and_search(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RATE_LIMIT_AUTH_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_UPLOAD_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_SEARCH_MAX", "1")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "rl_store"))
    get_settings.cache_clear()

    try:
        # 1. Auth rate limit
        r1 = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "WrongPassword123!"},
        )
        assert r1.status_code == 401
        r2 = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "WrongPassword123!"},
        )
        assert r2.status_code == 401
        r3 = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "WrongPassword123!"},
        )
        assert r3.status_code == 429
        assert r3.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert int(r3.headers["Retry-After"]) >= 1

        # 2. Search rate limit
        from app.core.rate_limit import rate_limiter

        rate_limiter.clear()
        rec_email = f"rec.rl.{uuid.uuid4().hex[:6]}@example.com"
        create_user_with_role(
            db_session, email=rec_email, password="StrongPassword123!", role_name=RoleName.RECRUITER
        )
        login = client.post(
            "/api/v1/auth/login",
            json={"email": rec_email, "password": "StrongPassword123!"},
        )
        csrf = login.json()["csrf_token"]
        s1 = client.post(
            "/api/v1/search/candidates",
            json={"query_text": "Python"},
            headers={"X-CSRF-Token": csrf},
        )
        assert s1.status_code == 200
        s2 = client.post(
            "/api/v1/search/candidates",
            json={"query_text": "Python"},
            headers={"X-CSRF-Token": csrf},
        )
        assert s2.status_code == 429
        assert "Retry-After" in s2.headers

        # 3. Upload rate limit
        rate_limiter.clear()
        cand_email = f"cand.rl.{uuid.uuid4().hex[:6]}@example.com"
        c_reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": cand_email,
                "password": "StrongPassword123!",
                "full_name": "Rate Limit Candidate",
            },
        )
        assert c_reg.status_code == 201
        c_csrf = c_reg.json()["csrf_token"]
        bad_file = io.BytesIO(b"not a pdf")
        u1 = client.post(
            "/api/v1/resumes",
            files={"file": ("bad.txt", bad_file, "text/plain")},
            headers={"X-CSRF-Token": c_csrf},
        )
        assert u1.status_code == 400
        u2 = client.post(
            "/api/v1/resumes",
            files={"file": ("bad2.txt", io.BytesIO(b"x"), "text/plain")},
            headers={"X-CSRF-Token": c_csrf},
        )
        assert u2.status_code == 429
    finally:
        for key in (
            "RATE_LIMIT_AUTH_MAX",
            "RATE_LIMIT_UPLOAD_MAX",
            "RATE_LIMIT_SEARCH_MAX",
            "RATE_LIMIT_WINDOW_SECONDS",
        ):
            monkeypatch.delenv(key, raising=False)
        get_settings.cache_clear()


def test_login_backoff_and_legitimate_recovery(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = f"lockout.{uuid.uuid4().hex[:6]}@example.com"
    password = "StrongPassword123!"
    create_user_with_role(db_session, email=email, password=password, role_name=RoleName.CANDIDATE)

    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    monkeypatch.setenv("LOGIN_LOCKOUT_SECONDS", "1")
    get_settings.cache_clear()
    try:
        assert (
            client.post(
                "/api/v1/auth/login", json={"email": email, "password": "Wrong1!"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/auth/login", json={"email": email, "password": "Wrong2!"}
            ).status_code
            == 401
        )
        locked = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert locked.status_code == 429
        assert locked.json()["error"]["code"] == "ACCOUNT_TEMPORARILY_LOCKED"
        assert int(locked.headers["Retry-After"]) >= 1

        # Wait for temporary backoff to expire, then legitimate login succeeds & clears counter
        time.sleep(1.1)
        recovered = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert recovered.status_code == 200
    finally:
        for key in ("RATE_LIMIT_ENABLED", "LOGIN_MAX_FAILURES", "LOGIN_LOCKOUT_SECONDS"):
            monkeypatch.delenv(key, raising=False)
        get_settings.cache_clear()


def test_db_pool_timeout_config_and_container_hardening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "8")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "4")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "15")
    monkeypatch.setenv("DB_POOL_RECYCLE", "900")
    monkeypatch.setenv("DB_STATEMENT_TIMEOUT_MS", "5000")
    get_settings.cache_clear()
    try:
        eng = create_db_engine("postgresql+psycopg://user:pass@localhost:5432/rolebridge")
        assert eng.pool.size() == 8
        assert eng.pool._max_overflow == 4
        assert eng.pool._timeout == 15
        eng.dispose()
    finally:
        for key in (
            "DB_POOL_SIZE",
            "DB_MAX_OVERFLOW",
            "DB_POOL_TIMEOUT",
            "DB_POOL_RECYCLE",
            "DB_STATEMENT_TIMEOUT_MS",
        ):
            monkeypatch.delenv(key, raising=False)
        get_settings.cache_clear()

    root = Path(__file__).resolve().parent.parent.parent
    backend_df = (root / "backend" / "Dockerfile").read_text(encoding="utf-8")
    frontend_df = (root / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    compose_yml = (root / "docker-compose.yml").read_text(encoding="utf-8")

    assert "USER appuser" in backend_df
    assert "--timeout-graceful-shutdown" in backend_df
    assert "--no-access-log" in backend_df
    assert "alembic upgrade head" not in backend_df
    assert "USER nextjs" in frontend_df
    assert "migrate:" in compose_yml
    assert "condition: service_completed_successfully" in compose_yml
