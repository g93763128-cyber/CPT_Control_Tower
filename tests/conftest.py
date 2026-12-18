"""Test configuration: SQL Server only (no SQLite)."""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
except ImportError:
    pass

os.environ.setdefault("JSW_DATABASE_BACKEND", "sqlserver")
