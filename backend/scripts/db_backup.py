"""Repeatable PostgreSQL logical backup and restore verification CLI.

Usage:
    python -m scripts.db_backup backup --output-dir ./backups --retain-count 7
    python -m scripts.db_backup restore-verify --backup-file ./backups/rolebridge_....dump \
        --target-url postgresql+psycopg://user:pass@localhost:5432/rolebridge_restore_test
"""

import argparse
import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import create_engine, text

from app.core.config import get_settings


def redact_database_url(raw_url: str) -> str:
    """Return connection URL safe for logs and manifests with password stripped."""
    normalized = raw_url.replace("postgresql+psycopg://", "postgresql://", 1)
    parts = urlsplit(normalized)
    if "@" not in parts.netloc:
        return raw_url
    creds, hostport = parts.netloc.rsplit("@", 1)
    user = creds.split(":", 1)[0] if ":" in creds else creds
    safe_netloc = f"{user}:***@{hostport}" if user else f"***@{hostport}"
    return urlunsplit((parts.scheme, safe_netloc, parts.path, parts.query, ""))


def to_pg_cli_url(raw_url: str) -> str:
    """Normalize SQLAlchemy psycopg URL to libpq URL for pg_dump/pg_restore."""
    return raw_url.replace("postgresql+psycopg://", "postgresql://", 1)


def _db_identity(raw_url: str) -> tuple[str, int | None, str]:
    parts = urlsplit(to_pg_cli_url(raw_url))
    return (
        (parts.hostname or "").lower(),
        parts.port,
        parts.path.lstrip("/"),
    )


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


@dataclass
class BackupArtifact:
    dump_path: Path
    checksum_path: Path
    manifest_path: Path
    sha256: str
    size_bytes: int
    alembic_revision: str | None
    created_at: str
    pruned_files: list[str] = field(default_factory=list)


def _read_alembic_revision(db_url: str) -> str | None:
    eng = create_engine(db_url)
    try:
        with eng.connect() as conn:
            return conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
    except Exception:
        return None
    finally:
        eng.dispose()


def prune_old_backups(
    output_dir: Path,
    *,
    retain_count: int = 7,
    retain_days: int | None = None,
    now: datetime | None = None,
) -> list[str]:
    """Delete oldest dump sets beyond retention limits while preserving newest files."""
    dumps = sorted(
        output_dir.glob("rolebridge_*.dump"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    current = now or datetime.now(UTC)
    removed: list[str] = []
    for idx, dump in enumerate(dumps):
        age_expired = False
        if retain_days is not None and retain_days >= 0:
            mtime = datetime.fromtimestamp(dump.stat().st_mtime, tz=UTC)
            age_expired = (current - mtime) > timedelta(days=retain_days)
        if idx >= max(retain_count, 1) or age_expired:
            for artifact in (
                dump,
                Path(f"{dump}.sha256"),
                dump.with_suffix(".manifest.json"),
            ):
                if artifact.exists():
                    artifact.unlink()
                    removed.append(artifact.name)
    return removed


def run_backup(
    *,
    output_dir: Path,
    database_url: str | None = None,
    retain_count: int = 7,
    retain_days: int | None = None,
) -> BackupArtifact:
    """Create a compressed PostgreSQL custom-format backup with SHA-256 checksum and manifest."""
    db_url = database_url or get_settings().database_url
    if not db_url.startswith("postgresql"):
        raise ValueError("pg_dump backup requires a PostgreSQL DATABASE_URL.")

    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dump_path = output_dir / f"rolebridge_{ts}.dump"
    checksum_path = Path(f"{dump_path}.sha256")
    manifest_path = dump_path.with_suffix(".manifest.json")

    alembic_rev = _read_alembic_revision(db_url)
    cli_url = to_pg_cli_url(db_url)
    proc = subprocess.run(
        [
            "pg_dump",
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            "--file",
            str(dump_path),
            cli_url,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        dump_path.unlink(missing_ok=True)
        raise RuntimeError(f"pg_dump failed ({proc.returncode}): {proc.stderr.strip()[:500]}")

    sha = compute_sha256(dump_path)
    size = dump_path.stat().st_size
    checksum_path.write_text(f"{sha}  {dump_path.name}\n", encoding="utf-8")

    manifest = {
        "created_at": datetime.now(UTC).isoformat(),
        "dump_file": dump_path.name,
        "sha256": sha,
        "size_bytes": size,
        "alembic_revision": alembic_rev,
        "source_database": redact_database_url(db_url),
        "retention": {"retain_count": retain_count, "retain_days": retain_days},
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    pruned = prune_old_backups(output_dir, retain_count=retain_count, retain_days=retain_days)
    return BackupArtifact(
        dump_path=dump_path,
        checksum_path=checksum_path,
        manifest_path=manifest_path,
        sha256=sha,
        size_bytes=size,
        alembic_revision=alembic_rev,
        created_at=manifest["created_at"],
        pruned_files=pruned,
    )


def verify_backup_integrity(dump_path: Path) -> str:
    """Validate dump file exists, is non-empty, and matches its .sha256 sidecar."""
    if not dump_path.exists():
        raise FileNotFoundError(f"Backup dump not found: {dump_path}")
    checksum_path = Path(f"{dump_path}.sha256")
    if not checksum_path.exists():
        raise FileNotFoundError(f"Checksum file not found: {checksum_path}")
    expected = checksum_path.read_text(encoding="utf-8").strip().split()[0].lower()
    actual = compute_sha256(dump_path).lower()
    if expected != actual:
        raise ValueError(f"Backup checksum mismatch for {dump_path.name}: {actual} != {expected}")
    if dump_path.stat().st_size == 0:
        raise ValueError(f"Backup dump is empty: {dump_path.name}")
    return actual


def assert_safe_restore_target(target_url: str, *, source_url: str | None = None) -> None:
    """Prevent accidental restoration onto the active source/production database."""
    if not target_url.startswith("postgresql"):
        raise ValueError("Restore target URL must use postgresql scheme.")
    active_source = source_url or os.environ.get("DATABASE_URL") or get_settings().database_url
    if active_source.startswith("postgresql") and _db_identity(target_url) == _db_identity(
        active_source
    ):
        raise ValueError(
            "Refusing to restore into the active source DATABASE_URL. "
            "Provide an isolated local or test database URL."
        )


def run_restore_verify(
    *,
    backup_file: Path,
    target_url: str,
    source_url: str | None = None,
) -> dict[str, object]:
    """Verify checksum, restore dump into an isolated test DB, and validate schema integrity."""
    sha = verify_backup_integrity(backup_file)
    assert_safe_restore_target(target_url, source_url=source_url)

    manifest_path = backup_file.with_suffix(".manifest.json")
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    )

    cli_url = to_pg_cli_url(target_url)
    proc = subprocess.run(
        [
            "pg_restore",
            "--clean",
            "--if-exists",
            "--no-owner",
            "--no-privileges",
            "--dbname",
            cli_url,
            str(backup_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pg_restore failed ({proc.returncode}): {proc.stderr.strip()[:500]}")

    sa_url = (
        target_url
        if target_url.startswith("postgresql+psycopg://")
        else target_url.replace("postgresql://", "postgresql+psycopg://", 1)
    )
    eng = create_engine(sa_url)
    try:
        with eng.connect() as conn:
            has_vector = (
                conn.execute(
                    text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
                ).scalar()
                == "vector"
            )
            alembic_rev = conn.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            ).scalar()
            has_trigger = (
                conn.execute(
                    text(
                        "SELECT tgname FROM pg_trigger "
                        "WHERE tgname = 'trg_job_versions_immutable' LIMIT 1"
                    )
                ).scalar()
                == "trg_job_versions_immutable"
            )
            skill_count = int(conn.execute(text("SELECT COUNT(*) FROM skill_taxonomy")).scalar())
            audit_count = int(conn.execute(text("SELECT COUNT(*) FROM audit_events")).scalar())
    finally:
        eng.dispose()

    expected_rev = manifest.get("alembic_revision")
    if expected_rev and alembic_rev != expected_rev:
        raise RuntimeError(
            f"Restored alembic revision '{alembic_rev}' != manifest revision '{expected_rev}'."
        )
    if not has_vector:
        raise RuntimeError("Restored database is missing required 'vector' extension.")
    if not has_trigger:
        raise RuntimeError("Restored database is missing trg_job_versions_immutable trigger.")

    return {
        "status": "VERIFIED",
        "backup_file": backup_file.name,
        "sha256": sha,
        "target_database": redact_database_url(target_url),
        "has_pgvector": has_vector,
        "has_immutability_trigger": has_trigger,
        "alembic_revision": alembic_rev,
        "skill_taxonomy_count": skill_count,
        "audit_event_count": audit_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="RoleBridge PostgreSQL backup & recovery utility.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bak = sub.add_parser("backup", help="Create compressed backup + checksum + manifest.")
    p_bak.add_argument("--output-dir", type=Path, default=Path("./backups"))
    p_bak.add_argument("--database-url", type=str, default=None)
    p_bak.add_argument("--retain-count", type=int, default=7)
    p_bak.add_argument("--retain-days", type=int, default=None)

    p_res = sub.add_parser("restore-verify", help="Verify & restore backup into test database.")
    p_res.add_argument("--backup-file", type=Path, required=True)
    p_res.add_argument("--target-url", type=str, required=True)

    args = parser.parse_args()
    if args.command == "backup":
        res = run_backup(
            output_dir=args.output_dir,
            database_url=args.database_url,
            retain_count=args.retain_count,
            retain_days=args.retain_days,
        )
        print(
            json.dumps(
                {
                    "dump_path": str(res.dump_path),
                    "sha256": res.sha256,
                    "size_bytes": res.size_bytes,
                    "alembic_revision": res.alembic_revision,
                    "created_at": res.created_at,
                    "pruned_files": res.pruned_files,
                },
                indent=2,
            )
        )
    elif args.command == "restore-verify":
        out = run_restore_verify(backup_file=args.backup_file, target_url=args.target_url)
        print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
