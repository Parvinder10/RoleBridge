import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.metrics import ops_metrics
from app.core.network import validate_external_http_url
from app.core.rate_limit import rate_limiter
from app.core.storage import StorageError, SupabasePrivateStorage
from app.main import create_app
from app.models.identity import RoleName
from app.modules.background_jobs.worker import wait_for_database
from tests.conftest import create_user_with_role


def _login(client: TestClient, db_session: Session, email: str, role: RoleName) -> str:
    pw = "StrongPassword123!"
    create_user_with_role(db_session, email=email, password=pw, role_name=role)
    r = client.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200
    return r.json()["csrf_token"]


def test_production_config_validation_rules() -> None:
    # Rejects default secret
    with pytest.raises(ValueError, match="APP_SECRET_KEY"):
        Settings(
            app_env="production",
            app_secret_key="dev-only-insecure-secret-change-in-production-32bytes",
            cookie_secure=True,
            cors_origins="https://app.rolebridge.example",
            allowed_hosts="api.rolebridge.example",
            database_url="postgresql+psycopg://user:real_pass@db.example:5432/rolebridge",
            storage_backend="supabase",
            supabase_url="https://proj.supabase.co",
        )

    # Rejects wildcard ALLOWED_HOSTS
    with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
        Settings(
            app_env="production",
            app_secret_key="a" * 40,
            cookie_secure=True,
            cors_origins="https://app.rolebridge.example",
            allowed_hosts="*",
            database_url="postgresql+psycopg://user:real_pass@db.example:5432/rolebridge",
            storage_backend="supabase",
            supabase_url="https://proj.supabase.co",
        )

    # Rejects SQLite DATABASE_URL in production
    with pytest.raises(ValueError, match="DATABASE_URL"):
        Settings(
            app_env="production",
            app_secret_key="a" * 40,
            cookie_secure=True,
            cors_origins="https://app.rolebridge.example",
            allowed_hosts="api.rolebridge.example",
            database_url="sqlite:///./prod.sqlite3",
            storage_backend="supabase",
            supabase_url="https://proj.supabase.co",
        )

    # Rejects unmounted local ephemeral storage in production
    with pytest.raises(ValueError, match="ephemeral storage"):
        Settings(
            app_env="production",
            app_secret_key="a" * 40,
            cookie_secure=True,
            cors_origins="https://app.rolebridge.example",
            allowed_hosts="api.rolebridge.example",
            database_url="postgresql+psycopg://user:real_pass@db.example:5432/rolebridge",
            storage_backend="local",
            allow_local_ephemeral_storage=False,
        )

    # Valid Render + Supabase + Vercel production config succeeds
    ok = Settings(
        app_env="production",
        app_secret_key="a" * 40,
        cookie_secure=True,
        cookie_samesite="none",
        cors_origins="https://app.rolebridge.example",
        allowed_hosts="api.rolebridge.example",
        database_url="postgresql+psycopg://user:real_pass@db.example:5432/rolebridge",
        storage_backend="supabase",
        supabase_url="https://proj.supabase.co",
        supabase_storage_bucket="rolebridge-private",
    )
    assert ok.storage_backend == "supabase"


def test_ssrf_protection_on_urls_and_integration_api(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket

    for unsafe in (
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:5432",
        "http://10.0.0.12/admin",
        "http://localhost:8000/api/v1/health/live",
        "https://user:pass@api.example.com",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            validate_external_http_url(unsafe)

    # DNS resolution returning private IP must be rejected cleanly (DNS rebinding guard)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))],
    )
    with pytest.raises(ValueError, match="restricted network"):
        validate_external_http_url("https://internal-alias.example.com/v1", require_https=True)

    # Public routable IP passes external URL check cleanly
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    assert (
        validate_external_http_url("https://ats.partner-example.com/v1", require_https=True)
        == "https://ats.partner-example.com/v1"
    )

    csrf = _login(client, db_session, "rec.ssrf@example.com", RoleName.RECRUITER)
    res = client.post(
        "/api/v1/integrations/connections",
        headers={"X-CSRF-Token": csrf},
        json={
            "provider_key": "ssrf_probe",
            "adapter_type": "ats_rest",
            "display_name": "Bad SSRF Target",
            "endpoint_url": "http://169.254.169.254/latest/meta-data/",
            "auth_mode": "none",
            "is_enabled": True,
        },
    )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "UNSAFE_EXTERNAL_URL"


def test_supabase_private_storage_roundtrip_and_traversal_guard(tmp_path: Path) -> None:
    store_mem: dict[str, bytes] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        key_path = request.url.path
        if request.method == "POST":
            store_mem[key_path] = request.content
            return httpx.Response(200, json={"Key": key_path})
        if request.method == "HEAD":
            lookup = key_path.replace("/object/authenticated/", "/object/")
            return httpx.Response(200 if lookup in store_mem else 404)
        if request.method == "GET":
            lookup = key_path.replace("/object/authenticated/", "/object/")
            if lookup not in store_mem:
                return httpx.Response(404)
            return httpx.Response(200, content=store_mem[lookup])
        if request.method == "DELETE":
            if key_path in store_mem:
                del store_mem[key_path]
                return httpx.Response(200, json={})
            return httpx.Response(404)
        return httpx.Response(405)

    storage = SupabasePrivateStorage(
        supabase_url="https://proj.supabase.co",
        bucket="rolebridge-private",
        prefix="resumes",
        transport=httpx.MockTransport(_handler),
    )

    with pytest.raises(StorageError):
        storage.read_bytes("../../etc/passwd")

    key = "11111111-1111-1111-1111-111111111111.pdf"
    tmp_file = tmp_path / "sample.pdf"
    tmp_file.write_bytes(b"%PDF-1.4\n%%EOF\n")
    storage.save_from_temp(tmp_file, key)
    assert not tmp_file.exists()
    assert storage.exists(key) is True
    assert storage.read_bytes(key) == b"%PDF-1.4\n%%EOF\n"
    assert storage.delete(key) is True
    assert storage.delete(key) is False


def test_operational_metrics_readiness_failure_and_rbac(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops_metrics.clear()
    _login(client, db_session, "cand.ops@example.com", RoleName.CANDIDATE)
    assert client.get("/api/v1/health/metrics").status_code == 403

    _login(client, db_session, "rec.ops@example.com", RoleName.RECRUITER)
    metrics_res = client.get("/api/v1/health/metrics")
    assert metrics_res.status_code == 200
    body = metrics_res.json()
    assert body["database_status"] == "ready"
    assert body["api"]["total_requests"] >= 2
    assert "worker_jobs" in body
    assert "password" not in metrics_res.text

    # Readiness failure returns clean 503 without leaking DB URL
    import app.modules.health.router as health_mod

    monkeypatch.setattr(
        health_mod, "check_db_health", lambda _db: (_ for _ in ()).throw(RuntimeError("pg down"))
    )
    bad_ready = client.get("/api/v1/health/ready")
    assert bad_ready.status_code == 503
    assert bad_ready.json() == {"status": "unavailable"}


def test_trusted_host_and_webhook_ai_rate_limiting(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # TrustedHostMiddleware blocks disallowed Host header cleanly
    monkeypatch.setenv("ALLOWED_HOSTS", "api.rolebridge.example,testserver")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        app_th = create_app()
        with TestClient(app_th, base_url="http://evil.attacker.test") as c_bad:
            assert c_bad.get("/api/v1/health/live").status_code == 400
        with TestClient(app_th, base_url="http://testserver") as c_ok:
            assert c_ok.get("/api/v1/health/live").status_code == 200
    finally:
        monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
        get_settings.cache_clear()

    # Rate limit on inbound webhook & AI eval endpoints
    rate_limiter.clear()
    monkeypatch.setenv("RATE_LIMIT_WEBHOOK_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_AI_MAX", "2")
    get_settings.cache_clear()
    try:
        ts = str(int(time.time()))
        for _ in range(2):
            client.post(
                "/api/v1/integrations/webhooks/missing_provider",
                content=b"{}",
                headers={"X-RoleBridge-Timestamp": ts, "X-RoleBridge-Delivery-Id": "d1"},
            )
        rl_wh = client.post(
            "/api/v1/integrations/webhooks/missing_provider",
            content=b"{}",
            headers={"X-RoleBridge-Timestamp": ts, "X-RoleBridge-Delivery-Id": "d2"},
        )
        assert rl_wh.status_code == 429
        assert "Retry-After" in rl_wh.headers

        csrf = _login(client, db_session, "rec.rl.ai@example.com", RoleName.RECRUITER)
        for _ in range(2):
            client.post(
                "/api/v1/mlops/providers/probe",
                headers={"X-CSRF-Token": csrf},
                json={"provider_key": "deterministic_local", "simulate_failure": False},
            )
        rl_ai = client.post(
            "/api/v1/mlops/providers/probe",
            headers={"X-CSRF-Token": csrf},
            json={"provider_key": "deterministic_local", "simulate_failure": False},
        )
        assert rl_ai.status_code == 429
        assert "Retry-After" in rl_ai.headers
    finally:
        monkeypatch.delenv("RATE_LIMIT_WEBHOOK_MAX", raising=False)
        monkeypatch.delenv("RATE_LIMIT_AI_MAX", raising=False)
        get_settings.cache_clear()

    from sqlalchemy.exc import OperationalError

    import app.modules.background_jobs.worker as worker_mod

    monkeypatch.setattr(
        worker_mod,
        "check_db_health",
        lambda _db: (_ for _ in ()).throw(OperationalError("stmt", {}, RuntimeError("down"))),
    )
    assert wait_for_database(max_attempts=2, retry_delay=0.01) is False


def test_cross_origin_csrf_session_endpoint_and_render_port_cmd(
    client: TestClient, db_session: Session
) -> None:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cross.origin.csrf@example.com",
            "password": "StrongPassword123!",
            "full_name": "Cross Origin Tester",
        },
    )
    assert reg.status_code == 201
    token = reg.json()["csrf_token"]

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["csrf_token"] == token

    df = (Path(__file__).resolve().parents[2] / "backend" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "${PORT:-8000}" in df


def test_import_storage_uses_supabase_backend_and_streams_csv_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.modules.ingestion.service as ing_srv

    stored_blobs: dict[str, bytes] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "POST":
            stored_blobs[path.rsplit("/", 1)[-1]] = req.content
            return httpx.Response(200, json={"Key": path})
        if req.method == "GET":
            key = path.rsplit("/", 1)[-1]
            if key in stored_blobs:
                return httpx.Response(200, content=stored_blobs[key])
            return httpx.Response(404)
        return httpx.Response(405)

    monkeypatch.setenv("STORAGE_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "rolebridge-private")
    get_settings.cache_clear()
    try:
        storage = ing_srv.get_import_storage()
        assert isinstance(storage, SupabasePrivateStorage)
        storage.transport = httpx.MockTransport(handler)
        key = "11111111-1111-4111-8111-111111111111.csv"
        tmp_csv = tmp_path / "sample.csv"
        tmp_csv.write_text("external_key,full_name\nk1,Jane Doe\n", encoding="utf-8")
        storage.save_from_temp(tmp_csv, key)
        with ing_srv._open_import_file(storage, key, "csv") as local_tmp:
            assert local_tmp.exists()
            assert "Jane Doe" in local_tmp.read_text(encoding="utf-8")
        assert not local_tmp.exists()
    finally:
        for env_k in ("STORAGE_BACKEND", "SUPABASE_URL", "SUPABASE_STORAGE_BUCKET"):
            monkeypatch.delenv(env_k, raising=False)
        get_settings.cache_clear()
