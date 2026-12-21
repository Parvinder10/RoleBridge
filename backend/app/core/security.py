import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.core.config import get_settings

_password_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=1,
)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except VerifyMismatchError:
        return False


def generate_session_token() -> str:
    """Generate a high-entropy opaque session token."""
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    """Store only a keyed SHA-256 digest of session tokens in the database."""
    secret = get_settings().app_secret_key.encode("utf-8")
    return hmac.new(secret, token.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_csrf_token() -> str:
    """Generate a CSRF token bound to the user session."""
    return secrets.token_urlsafe(24)


def session_expiry_utc() -> datetime:
    ttl = get_settings().session_ttl_seconds
    return datetime.now(UTC) + timedelta(seconds=ttl)


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n", "\x0b", "\x0c")


def sanitize_spreadsheet_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula triggers in CSV/XLSX cells while preserving numbers."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        return value
    text_val = str(value)
    if not text_val:
        return ""
    stripped = text_val.lstrip()
    if text_val.startswith(_FORMULA_PREFIXES) or stripped.startswith(("=", "+", "-", "@")):
        return f"'{text_val}"
    return text_val
