from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_schema_initializer_uses_the_main_env_file():
    source = (ROOT / "initialize_sql_schema.py").read_text(encoding="utf-8")
    assert 'ENV_FILE = BASE_DIR / ".env"' in source
    assert '.env.schema' not in source


def test_schema_initializer_does_not_create_a_sql_server_database():
    source = (ROOT / "initialize_sql_schema.py").read_text(encoding="utf-8")
    assert "CREATE DATABASE" not in source.upper()
    assert "existing database" in source.lower()
