"""JSW PR-to-PO Control Tower server launcher.

Production database: Microsoft SQL Server only. Ariba Excel ingestion is performed
by a separate administrator-side utility, never through the dashboard frontend.
- SQL Server connection pooling and health checks are configured in app.database.sqlserver.
- IT owns the private .env file and supplies SQL Server / AD settings.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def load_environment() -> None:
    try:
        from dotenv import load_dotenv
        # Service-manager environment variables take precedence over the file.
        load_dotenv(BASE_DIR / ".env", override=False)
    except ImportError:
        pass


def main() -> int:
    load_environment()
    from app.core.config import validate_production_settings
    try:
        validate_production_settings()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description="JSW PR-to-PO Control Tower")
    parser.add_argument("--host", default=os.getenv("JSW_BIND_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("JSW_BIND_PORT", "8000")))
    parser.add_argument("--log-level", choices=("critical", "error", "warning", "info", "debug"),
                        default=os.getenv("JSW_LOG_LEVEL", "info"))
    args = parser.parse_args()

    if not (1 <= args.port <= 65535):
        parser.error("--port must be between 1 and 65535")
    cookie_secure = os.getenv("JSW_COOKIE_SECURE", "1").strip().lower() in {"1", "true", "yes", "on"}
    production = os.getenv("JSW_ENVIRONMENT", "local").strip().lower() == "production"
    if (production or args.host not in ("127.0.0.1", "::1", "localhost")) and not cookie_secure:
        parser.error("Production or non-loopback binds require JSW_COOKIE_SECURE=1 and HTTPS termination at an approved reverse proxy.")

    os.chdir(BASE_DIR)
    try:
        import uvicorn
    except ImportError:
        print("Missing dependency: install requirements.txt first.", file=sys.stderr)
        return 2

    try:
        from app.database.migrations import ensure_latest_schema
        ensure_latest_schema()
    except Exception:
        print(
            "Database schema preparation failed. Review the SQL Server connection, "
            "schema permissions and application logs.",
            file=sys.stderr,
        )
        return 1
    print("Database schema verified (latest).")

    print("Starting JSW PR-to-PO Control Tower")
    print(f"Bind address: {args.host}:{args.port}")
    print("Concurrency: one ASGI process with request thread-pool")
    print("Database: Microsoft SQL Server (configured in .env)")
    print(f"Auth provider: {os.getenv('JSW_AUTH_PROVIDER', 'local' if not production else 'ldap')}")
    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=False,
        workers=1,
        access_log=False,
        log_level=args.log_level,
        timeout_keep_alive=15,
        backlog=2048,
        limit_max_requests=10000,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
