import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.data_workspace import TalentRecord
from app.models.identity import RoleName
from app.models.integrations import DataLineageEvent, IntegrationConnection, WebhookDelivery
from app.modules.integrations.adapters import IntegrationAdapterError, ResilientHttpAdapter
from app.modules.integrations.service import check_or_sync_integration
from tests.conftest import create_user_with_role


def _login(client: TestClient, db_session: Session, email: str, role: RoleName) -> tuple[str, str]:
    pw = "StrongPassword123!"
    user = create_user_with_role(db_session, email=email, password=pw, role_name=role)
    r = client.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200
    return r.json()["csrf_token"], str(user.id)


def _sign_webhook(secret: str, ts: int, raw_body: bytes) -> str:
    msg = f"{ts}.".encode() + raw_body
    return "sha256=" + hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def test_default_contracts_and_compatibility_evolution(
    client: TestClient, db_session: Session
) -> None:
    csrf, _ = _login(client, db_session, "rec.contracts@example.com", RoleName.RECRUITER)
    headers = {"X-CSRF-Token": csrf}

    list_res = client.get("/api/v1/integrations/contracts")
    assert list_res.status_code == 200
    contracts = list_res.json()
    entity_types = {c["entity_type"] for c in contracts}
    assert {"candidate", "job", "application", "skill", "credential", "evidence"}.issubset(
        entity_types
    )

    candidate_v1 = next(c for c in contracts if c["entity_type"] == "candidate")
    base_fields = dict(candidate_v1["schema_json"]["fields"])

    # Breaking evolution under BACKWARD: adding a required non-nullable field
    breaking_fields = {
        **base_fields,
        "work_auth": {"field_type": "string", "required": True, "nullable": False, "unique": False},
    }
    compat_bad = client.post(
        "/api/v1/integrations/contracts/compatibility",
        headers=headers,
        json={
            "entity_type": "candidate",
            "compatibility_mode": "BACKWARD",
            "fields": breaking_fields,
        },
    )
    assert compat_bad.status_code == 200
    assert compat_bad.json()["compatible"] is False
    assert any("work_auth" in msg for msg in compat_bad.json()["breaking_changes"])

    # Publishing breaking change must return 409 Conflict
    pub_bad = client.post(
        "/api/v1/integrations/contracts",
        headers=headers,
        json={
            "entity_type": "candidate",
            "compatibility_mode": "BACKWARD",
            "description": "Breaking v2",
            "fields": breaking_fields,
        },
    )
    assert pub_bad.status_code == 409
    assert pub_bad.json()["error"]["code"] == "BREAKING_CONTRACT_CHANGE"

    # Compatible BACKWARD evolution: add optional nullable field
    compat_fields = {
        **base_fields,
        "source_system": {
            "field_type": "string",
            "required": False,
            "nullable": True,
            "unique": False,
        },
    }
    # STRICT mode rejects non-exact addition cleanly
    strict_check = client.post(
        "/api/v1/integrations/contracts/compatibility",
        headers=headers,
        json={
            "entity_type": "candidate",
            "compatibility_mode": "STRICT",
            "fields": compat_fields,
        },
    )
    assert strict_check.status_code == 200
    assert strict_check.json()["compatible"] is False

    pub_ok = client.post(
        "/api/v1/integrations/contracts",
        headers=headers,
        json={
            "entity_type": "candidate",
            "compatibility_mode": "BACKWARD",
            "description": "Add optional source_system metadata",
            "fields": compat_fields,
        },
    )
    assert pub_ok.status_code == 201
    assert pub_ok.json()["version"] == candidate_v1["version"] + 1


def test_contract_validation_and_ingestion_schema_overrides(
    client: TestClient, db_session: Session
) -> None:
    csrf, _ = _login(client, db_session, "rec.val@example.com", RoleName.RECRUITER)
    headers = {"X-CSRF-Token": csrf}

    # Contract record validation for invalid type, bounds, missing required, enum, duplicate
    val_res = client.post(
        "/api/v1/integrations/contracts/validate",
        headers=headers,
        json={
            "entity_type": "candidate",
            "records": [
                {
                    "external_key": "k1",
                    "full_name": "Valid User",
                    "years_experience": 5,
                    "skills": ["Python"],
                },
                {
                    "external_key": "k1",
                    "full_name": "",
                    "years_experience": 120,
                    "skills": "not-an-array",
                },
            ],
        },
    )
    assert val_res.status_code == 200
    vbody = val_res.json()
    assert vbody["valid_count"] == 1
    assert vbody["invalid_count"] == 1
    issue_codes = {i["code"] for i in vbody["issues"]}
    assert {
        "DUPLICATE_UNIQUE_KEY",
        "REQUIRED_FIELD_MISSING",
        "ABOVE_MAXIMUM",
        "TYPE_MISMATCH",
    }.issubset(issue_codes)

    job_bad = client.post(
        "/api/v1/integrations/contracts/validate",
        headers=headers,
        json={
            "entity_type": "job",
            "records": [{"title": "Architect", "status": "bogus_status"}],
        },
    )
    assert job_bad.status_code == 200
    assert job_bad.json()["issues"][0]["code"] == "INVALID_ENUM_VALUE"

    # CSV upload + schema_overrides during dry-run validate and execute
    csv_bytes = (
        b"external_key,full_name,email,years_experience,skills\n"
        b"CSV-OK,Alice Contract,alice.contract@example.com,5,Python\n"
        b"CSV-BAD-NO-EMAIL,Bob NoEmail,,4,Python\n"
        b"CSV-BAD-YRS,Cara Junior,cara@example.com,1,Python\n"
    )
    prev = client.post(
        "/api/v1/imports/preview",
        headers=headers,
        files={"file": ("contract_batch.csv", csv_bytes, "text/csv")},
    )
    assert prev.status_code == 201
    import_id = prev.json()["id"]

    overrides = {
        "email": {"field_type": "string", "required": True, "nullable": False},
        "years_experience": {
            "field_type": "number",
            "required": False,
            "nullable": True,
            "min_value": 2,
        },
    }
    dry_run = client.post(
        f"/api/v1/imports/{import_id}/validate",
        headers=headers,
        json={"schema_overrides": overrides, "critical_error_ratio": 0.9},
    )
    assert dry_run.status_code == 200
    assert dry_run.json()["valid_rows"] == 1
    assert dry_run.json()["invalid_rows"] == 2

    exec_res = client.post(
        f"/api/v1/imports/{import_id}/execute",
        headers=headers,
        json={
            "schema_overrides": overrides,
            "critical_error_ratio": 0.9,
            "sync_talent_graph": False,
            "run_immediately": True,
        },
    )
    assert exec_res.status_code == 202
    ebody = exec_res.json()
    assert ebody["status"] == "COMPLETED_WITH_ERRORS"
    assert ebody["inserted_rows"] == 1
    assert ebody["failed_rows"] == 2

    lineage_res = client.get(f"/api/v1/integrations/lineage?source_id={import_id}")
    assert lineage_res.status_code == 200
    evs = lineage_res.json()
    assert len(evs) == 1
    assert evs[0]["transformation_stage"] == "NORMALIZED"
    assert evs[0]["metadata_json"]["schema_overrides_applied"] is True


def test_resilient_http_adapter_retries_pagination_and_secret_safety(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"count": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        assert request.headers.get("Authorization") == "Bearer test-api-token"
        if calls["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.01"}, json={"error": "rate"})
        if calls["count"] == 2:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"external_key": "ats-1", "full_name": "Page One", "skills": ["Python"]}
                    ],
                    "next_cursor": "page2",
                },
            )
        return httpx.Response(
            200,
            json={
                "items": [
                    {"external_key": "ats-2", "full_name": "Page Two", "skills": ["FastAPI"]}
                ],
                "next_cursor": None,
            },
        )

    transport = httpx.MockTransport(_handler)
    adapter = ResilientHttpAdapter(
        provider_key="ats_mock",
        base_url="https://ats.example.test",
        max_retries=2,
        transport=transport,
    )
    items = adapter.fetch_paginated_items(
        "/candidates", headers={"Authorization": "Bearer test-api-token"}
    )
    assert [it["external_key"] for it in items] == ["ats-1", "ats-2"]
    assert calls["count"] == 3

    # Timeout failure raises structured IntegrationAdapterError
    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    timeout_adapter = ResilientHttpAdapter(
        provider_key="ats_timeout",
        base_url="https://ats.example.test",
        max_retries=1,
        transport=httpx.MockTransport(_timeout_handler),
    )
    with pytest.raises(IntegrationAdapterError) as exc_info:
        timeout_adapter.request_json("GET", "/candidates")
    assert exc_info.value.code == "ADAPTER_TIMEOUT"

    # check_or_sync_integration with missing secret env var -> MISSING_CREDENTIALS
    user = create_user_with_role(
        db_session,
        email="rec.sync@example.com",
        password="StrongPassword123!",
        role_name=RoleName.RECRUITER,
    )
    conn = IntegrationConnection(
        provider_key="ats_sync_test",
        adapter_type="ats_rest",
        display_name="ATS Sync Test",
        endpoint_url="https://ats.example.test",
        auth_mode="bearer_env",
        secret_env_var="RB_TEST_ATS_TOKEN",
        is_enabled=True,
        last_status="UNCONFIGURED",
        created_by=user.id,
    )
    db_session.add(conn)
    db_session.commit()

    monkeypatch.delenv("RB_TEST_ATS_TOKEN", raising=False)
    missing = check_or_sync_integration(
        db_session,
        provider_key="ats_sync_test",
        actor_id=user.id,
        actor_role="RECRUITER",
    )
    assert missing["status"] == "MISSING_CREDENTIALS"

    # When env secret is configured, sync ingests records and logs lineage cleanly
    calls["count"] = 0
    monkeypatch.setenv("RB_TEST_ATS_TOKEN", "test-api-token")
    synced = check_or_sync_integration(
        db_session,
        provider_key="ats_sync_test",
        actor_id=user.id,
        actor_role="RECRUITER",
        transport=httpx.MockTransport(_handler),
    )
    assert synced["status"] == "SYNCED"
    assert synced["ingested_count"] == 2
    assert (
        db_session.scalar(select(TalentRecord).where(TalentRecord.external_key == "ats-1"))
        is not None
    )
    assert "test-api-token" not in (conn.endpoint_url or "")
    assert "test-api-token" not in json.dumps(conn.config_json)


def test_signed_webhook_hmac_replay_contract_and_rbac(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin_csrf, _ = _login(client, db_session, "admin.int@example.com", RoleName.ADMIN)
    admin_headers = {"X-CSRF-Token": admin_csrf}

    secret_val = "whsec_rolebridge_super_secret"
    monkeypatch.setenv("RB_WEBHOOK_TEST_SECRET", secret_val)

    conn_res = client.post(
        "/api/v1/integrations/connections",
        headers=admin_headers,
        json={
            "provider_key": "lever_hook",
            "adapter_type": "webhook_inbound",
            "display_name": "Lever Webhook",
            "auth_mode": "hmac_webhook",
            "secret_env_var": "RB_WEBHOOK_TEST_SECRET",
            "is_enabled": True,
        },
    )
    assert conn_res.status_code == 201
    assert conn_res.json()["secret_configured"] is True
    assert secret_val not in conn_res.text

    now_ts = int(time.time())
    valid_body = json.dumps(
        {
            "event_type": "candidate.created",
            "records": [
                {
                    "external_key": "wh-cand-1",
                    "full_name": "Webhook Candidate",
                    "skills": ["Python"],
                }
            ],
        }
    ).encode("utf-8")

    # 1. Invalid HMAC signature -> 401 and audit row recorded
    bad_sig_res = client.post(
        "/api/v1/integrations/webhooks/lever_hook",
        content=valid_body,
        headers={
            "Content-Type": "application/json",
            "X-RoleBridge-Signature": "sha256=deadbeef",
            "X-RoleBridge-Timestamp": str(now_ts),
            "X-RoleBridge-Delivery-Id": "dlv-bad-sig",
        },
    )
    assert bad_sig_res.status_code == 401
    assert bad_sig_res.json()["error"]["code"] == "INVALID_WEBHOOK_SIGNATURE"

    # 2. Expired timestamp (>300s skew) -> 401
    old_ts = now_ts - 600
    old_res = client.post(
        "/api/v1/integrations/webhooks/lever_hook",
        content=valid_body,
        headers={
            "Content-Type": "application/json",
            "X-RoleBridge-Signature": _sign_webhook(secret_val, old_ts, valid_body),
            "X-RoleBridge-Timestamp": str(old_ts),
            "X-RoleBridge-Delivery-Id": "dlv-expired",
        },
    )
    assert old_res.status_code == 401
    assert old_res.json()["error"]["code"] == "WEBHOOK_TIMESTAMP_EXPIRED"

    # 3. Valid signature + invalid contract payload -> REJECTED without ingestion
    bad_payload = json.dumps(
        {"event_type": "candidate.created", "records": [{"external_key": "bad-1", "full_name": ""}]}
    ).encode("utf-8")
    rej_res = client.post(
        "/api/v1/integrations/webhooks/lever_hook",
        content=bad_payload,
        headers={
            "Content-Type": "application/json",
            "X-RoleBridge-Signature": _sign_webhook(secret_val, now_ts, bad_payload),
            "X-RoleBridge-Timestamp": str(now_ts),
            "X-RoleBridge-Delivery-Id": "dlv-bad-contract",
        },
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["status"] == "REJECTED"
    assert rej_res.json()["records_affected"] == 0

    # 4. Valid signed delivery + replay idempotency
    ok_headers = {
        "Content-Type": "application/json",
        "X-RoleBridge-Signature": _sign_webhook(secret_val, now_ts, valid_body),
        "X-RoleBridge-Timestamp": str(now_ts),
        "X-RoleBridge-Delivery-Id": "dlv-ok-001",
    }
    ok_1 = client.post(
        "/api/v1/integrations/webhooks/lever_hook", content=valid_body, headers=ok_headers
    )
    assert ok_1.status_code == 200
    assert ok_1.json()["status"] == "PROCESSED"
    assert ok_1.json()["records_affected"] == 1

    ok_replay = client.post(
        "/api/v1/integrations/webhooks/lever_hook", content=valid_body, headers=ok_headers
    )
    assert ok_replay.status_code == 200
    assert ok_replay.json()["id"] == ok_1.json()["id"]

    # Confirm no duplicate TalentRecord or DataLineageEvent created on replay
    wh_records = db_session.scalars(
        select(TalentRecord).where(TalentRecord.external_key == "wh-cand-1")
    ).all()
    assert len(wh_records) == 1
    wh_lineage = db_session.scalars(
        select(DataLineageEvent).where(DataLineageEvent.source_id == "lever_hook:dlv-ok-001")
    ).all()
    assert len(wh_lineage) == 1
    assert wh_lineage[0].transformation_stage == "WEBHOOK_INGEST"

    # Metrics & deliveries endpoint checks (re-login admin to verify authenticated read)
    metrics_res = client.get("/api/v1/integrations/metrics")
    assert metrics_res.status_code == 200
    assert metrics_res.json()["lineage_events_count"] >= 1
    dlv_list = client.get("/api/v1/integrations/webhooks/deliveries")
    assert dlv_list.status_code == 200
    assert any(d["delivery_id"] == "dlv-ok-001" for d in dlv_list.json())

    # 5. RBAC checks: Recruiter cannot delete connection; Candidate denied contracts/connections
    rec_csrf, _ = _login(client, db_session, "rec.rbac.int@example.com", RoleName.RECRUITER)
    del_denied = client.delete(
        "/api/v1/integrations/connections/lever_hook",
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert del_denied.status_code == 403

    cand_csrf, _ = _login(client, db_session, "cand.rbac.int@example.com", RoleName.CANDIDATE)
    assert client.get("/api/v1/integrations/contracts").status_code == 403
    assert client.get("/api/v1/integrations/lineage").status_code == 403
    assert (
        client.post(
            "/api/v1/integrations/connections",
            headers={"X-CSRF-Token": cand_csrf},
            json={
                "provider_key": "x",
                "adapter_type": "ats_rest",
                "display_name": "X",
                "auth_mode": "none",
                "is_enabled": False,
            },
        ).status_code
        == 403
    )

    # Admin deletes connection cleanly
    admin_csrf2, _ = _login(client, db_session, "admin.int@example.com", RoleName.ADMIN)
    del_ok = client.delete(
        "/api/v1/integrations/connections/lever_hook",
        headers={"X-CSRF-Token": admin_csrf2},
    )
    assert del_ok.status_code == 204
    assert (
        db_session.scalar(
            select(WebhookDelivery).where(WebhookDelivery.delivery_id == "dlv-ok-001")
        )
        is not None
    )
