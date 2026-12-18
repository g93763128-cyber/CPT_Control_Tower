"""Versioned, forward-only SQL schema migration runner.

Migrations are deliberately run by the IT/admin CLI, never by web startup.
The existing schema initializer is retained as migration 1 so installations
already using the current schema can be adopted without rebuilding data.
"""
from __future__ import annotations

import hashlib
import importlib
import inspect
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    apply: Callable[[], None]
    checksum: str


def _migration(version: int, name: str, module: str) -> Migration:
    loaded = importlib.import_module(module)
    source = loaded.__file__
    with open(source, "rb") as handle:
        checksum = hashlib.sha256(handle.read()).hexdigest()
    return Migration(version, name, loaded.upgrade, checksum)


MIGRATIONS = (
    _migration(1, "baseline_existing_control_tower_schema", "app.database.migrations.versions.v0001_baseline"),
    _migration(2, "add_supply_dashboard_composite_indexes", "app.database.migrations.versions.v0002_performance_indexes"),
    _migration(3, "fix_cs_hsm_inst_department_to_sms1", "app.database.migrations.versions.v0003_fix_cs_hsm_inst_department"),
    _migration(4, "drop_unused_nfa_denied_cases_table", "app.database.migrations.versions.v0004_drop_nfa_denied_cases"),
    _migration(5, "add_emergency_cases_table", "app.database.migrations.versions.v0005_emergency_cases_table"),
    _migration(6, "rename_emergency_case_source_columns", "app.database.migrations.versions.v0006_rename_emergency_case_columns"),
)
CURRENT_SCHEMA_VERSION = max((migration.version for migration in MIGRATIONS), default=0)

# Migration 1 is a compatibility bridge that calls the old schema initializer.
# Keep its implementation frozen without changing v0001's registered checksum
# (which may already be recorded in deployed databases).
_BASELINE_IMPLEMENTATION_NAMES = (
    "_create_database_schema",
    "ensure_app_meta",
    "ensure_settings",
    "load_department_mapping",
    "_ensure_supply_admin_tables",
    "_ensure_auth_sessions",
)
_BASELINE_IMPLEMENTATION_SHA256 = "a1761c5f7f70edd31250a438dedc53dc459fe3a0fa5b0c042e1ed1c2f2c597bc"


def verify_baseline_implementation() -> None:
    """Detect edits to the schema code delegated to by migration 1."""
    from app import legacy
    material = "\n".join(
        inspect.getsource(getattr(legacy, name))
        for name in _BASELINE_IMPLEMENTATION_NAMES
    )
    actual = hashlib.sha256(material.encode("utf-8")).hexdigest()
    if actual != _BASELINE_IMPLEMENTATION_SHA256:
        raise RuntimeError(
            "The v0001 baseline schema implementation was modified. "
            "Restore its frozen schema helpers and put future schema changes "
            "in a new migration."
        )


@contextmanager
def _migration_lock():
    """Hold a database-scoped SQL Server application lock for this run."""
    from app.legacy import db
    with db() as conn:
        conn.execute("BEGIN TRANSACTION")
        result = conn.execute(
            "DECLARE @lock_result INT; "
            "EXEC @lock_result = sys.sp_getapplock @Resource=?, @LockMode='Exclusive', "
            "@LockOwner='Transaction', @LockTimeout=60000; "
            "SELECT @lock_result AS result",
            ("jsw-prpo-control-tower-schema-migrations",),
        ).fetchone()
        if result is None or int(result[0]) < 0:
            raise RuntimeError("Could not acquire the SQL Server schema migration lock.")
        yield


def assert_schema_current(conn) -> int:
    """Reject service traffic when database migrations lag this release."""
    row = conn.execute("SELECT MAX(version) AS schema_version FROM schema_migrations").fetchone()
    version = int(row["schema_version"] or 0)
    if version < CURRENT_SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version {version} is behind required version "
            f"{CURRENT_SCHEMA_VERSION}; run migrate_database.py."
        )
    if version > CURRENT_SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version {version} is newer than this release supports "
            f"({CURRENT_SCHEMA_VERSION})."
        )
    return version


def ensure_migration_ledger() -> None:
    from app.legacy import db
    with db() as conn:
        if __import__("os").getenv("JSW_DATABASE_BACKEND", "sqlserver").strip().lower() == "sqlserver":
            schema = conn.execute("SELECT SCHEMA_NAME() AS name").fetchone()
            if not schema or str(schema["name"]).casefold() != "dbo":
                raise RuntimeError("The configured SQL identity must use dbo as its default schema.")
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
            version BIGINT PRIMARY KEY,
            name TEXT NOT NULL,
            checksum TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            duration_ms INTEGER NOT NULL DEFAULT 0
        )""")


def applied_migrations() -> dict[int, dict]:
    from app.legacy import db
    with db() as conn:
        rows = conn.execute(
            "SELECT version,name,checksum,applied_at,duration_ms FROM schema_migrations ORDER BY version"
        ).fetchall()
    return {int(row["version"]): dict(row) for row in rows}


def run_migrations() -> dict:
    """Apply pending migrations in order; fail on gaps or changed history."""
    verify_baseline_implementation()
    with _migration_lock():
        ensure_migration_ledger()
        applied = applied_migrations()
        known = {m.version for m in MIGRATIONS}
        unknown = sorted(set(applied) - known)
        if unknown:
            raise RuntimeError(f"Database contains migration versions unknown to this release: {unknown}")

        results = []
        for migration in MIGRATIONS:
            previous = applied.get(migration.version)
            if previous:
                if previous["name"] != migration.name or previous["checksum"] != migration.checksum:
                    raise RuntimeError(
                        f"Migration history mismatch at version {migration.version}. "
                        "Do not edit an applied migration; add a new version instead."
                    )
                continue

            started = time.perf_counter()
            # The legacy baseline is intentionally idempotent. If the process stops
            # after DDL but before ledger insertion, rerunning safely completes it.
            migration.apply()
            duration_ms = int((time.perf_counter() - started) * 1000)
            from app.legacy import db
            with db() as conn:
                conn.execute(
                    "INSERT INTO schema_migrations(version,name,checksum,applied_at,duration_ms) VALUES(?,?,?,?,?)",
                    (migration.version, migration.name, migration.checksum,
                     datetime.now(timezone.utc).isoformat(timespec="seconds"), duration_ms),
                )
            results.append({"version": migration.version, "name": migration.name, "duration_ms": duration_ms})

        return {"current_version": CURRENT_SCHEMA_VERSION, "applied_now": results,
                "pending_count": 0, "migration_count": len(MIGRATIONS)}
