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

def test_excluded_creator_pr_temp_table_translation_uses_connection_local_table():
    sql, _, _ = adapter()._translate(
        "CREATE TEMP TABLE IF NOT EXISTS excluded_supply_creator_prs (pr_number TEXT PRIMARY KEY)")
    assert "IF OBJECT_ID(N'tempdb..#excluded_supply_creator_prs', N'U') IS NULL" in sql
    assert "CREATE TABLE #excluded_supply_creator_prs (pr_number NVARCHAR(64) PRIMARY KEY)" in sql

    insert_sql, _, _ = adapter()._translate(
        "INSERT INTO excluded_supply_creator_prs(pr_number) VALUES(?)", ("PR-1",))
    assert insert_sql == "INSERT INTO #excluded_supply_creator_prs(pr_number) VALUES(?)"

    lookup_sql, _, _ = adapter()._translate(
        "SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM excluded_supply_creator_prs x WHERE x.pr_number=p.pr_number)")
    assert "FROM #excluded_supply_creator_prs x" in lookup_sql

def test_inactive_creator_names_temp_table_translation_uses_connection_local_table():
    sql, _, _ = adapter()._translate(
        "CREATE TEMP TABLE IF NOT EXISTS inactive_supply_creator_names (creator_name TEXT PRIMARY KEY)")
    assert "IF OBJECT_ID(N'tempdb..#inactive_supply_creator_names', N'U') IS NULL" in sql
    assert "CREATE TABLE #inactive_supply_creator_names (creator_name NVARCHAR(450) PRIMARY KEY)" in sql

    insert_sql, _, _ = adapter()._translate(
        "INSERT INTO inactive_supply_creator_names(creator_name) VALUES(?)", ("inactive user",))
    assert insert_sql == "INSERT INTO #inactive_supply_creator_names(creator_name) VALUES(?)"

    lookup_sql, _, _ = adapter()._translate(
        "SELECT p.pr_number FROM pending_tasks p "
        "JOIN inactive_supply_creator_names inactive ON inactive.creator_name=p.pr_creator_name")
    assert "JOIN #inactive_supply_creator_names inactive" in lookup_sql

def test_requested_pr_creator_names_temp_table_translation_uses_connection_local_table():
    sql, _, _ = adapter()._translate(
        "CREATE TEMP TABLE IF NOT EXISTS requested_pr_creator_names (creator_name TEXT PRIMARY KEY)")
    assert "IF OBJECT_ID(N'tempdb..#requested_pr_creator_names', N'U') IS NULL" in sql
    assert "CREATE TABLE #requested_pr_creator_names (creator_name NVARCHAR(450) PRIMARY KEY)" in sql

    lookup_sql, _, _ = adapter()._translate(
        "SELECT 1 WHERE EXISTS (SELECT 1 FROM requested_pr_creator_names x "
        "WHERE x.creator_name=p.pr_creator_name)")
    assert "FROM #requested_pr_creator_names x" in lookup_sql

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
    assert "STRING_AGG(CONVERT(NVARCHAR(MAX), COALESCE(NULLIF(trim(step_name),''),'#N/A')), NCHAR(31))" in sql
    assert "GROUP_CONCAT" not in sql
    from app.database.sqlserver import Row
    row = Row(["stages"], [("Verify" + chr(31) + "Verify" + chr(31) + "Approve")])
    assert row["stages"] == "Verify,Approve"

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


def test_distinct_aggregate_values_are_deduplicated_without_losing_order():
    from app.database.sqlserver import Row
    separator = chr(31)
    row = Row(["po_numbers"], [("PO-1" + separator + "PO-1" + separator + "PO-2")])
    assert row["po_numbers"] == "PO-1,PO-2"


def test_super_admin_provisioning_requires_an_explicit_email():
    from provision_super_admin import build_parser

    email_action = next(action for action in build_parser()._actions if action.dest == "email")

    assert email_action.required
    assert email_action.default is None
