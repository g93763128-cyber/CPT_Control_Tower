from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dashboard_launcher_uses_the_main_env_file():
    source = (ROOT / "run_dashboard.py").read_text(encoding="utf-8")
    assert 'BASE_DIR / ".env"' in source
    assert ".env.schema" not in source


def test_migrations_do_not_create_a_sql_server_database():
    migrations_dir = ROOT / "app" / "database" / "migrations"
    for path in migrations_dir.rglob("*.py"):
        assert "CREATE DATABASE" not in path.read_text(encoding="utf-8").upper()
