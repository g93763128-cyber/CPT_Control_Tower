"""Initialize/upgrade application tables inside the existing SQL Server database.

This script never creates a SQL Server database. It reads the same private
project .env file as the dashboard so the target server/database is configured
in one place.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"


def main() -> int:
    if not ENV_FILE.is_file():
        print("Missing .env. Place the private .env supplied by JSW IT in the project root and configure the existing SQL Server database.", file=sys.stderr)
        return 2
    try:
        from dotenv import load_dotenv
        load_dotenv(ENV_FILE, override=True)
    except ImportError:
        print("Missing python-dotenv. Install requirements.txt first.", file=sys.stderr)
        return 2

    try:
        from app.legacy import _create_database_schema
        _create_database_schema()
    except Exception:
        print("SQL schema initialization failed. Check that the existing database is reachable and the configured identity has the required schema permissions.", file=sys.stderr)
        return 1

    print("Control Tower tables, indexes and approved department master initialized in the configured existing database.")
    print("No SQL Server database was created. The dashboard and initializer use the same .env connection settings.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
