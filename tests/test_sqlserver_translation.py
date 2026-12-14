from app.database.sqlserver import SQLServerConnection

class NoopRaw:
    pass

def adapter():
    return SQLServerConnection(NoopRaw())

def test_sqlserver_schema_translation_uses_identity_and_unicode_columns():
    sql, _, special = adapter()._translate(
        "CREATE TABLE IF NOT EXISTS snapshot_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, report_date TEXT NOT NULL UNIQUE)")
    assert "IF OBJECT_ID" in sql
    assert "BIGINT IDENTITY(1,1) PRIMARY KEY" in sql
    assert "NVARCHAR(450)" in sql
    assert special is None

def test_sqlserver_limit_translation_uses_top():
    sql, _, _ = adapter()._translate("SELECT * FROM dashboard_users ORDER BY employee_id LIMIT 1")
    assert sql.startswith("SELECT TOP (1)")
    assert " LIMIT " not in sql

def test_sqlserver_upsert_translation_uses_merge_and_holdlock():
    sql, params, _ = adapter()._translate(
        "INSERT INTO dashboard_config(config_key,config_value) VALUES('department_mapping',?) "
        "ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value", ("{}",))
    assert sql.startswith("MERGE dashboard_config WITH (HOLDLOCK)")
    assert "WHEN MATCHED THEN UPDATE SET target.config_value=source.config_value" in sql
    assert "WHEN NOT MATCHED THEN INSERT" in sql
    assert params == ("{}",)

def test_sqlserver_string_aggregation_handles_nested_expressions():
    sql, _, _ = adapter()._translate(
        "SELECT GROUP_CONCAT(DISTINCT COALESCE(NULLIF(trim(step_name),''),'#N/A')) AS stages FROM pending_tasks")
    assert "STRING_AGG(CONVERT(NVARCHAR(MAX), COALESCE(NULLIF(trim(step_name),''),'#N/A')), ',')" in sql
    assert "GROUP_CONCAT" not in sql

def test_missing_it_database_details_fail_closed(monkeypatch):
    from app.database.sqlserver import DatabaseConfigurationError, _connection_string
    monkeypatch.delenv("JSW_SQLSERVER_HOST", raising=False)
    monkeypatch.delenv("JSW_SQLSERVER_DATABASE", raising=False)
    try:
        _connection_string()
    except DatabaseConfigurationError as exc:
        assert "JSW_SQLSERVER_HOST" in str(exc)
    else:
        raise AssertionError("Missing IT SQL Server details must fail closed")


def test_lower_expression_index_is_rewritten_to_valid_sql_server_index():
    sql, _, _ = adapter()._translate(
        "CREATE INDEX IF NOT EXISTS idx_dashboard_users_email ON dashboard_users(LOWER(email))")
    assert "CREATE INDEX idx_dashboard_users_email ON dashboard_users(email)" in sql
    assert "LOWER(email)" not in sql


def test_only_sql_server_duplicate_key_errors_are_ignored():
    from app.database.sqlserver import _is_duplicate_key_error
    assert _is_duplicate_key_error(Exception("[SQL Server] Violation of PRIMARY KEY constraint (2627)"))
    assert _is_duplicate_key_error(Exception("[SQL Server] Cannot insert duplicate key row (2601)"))
    assert not _is_duplicate_key_error(Exception("23000 foreign key constraint violation"))
    assert not _is_duplicate_key_error(Exception("23000 cannot insert NULL"))


def test_parameterized_limit_translation_keeps_parameter_order():
    sql, params, _ = adapter()._translate(
        "SELECT revision,action FROM config_audit_log ORDER BY id DESC LIMIT ?", (125,))
    assert sql.startswith("SELECT TOP (?) revision,action")
    assert " LIMIT " not in sql
    assert params == (125,)
