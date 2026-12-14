"""JSW PR-to-PO Control Tower server launcher.

SQLite interim deployment:
- One Uvicorn process; FastAPI/Starlette runs synchronous endpoints in its
  worker thread-pool, allowing concurrent requests from multiple users.
- One process also owns the Ariba background scanner/import scheduler, avoiding
  duplicate import workers and SQLite write contention.
- SQLite WAL, per-request connections and busy_timeout are configured by app.

For the later SQL Server deployment, review worker count and background-worker
ownership with IT before scaling out to multiple processes/servers.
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
    parser.add_argument("--host", default=os.getenv("JSW_BIND_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.getenv("JSW_BIND_PORT", "8000")))
    parser.add_argument("--log-level", choices=("critical", "error", "warning", "info", "debug"),
                        default=os.getenv("JSW_LOG_LEVEL", "info"))
    parser.add_argument("--no-import-worker", action="store_true",
                        help="Disable automatic Ariba folder scanning; useful for controlled tests.")
    args = parser.parse_args()

    if not (1 <= args.port <= 65535):
        parser.error("--port must be between 1 and 65535")

    os.chdir(BASE_DIR)
    # Exactly one web process owns the SQLite-backed import scheduler in this
    # interim deployment. Concurrent HTTP requests are still handled by ASGI's
    # thread pool; do not increase process workers until DB/worker coordination
    # is migrated to the centrally managed SQL Server architecture.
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
    print("Database: interim SQLite; use only on a single server host")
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
