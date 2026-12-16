"""Apply pending SQL Server schema migrations using the private project .env."""
from __future__ import annotations
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"


def main() -> int:
    if not ENV_FILE.is_file():
        print("Missing .env. Place the private JSW IT configuration in the project root.", file=sys.stderr)
        return 2
    try:
        from dotenv import load_dotenv
        load_dotenv(ENV_FILE, override=True)
    except ImportError:
        print("Missing python-dotenv. Install requirements.txt first.", file=sys.stderr)
        return 2

    if __import__("os").getenv("JSW_DATABASE_BACKEND", "sqlserver").strip().lower() != "sqlserver":
        print("Database migrations are restricted to the SQL Server deployment backend.", file=sys.stderr)
        return 2
    try:
        from app.database.migrations import run_migrations
        result = run_migrations()
    except Exception:
        print("Database migration failed. Review the SQL Server connection, permissions and application logs.", file=sys.stderr)
        return 1

    print(f"Database schema is at version {result['current_version']}.")
    if result["applied_now"]:
        for item in result["applied_now"]:
            print(f"Applied {item['version']:04d} - {item['name']} ({item['duration_ms']} ms)")
    else:
        print("No pending migrations.")
    print("The existing SQL Server database was used; no database or report data was deleted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
