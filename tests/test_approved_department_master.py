import sqlite3
from app.services.department_master import ensure_department_master, lookup_department, read_master


def test_approved_master_is_confirmed_and_exact_code_based():
    conn=sqlite3.connect(':memory:')
    conn.row_factory=sqlite3.Row
    conn.execute('CREATE TABLE dashboard_config(config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL)')
    payload=ensure_department_master(conn)
    assert len(payload['records']) == 139
    assert conn.execute("SELECT COUNT(*) FROM department_storage_master WHERE mapping_status='CONFIRMED'").fetchone()[0] == 139
    sample=payload['records'][0]
    assert lookup_department(conn, sample['plant_code'], sample['storage_location_code']) == sample['department']
    assert lookup_department(conn, sample['plant_code'], '999999') == 'Unmapped'
    assert lookup_department(conn, '', sample['storage_location_code']) == 'Unmapped'


def test_department_master_does_not_match_by_name_only():
    conn=sqlite3.connect(':memory:')
    conn.row_factory=sqlite3.Row
    conn.execute('CREATE TABLE dashboard_config(config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL)')
    payload=ensure_department_master(conn)
    sample=payload['records'][0]
    assert lookup_department(conn, sample['plant_code'], sample['storage_location_name']) == 'Unmapped'
