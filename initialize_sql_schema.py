"""Backward-compatible schema initializer for the existing SQL Server database.

The same private project .env file is used; this command delegates to the
versioned migration runner against the existing database; it never creates a SQL Server database.
"""
from pathlib import Path
from migrate_database import main

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"

if __name__ == "__main__":
    raise SystemExit(main())
