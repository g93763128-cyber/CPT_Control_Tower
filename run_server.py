"""JSW PR-to-PO Control Tower server launcher.

Production database: Microsoft SQL Server only.
- SQL Server connection pooling and health checks are configured in app.database.sqlserver.
- IT owns the private .env file and supplies SQL Server / AD settings.
- The Ariba import scheduler remains single-owner in this deployment; coordinate
  worker ownership before running multiple application instances.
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
        load_dotenv(BASE_DIR / ".env", override=True)
    except ImportError:
        pass


def main() -> int:
    load_environment()
    parser = argparse.ArgumentParser(description="JSW PR-to-PO Control Tower")
    parser.add_argument("--host", default=os.getenv("JSW_BIND_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("JSW_BIND_PORT", "8000")))
    parser.add_argument("--log-level", choices=("critical", "error", "warning", "info", "debug"),
                        default=os.getenv("JSW_LOG_LEVEL", "info"))
    parser.add_argument("--no-import-worker", action="store_true",
                        help="Disable automatic Ariba folder scanning; useful for controlled tests.")
    args = parser.parse_args()

    if not (1 <= args.port <= 65535):
        parser.error("--port must be between 1 and 65535")

    os.chdir(BASE_DIR)
    # One process owns the folder scanner/import scheduler. SQL Server supports
    # concurrent request connections through the configured connection pool.
    if args.no_import_worker:
        os.environ["JSW_RUN_IMPORT_WORKER"] = "0"
    else:
        os.environ.setdefault("JSW_RUN_IMPORT_WORKER", "1")

    try:
        import uvicorn
    except ImportError:
        print("Missing dependency: install requirements.txt first.", file=sys.stderr)
        return 2

    print("Starting JSW PR-to-PO Control Tower")
    print(f"Bind address: {args.host}:{args.port}")
    print("Concurrency: one ASGI process with request thread-pool")
    print(f"Ariba background scanner: {'disabled' if args.no_import_worker else 'enabled'}")
    print("Database: Microsoft SQL Server (configured by IT in the private .env)")
    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=False,
        workers=1,
        access_log=True,
        log_level=args.log_level,
        timeout_keep_alive=15,
        backlog=2048,
        limit_max_requests=10000,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
