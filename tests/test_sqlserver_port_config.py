from app.database.sqlserver import _connection_string, DatabaseConfigurationError


def _set_sql_auth(monkeypatch, **overrides):
    values = {
        "JSW_SQLSERVER_HOST": "172.21.25.113",
        "JSW_SQLSERVER_PORT": "1433",
        "JSW_SQLSERVER_DATABASE": "CPTControlTower",
        "JSW_SQLSERVER_AUTH": "sql",
        "JSW_SQLSERVER_USERNAME": "sa",
        "JSW_SQLSERVER_PASSWORD": "not-a-real-password",
        "JSW_SQLSERVER_DRIVER": "ODBC Driver 18 for SQL Server",
        "JSW_SQLSERVER_ENCRYPT": "yes",
        "JSW_SQLSERVER_TRUST_CERT": "no",
    }
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def test_sqlserver_connection_string_includes_host_port_and_sql_auth(monkeypatch):
    _set_sql_auth(monkeypatch)
    value = _connection_string()
    assert "SERVER={172.21.25.113,1433}" in value
    assert "DATABASE={CPTControlTower}" in value
    assert "UID={sa}" in value
    assert "Encrypt=yes" in value
    assert "TrustServerCertificate=no" in value


def test_sqlserver_port_must_be_valid(monkeypatch):
    _set_sql_auth(monkeypatch, JSW_SQLSERVER_PORT="70000")
    try:
        _connection_string()
    except DatabaseConfigurationError as exc:
        assert "JSW_SQLSERVER_PORT" in str(exc)
    else:
        raise AssertionError("Invalid SQL Server port was accepted")
