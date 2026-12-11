"""Version-controlled SQL migrations (AD-26: plain SQL, no ORM / Alembic).

Files: src/docintel/migrations/NNNN_name.up.sql and NNNN_name.down.sql.
Applied versions are recorded in schema_migrations with a checksum, so an edited
migration that was already applied is detected instead of silently diverging.
Each migration runs in its own transaction under an advisory lock, so two processes
can't migrate at the same time.
"""

import hashlib
import logging
import re
from dataclasses import dataclass
from importlib import resources

import psycopg

log = logging.getLogger(__name__)

_FILE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.(up|down)\.sql$")
_LOCK_KEY = 0x646F63696E74656C  # "docintel"


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    up_sql: str
    down_sql: str | None

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.up_sql.encode("utf-8")).hexdigest()


def load_migrations() -> list[Migration]:
    files: dict[tuple[int, str], dict[str, str]] = {}
    for entry in resources.files("docintel.migrations").iterdir():
        m = _FILE.match(entry.name)
        if not m:
            continue
        key = (int(m.group(1)), m.group(2))
        files.setdefault(key, {})[m.group(3)] = entry.read_text(encoding="utf-8")
    migrations = []
    for (version, name), parts in sorted(files.items()):
        if "up" not in parts:
            raise MigrationError(f"migration {version:04d}_{name} has no .up.sql file")
        migrations.append(Migration(version, name, parts["up"], parts.get("down")))
    versions = [m.version for m in migrations]
    if len(versions) != len(set(versions)):
        raise MigrationError("two migration files share a version number")
    return migrations


def _ensure_table(conn: psycopg.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    integer PRIMARY KEY,
            name       text        NOT NULL,
            checksum   char(64)    NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def applied_versions(conn: psycopg.Connection) -> dict[int, str]:
    _ensure_table(conn)
    rows = conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
    return {r["version"]: r["checksum"] for r in rows}


def status(conn: psycopg.Connection) -> list[dict]:
    """Read-only: does not create schema_migrations if it is missing."""
    exists = conn.execute("SELECT to_regclass('schema_migrations') IS NOT NULL AS e").fetchone()["e"]
    applied = (
        {r["version"]: r["checksum"] for r in conn.execute(
            "SELECT version, checksum FROM schema_migrations").fetchall()}
        if exists else {}
    )
    return [
        {
            "version": m.version,
            "name": m.name,
            "applied": m.version in applied,
            "checksum_ok": applied.get(m.version, m.checksum) == m.checksum,
        }
        for m in load_migrations()
    ]


def migrate_up(conn: psycopg.Connection, target: int | None = None) -> list[int]:
    """Apply pending migrations up to `target` (default: all). Returns versions applied."""
    if not conn.autocommit:
        raise MigrationError("migrate needs an autocommit connection")
    done: list[int] = []
    conn.execute("SELECT pg_advisory_lock(%s)", (_LOCK_KEY,))
    try:
        applied = applied_versions(conn)
        for m in load_migrations():
            if m.version in applied:
                if applied[m.version] != m.checksum:
                    raise MigrationError(
                        f"migration {m.version:04d}_{m.name} was changed after it was applied; "
                        "add a new migration instead of editing an applied one"
                    )
                continue
            if target is not None and m.version > target:
                break
            with conn.transaction():
                conn.execute(m.up_sql)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                    (m.version, m.name, m.checksum),
                )
            log.info("applied migration %04d_%s", m.version, m.name)
            done.append(m.version)
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_KEY,))
    return done


def migrate_down(conn: psycopg.Connection, target: int) -> list[int]:
    """Revert applied migrations with version > target, newest first. DESTRUCTIVE."""
    if not conn.autocommit:
        raise MigrationError("migrate needs an autocommit connection")
    if target < 0:
        raise MigrationError("target must be >= 0")
    reverted: list[int] = []
    conn.execute("SELECT pg_advisory_lock(%s)", (_LOCK_KEY,))
    try:
        applied = applied_versions(conn)
        for m in reversed(load_migrations()):
            if m.version <= target or m.version not in applied:
                continue
            if m.down_sql is None:
                raise MigrationError(f"migration {m.version:04d}_{m.name} is not reversible")
            with conn.transaction():
                conn.execute(m.down_sql)
                conn.execute("DELETE FROM schema_migrations WHERE version = %s", (m.version,))
            log.info("reverted migration %04d_%s", m.version, m.name)
            reverted.append(m.version)
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_KEY,))
    return reverted
