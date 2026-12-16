# SQL Server schema migrations

## Operator command

Run from the application root after placing the private IT-managed `.env` file:

```powershell
.venv\Scripts\python.exe migrate_database.py
```

`initialize_sql_schema.py` remains a supported alias. Both commands target the existing database configured in `.env`; they do not create a database. The dashboard process does not apply migrations at startup.

The runner obtains a transaction-owned SQL Server application lock before checking the `dbo` default schema or creating the ledger. Concurrent deployment attempts wait up to 60 seconds for the active migration run to finish. Startup and `/health/ready` compare the recorded schema version with the exact version registered by the running release; both older and newer schemas fail closed.

## Adding a future schema change

1. Add a new immutable module such as `app/database/migrations/versions/v0002_add_example_column.py`.
2. Implement `upgrade()` using the project's SQL Server DB-API adapter and idempotent DDL where practical.
3. Register the migration with the next integer version in `MIGRATIONS` in `app/database/migrations/__init__.py`.
4. Add regression tests for the new schema behavior and update `docs/SQL_SERVER_SCHEMA_REFERENCE.md`.
5. Validate in a non-production SQL Server database, back up production, then run the migration during an approved deployment window.

Never modify a migration that has already been applied. The runner checks SHA-256 checksums of registered migration modules and stops if applied history was edited or the database contains a version unknown to the release. Migration upgrade logic should live in its immutable migration module. The v0001 baseline is a compatibility bridge to the legacy schema initializer; a separate source fingerprint guards its initializer and schema helpers without changing v0001's recorded checksum. Put all later schema work in new migration modules. Migrations are forward-only; a rollback must be a separately reviewed new migration or a tested database restore.

## Version visibility

`GET /api/system/version` reports the deployed build identifier, API version and applied schema version. `GET /health/ready` includes the schema version and fails readiness if the ledger is missing, the schema does not exactly match the release requirement, or the database is unavailable.
