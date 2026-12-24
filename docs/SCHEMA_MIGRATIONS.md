# SQL Server schema bootstrap and verification

## Normal application startup

`run_dashboard.py` does not run schema DDL or migrations on every start. FastAPI performs a read-only schema check during startup: it confirms the required tables and filtered unique indexes exist. A missing or incomplete schema causes startup to fail with an error instead of modifying the database.

This keeps normal restarts on the runtime SQL identity and avoids repeating bootstrap work against a fixed production schema.

## One-time initialization or approved schema changes

The repository has an idempotent bootstrap function, `ensure_latest_schema()`, but it does not use a versioned `dbo.schema_migrations` ledger. On a fresh installation or approved schema change:

1. Back up the database and use a deployment window.
2. Temporarily configure `.env` with the DBA-approved schema identity.
3. Run `python provision_super_admin.py --email <approved-jsw-email>` (add `--employee-id <employee-id>` if AD returns a separate employee ID). The command invokes the schema bootstrap and provisions or updates that administrator. It will not replace a different active Super Admin.
4. Replace the schema identity in `.env` with the least-privilege web runtime identity.
5. Start `run_dashboard.py` and verify `/health/ready`.

The bootstrap does not create the SQL Server database, import Ariba workbooks, or replace retained report snapshots. A fresh database receives empty report tables. Do not run the bootstrap with the web runtime identity.

`assert_schema_current()` currently returns the release's constant schema version (`1`); it does not read a migration ledger or verify checksums. `/health/ready` checks database connectivity and the latest snapshot query, while app startup checks required tables and filtered unique indexes.
