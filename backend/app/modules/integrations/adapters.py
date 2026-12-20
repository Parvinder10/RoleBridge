import time
from typing import Any

import httpx


class IntegrationAdapterError(Exception):
    """Structured error raised by integration adapters without exposing secrets."""

    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class ResilientHttpAdapter:
    """Reusable HTTP integration adapter with timeouts, retries, and pagination."""

    def __init__(
        self,
        *,
        provider_key: str,
        base_url: str,
        timeout_seconds: float = 5.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider_key = provider_key
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.transport = transport

    def request_json(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        req_headers = dict(headers or {})
        if idempotency_key:
            req_headers["Idempotency-Key"] = idempotency_key

        attempt = 0
        while True:
            attempt += 1
            try:
                with httpx.Client(timeout=self.timeout_seconds, transport=self.transport) as client:
                    resp = client.request(
                        method,
                        url,
                        headers=req_headers,
                        params=params,
                        json=json_body,
                    )
            except httpx.TimeoutException as exc:
                if attempt <= self.max_retries:
                    time.sleep(0.02 * attempt)
                    continue
                raise IntegrationAdapterError(
                    "ADAPTER_TIMEOUT",
                    f"Request to {self.provider_key} timed out after {attempt} attempts.",
                ) from exc
            except httpx.RequestError as exc:
                if attempt <= self.max_retries:
                    time.sleep(0.02 * attempt)
                    continue
                raise IntegrationAdapterError(
                    "ADAPTER_CONNECTION_ERROR",
                    f"Failed to connect to {self.provider_key}.",
                ) from exc

            if resp.status_code == 429:
                if attempt <= self.max_retries:
                    retry_after = float(resp.headers.get("Retry-After", "0.02") or "0.02")
                    time.sleep(min(retry_after, 0.05))
                    continue
                raise IntegrationAdapterError(
                    "ADAPTER_RATE_LIMITED",
                    f"Upstream rate limit exceeded for {self.provider_key}.",
                    status_code=429,
                )

            if resp.status_code >= 500 and attempt <= self.max_retries:
                time.sleep(0.02 * attempt)
                continue

            if resp.status_code >= 400:
                raise IntegrationAdapterError(
                    "ADAPTER_HTTP_ERROR",
                    f"Upstream returned HTTP {resp.status_code}.",
                    status_code=resp.status_code,
                )

            data = resp.json()
            return data if isinstance(data, dict) else {"items": data}

    def fetch_paginated_items(
        self,
        path: str,
        *,
        items_key: str = "items",
        next_cursor_key: str = "next_cursor",
        max_pages: int = 10,
        headers: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(max_pages):
            params = {"cursor": cursor} if cursor else None
            page = self.request_json("GET", path, headers=headers, params=params)
            raw_items = page.get(items_key) or []
            if isinstance(raw_items, list):
                collected.extend([it for it in raw_items if isinstance(it, dict)])
            nxt = page.get(next_cursor_key)
            if not nxt:
                break
            cursor = str(nxt)
        return collected
