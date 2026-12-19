from pathlib import Path

from app.database.migrations import CURRENT_SCHEMA_VERSION, ensure_latest_schema


def test_latest_schema_bootstrap_has_no_legacy_versioned_files():
    versions_dir = Path(__file__).resolve().parents[1] / "app" / "database" / "migrations" / "versions"
    assert list(versions_dir.glob("v000*.py")) == []
    assert CURRENT_SCHEMA_VERSION == 1
    assert callable(ensure_latest_schema)
