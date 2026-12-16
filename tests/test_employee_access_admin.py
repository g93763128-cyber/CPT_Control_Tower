import asyncio
import json
from pathlib import Path
from starlette.requests import Request
import app.legacy as legacy


def _request(payload):
    body=json.dumps(payload).encode()
    sent=False
    async def receive():
        nonlocal sent
        if not sent:
            sent=True
            return {'type':'http.request','body':body,'more_body':False}
        return {'type':'http.request','body':b'','more_body':False}
    return Request({'type':'http','method':'POST','path':'/api/admin/users','headers':[(b'content-type',b'application/json')]},receive)


def test_dashboard_user_email_migration_and_save(tmp_path, monkeypatch):
    db_path=tmp_path/'admin.db'
    monkeypatch.setattr(legacy,'DB',db_path)
    # Simulate an older database with no email column.
    import sqlite3
    c=sqlite3.connect(db_path)
    c.execute('''CREATE TABLE dashboard_users(
        employee_id TEXT PRIMARY KEY, display_name TEXT NOT NULL DEFAULT '',
        role TEXT NOT NULL, department TEXT NOT NULL DEFAULT '',
        plant_codes_json TEXT NOT NULL DEFAULT '[]', active INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT NOT NULL)''')
    c.execute('CREATE TABLE dashboard_config(config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL)')
    c.commit(); c.close()
    with legacy.db() as c:
        legacy._ensure_supply_admin_tables(c)
        cols={r['name'] for r in c.execute('PRAGMA table_info(dashboard_users)')}
        assert 'email' in cols
    token=legacy._AUTH_USER.set({'role':'SUPER_ADMIN','employeeId':'1105520'})
    try:
        payload={'email':'test.user@jsw.in','display_name':'Test User',
                 'role':'ALL_DEPARTMENT','department':'','plant_codes':['1007','1029']}
        result=asyncio.run(legacy.admin_save_user(_request(payload)))
        assert result['saved'] is True
        assert result['email']=='test.user@jsw.in'
        with legacy.db() as c:
            row=c.execute('SELECT employee_id,email,role,plant_codes_json FROM dashboard_users WHERE LOWER(email)=LOWER(?)',('test.user@jsw.in',)).fetchone()
            assert row['email']=='test.user@jsw.in'
            assert row['role']=='ALL_DEPARTMENT'
            assert json.loads(row['plant_codes_json'])==list(legacy.SUPPLY_PLANT_MASTER)
    finally:
        legacy._AUTH_USER.reset(token)


def test_dashboard_user_updates_existing_email_identity(tmp_path, monkeypatch):
    db_path=tmp_path/'admin-duplicate.db'
    monkeypatch.setattr(legacy,'DB',db_path)
    with legacy.db() as c:
        c.execute('CREATE TABLE dashboard_config(config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL)')
        legacy._ensure_supply_admin_tables(c)
        c.execute("INSERT INTO dashboard_users(employee_id,email,role,updated_at) VALUES('111','same@jsw.in','ALL_DEPARTMENT','now')")
        c.commit()
    token=legacy._AUTH_USER.set({'role':'SUPER_ADMIN','employeeId':'1105520'})
    try:
        payload={'email':'same@jsw.in','display_name':'Other','role':'ALL_DEPARTMENT','plant_codes':['1007']}
        result=asyncio.run(legacy.admin_save_user(_request(payload)))
        assert result['saved'] is True
        with legacy.db() as c:
            rows=c.execute("SELECT COUNT(*) FROM dashboard_users WHERE LOWER(email)=LOWER('same@jsw.in')").fetchone()[0]
            assert rows==1
            row=c.execute("SELECT display_name FROM dashboard_users WHERE LOWER(email)=LOWER('same@jsw.in')").fetchone()
            assert row['display_name']=='Other'
    finally:
        legacy._AUTH_USER.reset(token)


def test_legacy_role_values_are_migrated_to_canonical_names(tmp_path, monkeypatch):
    db_path = tmp_path / 'legacy-roles.db'
    monkeypatch.setattr(legacy, 'DB', db_path)
    monkeypatch.setattr(legacy, '_SCHEMA_READY', False)
    import sqlite3
    c = sqlite3.connect(db_path)
    c.execute('CREATE TABLE dashboard_config(config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL)')
    c.execute('''CREATE TABLE dashboard_users(
        employee_id TEXT PRIMARY KEY, display_name TEXT NOT NULL DEFAULT '',
        role TEXT NOT NULL, department TEXT NOT NULL DEFAULT '',
        plant_codes_json TEXT NOT NULL DEFAULT '[]', active INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT NOT NULL, email TEXT NOT NULL DEFAULT '')''')
    c.execute("INSERT INTO dashboard_users(employee_id,role,updated_at) VALUES('old-viewer','VIEWER','now')")
    c.execute("INSERT INTO dashboard_users(employee_id,role,updated_at) VALUES('old-dept','DEPARTMENT_USER','now')")
    c.commit(); c.close()
    try:
        with legacy.db() as conn:
            legacy._ensure_supply_admin_tables(conn)
            rows = {r['employee_id']: r['role'] for r in conn.execute('SELECT employee_id,role FROM dashboard_users')}
        assert rows == {'old-viewer': 'ALL_DEPARTMENT', 'old-dept': 'USER_DEPARTMENT'}
    finally:
        monkeypatch.setattr(legacy, '_SCHEMA_READY', False)
