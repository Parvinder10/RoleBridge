import json
import logging
import re
import sys
from datetime import UTC, datetime
from urllib.parse import parse_qsl, quote_plus

_SENSITIVE_EXACT_KEYS = frozenset(
    {
        "auth",
        "authorization",
        "code",
        "cookie",
        "csrf",
        "email",
        "full_name",
        "key",
        "name",
        "passwd",
        "password",
        "phone",
        "pwd",
        "q",
        "query",
        "search",
        "secret",
        "session",
        "sig",
        "signature",
        "ssn",
        "text",
        "token",
    }
)
_SENSITIVE_SUBSTRINGS = (
    "auth",
    "cookie",
    "credential",
    "email",
    "password",
    "passwd",
    "secret",
    "session",
    "signature",
    "ssn",
    "token",
)


def _is_sensitive_query_key(key: str) -> bool:
    lower = key.strip().lower()
    if lower in _SENSITIVE_EXACT_KEYS:
        return True
    parts = [p for p in re.split(r"[^a-z0-9]+", lower) if p]
    if any(p in _SENSITIVE_EXACT_KEYS for p in parts):
        return True
    return any(sub in lower for sub in _SENSITIVE_SUBSTRINGS)


def sanitize_query_string(raw_query: str) -> str:
    """Redact sensitive query parameter values while preserving operational parameters."""
    if not raw_query:
        return ""
    pairs: list[str] = []
    for k, v in parse_qsl(raw_query, keep_blank_values=True):
        safe_k = quote_plus(k)
        if _is_sensitive_query_key(k):
            pairs.append(f"{safe_k}=[REDACTED]")
        else:
            pairs.append(f"{safe_k}={quote_plus(v)}")
    return "&".join(pairs)


class JsonFormatter(logging.Formatter):
    """Structured JSON log formatter that never emits raw secrets."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if hasattr(record, "request_id"):
            payload["request_id"] = record.request_id
        for field in ("method", "path", "query", "status_code", "latency_ms", "client_ip"):
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging() -> None:
    root = logging.getLogger()
    # Preserve pytest caplog handlers while ensuring one structured stdout handler exists.
    has_json_stream = any(
        isinstance(h, logging.StreamHandler) and isinstance(h.formatter, JsonFormatter)
        for h in root.handlers
    )
    if not has_json_stream:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    for name in ("rolebridge", "rolebridge.access", "rolebridge.errors"):
        lgr = logging.getLogger(name)
        lgr.disabled = False
        lgr.setLevel(logging.INFO)
    # Prevent duplicate plain-text uvicorn access logs containing raw query parameters.
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers.clear()
    uvicorn_access.propagate = False
    uvicorn_access.disabled = True
