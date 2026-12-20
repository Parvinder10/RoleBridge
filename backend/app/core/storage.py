import os
import re
import shutil
from pathlib import Path
from typing import Protocol

import httpx

_DEFAULT_EXTENSIONS = frozenset({"pdf", "docx"})
_OPAQUE_KEY_RE = re.compile(r"^[0-9a-f-]{32,36}\.([a-z0-9]{2,5})$")


class StorageError(Exception):
    """Raised when private storage operations fail."""


class StorageBackend(Protocol):
    """Abstract storage interface so local storage can be swapped for private object storage."""

    def save_from_temp(self, temp_path: Path, storage_key: str) -> None: ...

    def delete(self, storage_key: str) -> bool: ...

    def exists(self, storage_key: str) -> bool: ...

    def read_bytes(self, storage_key: str) -> bytes: ...


class LocalPrivateStorage:
    """Local private filesystem storage outside any publicly served directory."""

    def __init__(
        self,
        root_dir: str | Path,
        *,
        allowed_extensions: frozenset[str] | set[str] | None = None,
    ) -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.allowed_extensions = (
            frozenset(allowed_extensions) if allowed_extensions is not None else _DEFAULT_EXTENSIONS
        )

    def _safe_path(self, storage_key: str) -> Path:
        match = _OPAQUE_KEY_RE.match(storage_key)
        if not match or match.group(1) not in self.allowed_extensions:
            raise StorageError("Invalid opaque storage key format.")
        target = (self.root / storage_key).resolve()
        if target.parent != self.root:
            raise StorageError("Path traversal attempt blocked.")
        return target

    def save_from_temp(self, temp_path: Path, storage_key: str) -> None:
        dest = self._safe_path(storage_key)
        try:
            shutil.move(str(temp_path), str(dest))
            os.chmod(dest, 0o600)
        except OSError as exc:
            if dest.exists():
                dest.unlink(missing_ok=True)
            raise StorageError("Failed to persist validated file to private storage.") from exc

    def delete(self, storage_key: str) -> bool:
        target = self._safe_path(storage_key)
        try:
            if not target.exists():
                return False
            target.unlink()
            return True
        except OSError as exc:
            raise StorageError("Failed to delete file from private storage.") from exc

    def exists(self, storage_key: str) -> bool:
        target = self._safe_path(storage_key)
        return target.exists()

    def resolve_path(self, storage_key: str) -> Path:
        target = self._safe_path(storage_key)
        if not target.exists():
            raise StorageError("File not found in private storage.")
        return target

    def read_bytes(self, storage_key: str) -> bytes:
        target = self._safe_path(storage_key)
        try:
            if not target.exists():
                raise StorageError("File not found in private storage.")
            return target.read_bytes()
        except OSError as exc:
            raise StorageError("Failed to read file from private storage.") from exc


class SupabasePrivateStorage:
    """Private cloud object storage over Supabase Storage REST API (no public URLs)."""

    def __init__(
        self,
        *,
        supabase_url: str,
        bucket: str,
        service_role_key_env: str = "SUPABASE_SERVICE_ROLE_KEY",
        prefix: str = "resumes",
        allowed_extensions: frozenset[str] | set[str] | None = None,
        timeout_seconds: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = supabase_url.rstrip("/")
        self.bucket = bucket.strip()
        self.service_role_key_env = service_role_key_env.strip()
        self.prefix = prefix.strip("/")
        self.allowed_extensions = (
            frozenset(allowed_extensions) if allowed_extensions is not None else _DEFAULT_EXTENSIONS
        )
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def _safe_object_path(self, storage_key: str) -> str:
        match = _OPAQUE_KEY_RE.match(storage_key)
        if not match or match.group(1) not in self.allowed_extensions:
            raise StorageError("Invalid opaque storage key format.")
        return f"{self.prefix}/{storage_key}"

    def _headers(self) -> dict[str, str]:
        token = os.environ.get(self.service_role_key_env, "").strip()
        if not token and self.transport is None:
            raise StorageError(
                f"Missing '{self.service_role_key_env}' environment variable for private storage."
            )
        return {
            "Authorization": f"Bearer {token or 'test-token'}",
            "apikey": token or "test-token",
        }

    def save_from_temp(self, temp_path: Path, storage_key: str) -> None:
        obj_path = self._safe_object_path(storage_key)
        url = f"{self.base_url}/storage/v1/object/{self.bucket}/{obj_path}"
        headers = {
            **self._headers(),
            "Content-Type": "application/octet-stream",
            "x-upsert": "true",
        }
        data = temp_path.read_bytes()
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self.transport) as client:
                resp = client.post(url, headers=headers, content=data)
            if resp.status_code >= 400:
                raise StorageError(
                    f"Private object storage upload failed (HTTP {resp.status_code})."
                )
        except httpx.HTTPError as exc:
            raise StorageError("Private object storage upload failed.") from exc
        finally:
            temp_path.unlink(missing_ok=True)

    def delete(self, storage_key: str) -> bool:
        obj_path = self._safe_object_path(storage_key)
        url = f"{self.base_url}/storage/v1/object/{self.bucket}/{obj_path}"
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self.transport) as client:
                resp = client.delete(url, headers=self._headers())
            if resp.status_code == 404:
                return False
            if resp.status_code >= 400:
                raise StorageError(
                    f"Private object storage delete failed (HTTP {resp.status_code})."
                )
            return True
        except httpx.HTTPError as exc:
            raise StorageError("Private object storage delete failed.") from exc

    def exists(self, storage_key: str) -> bool:
        obj_path = self._safe_object_path(storage_key)
        url = f"{self.base_url}/storage/v1/object/authenticated/{self.bucket}/{obj_path}"
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self.transport) as client:
                resp = client.head(url, headers=self._headers())
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def read_bytes(self, storage_key: str) -> bytes:
        obj_path = self._safe_object_path(storage_key)
        url = f"{self.base_url}/storage/v1/object/authenticated/{self.bucket}/{obj_path}"
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self.transport) as client:
                resp = client.get(url, headers=self._headers())
            if resp.status_code >= 400:
                raise StorageError(f"File not found in private storage (HTTP {resp.status_code}).")
            return resp.content
        except httpx.HTTPError as exc:
            raise StorageError("Failed to read file from private object storage.") from exc


def create_private_storage(
    *,
    kind: str,
    local_root: str | Path,
    allowed_extensions: frozenset[str] | set[str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> StorageBackend:
    from app.core.config import get_settings

    settings = get_settings()
    if settings.storage_backend == "supabase":
        return SupabasePrivateStorage(
            supabase_url=settings.supabase_url,
            bucket=settings.supabase_storage_bucket,
            service_role_key_env=settings.supabase_service_role_key_env,
            prefix=kind,
            allowed_extensions=allowed_extensions,
            transport=transport,
        )
    return LocalPrivateStorage(local_root, allowed_extensions=allowed_extensions)
