"""Unit tests use isolated SQLite files; production defaults to SQL Server."""
import os
os.environ.setdefault("JSW_DATABASE_BACKEND", "sqlite")
