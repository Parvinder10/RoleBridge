import os
import re
import shutil
from pathlib import Path
from typing import Protocol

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
