"""Direct authorization and department-isolation regression tests."""
import asyncio
from starlette.requests import Request
import app.legacy as legacy


def _request(method='GET', path='/api/summary', role='ALL_DEPARTMENT'):
    headers=[(b'host',b'testserver')]
    if method not in ('GET','HEAD','OPTIONS'):
        headers += [(b'content-type',b'application/json'),(b'content-length',b'2'),(b'origin',b'http://testserver')]
    async def receive():
        return {'type':'http.request','body':b'{}','more_body':False}
    req=Request({'type':'http','method':method,'path':path,'headers':headers},receive)
    req.state.authenticated_user={'role':role,'department':'BF1','employeeId':'test','plantCodes':['1007','1020']}
    return req


def test_admin_read_endpoints_are_super_admin_only(monkeypatch):
    async def passthrough(fn,*args,**kwargs): return fn(*args,**kwargs)
    monkeypatch.setattr(legacy,'run_in_threadpool',passthrough)
    async def next_call(request):
        from starlette.responses import JSONResponse
        return JSONResponse({'ok':True})
    for role in ('ALL_DEPARTMENT','USER_DEPARTMENT'):
        response=asyncio.run(legacy.enforce_demo_rbac(_request(path='/api/admin/users',role=role),next_call))
        assert response.status_code==403


def test_all_department_is_read_only_for_mutating_api(monkeypatch):
    async def passthrough(fn,*args,**kwargs): return fn(*args,**kwargs)
    monkeypatch.setattr(legacy,'run_in_threadpool',passthrough)
    async def next_call(request):
        from starlette.responses import JSONResponse
        return JSONResponse({'ok':True})
    response=asyncio.run(legacy.enforce_demo_rbac(_request('POST','/api/dashboard-settings','ALL_DEPARTMENT'),next_call))
    assert response.status_code==403


def test_user_department_can_use_read_only_search_post_but_not_admin_mutation(monkeypatch):
    async def passthrough(fn,*args,**kwargs):
        if fn is legacy._resolve_department_scope: return args[0]
        return fn(*args,**kwargs)
    monkeypatch.setattr(legacy,'run_in_threadpool',passthrough)
    async def next_call(request):
        from starlette.responses import JSONResponse
        return JSONResponse({'role':legacy._AUTH_USER.get()['role']})
    allowed=asyncio.run(legacy.enforce_demo_rbac(_request('POST','/api/records/search','USER_DEPARTMENT'),next_call))
    assert allowed.status_code==200
    denied=asyncio.run(legacy.enforce_demo_rbac(_request('POST','/api/dashboard-settings','USER_DEPARTMENT'),next_call))
    assert denied.status_code==403


def test_department_pair_scope_filters_real_rows(tmp_path, monkeypatch):
    import sqlite3
    db=sqlite3.connect(':memory:')
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE pending_tasks(pr_number TEXT, plant TEXT, storage_location_code TEXT)')
    db.executemany('INSERT INTO pending_tasks VALUES(?,?,?)',[
        ('BF1-1','1007','C001'),('BF1-2','1020','C002'),('SMS-1','1007','S001'),('ANJ-1','1029','A001')])
    token=legacy._AUTH_USER.set({'role':'USER_DEPARTMENT','department':'BF1','storage_location_pairs':[
        {'plant_code':'1007','storage_location_code':'C001'},
        {'plant_code':'1020','storage_location_code':'C002'}]})
    try:
        where=[]; args=[]
        legacy._append_department_pair_scope(where,args,'')
        rows=db.execute('SELECT pr_number FROM pending_tasks WHERE '+' AND '.join(where),args).fetchall()
        assert {r['pr_number'] for r in rows}=={'BF1-1','BF1-2'}
    finally:
        legacy._AUTH_USER.reset(token)
        db.close()


def test_scope_sql_no_longer_hardcodes_dolvi_plant_1007():
    token=legacy._AUTH_USER.set({'role':'USER_DEPARTMENT','department':'BF1'})
    try:
        assert '1007' not in legacy.scope_sql('all')
        assert 'dolvi' not in legacy.scope_sql('all').lower()
    finally:
        legacy._AUTH_USER.reset(token)


def test_department_scope_applied_to_all_aggregate_read_paths():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/'app'/'legacy.py').read_text(encoding='utf-8')
    expected={
        'task_map':("def task_map(","def normset(","_append_department_pair_scope(where,args,'')"),
        'summary':("def summary(","@app.get('/api/vertical-owners')","_append_department_pair_scope(where,args,'')"),
        'filters':("def filters(","def department_options(","_append_department_pair_scope(prefix_where,prefix_args,'')"),
        'unmapped':("def unmapped_prs(","@app.get('/api/unmapped-prs.xlsx')","_append_department_pair_scope(where,args,'')"),
        'data_quality':("def data_quality(","def _excel_safe(","_append_department_pair_scope(where,args,'')"),
    }
    for name,(start,end,needle) in expected.items():
        section=source[source.index(start):source.index(end,source.index(start))]
        assert needle in section, f'{name} missing department scope'


def test_role_change_revokes_existing_session(tmp_path, monkeypatch):
    import hashlib, json
    from datetime import timedelta
    db_path=tmp_path/'session-role-change.db'
    monkeypatch.setattr(legacy,'DB',db_path)
    monkeypatch.setattr(legacy,'_SCHEMA_READY',False)
    token='test-session-token'
    user={'employeeId':'111','email':'user@jsw.in','role':'ALL_DEPARTMENT','department':'','plantCodes':['1007']}
    with legacy.db() as c:
        c.execute('CREATE TABLE dashboard_config(config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL)')
        legacy._ensure_supply_admin_tables(c)
        legacy._ensure_auth_sessions(c)
        c.execute("INSERT INTO dashboard_users(employee_id,email,role,department,plant_codes_json,active,updated_at) VALUES(?,?,?,?,?,1,'now')",
                  ('111','user@jsw.in','USER_DEPARTMENT','BF1','[\"1007\"]'))
        now=legacy._now_dt()
        c.execute("INSERT INTO auth_sessions(token_hash,user_json,expires_at,created_at,employee_key,last_seen_at,last_activity_at) VALUES(?,?,?,?,?,?,?)",
                  (hashlib.sha256(token.encode()).hexdigest(),json.dumps(user),(now+timedelta(hours=1)).isoformat(),now.isoformat(),'111',now.isoformat(),now.isoformat()))
        c.commit()
    assert legacy._read_auth_user(token) is None
    with legacy.db() as c:
        assert c.execute('SELECT COUNT(*) FROM auth_sessions').fetchone()[0]==0


def test_department_change_revokes_existing_session(tmp_path, monkeypatch):
    import hashlib, json
    from datetime import timedelta
    db_path=tmp_path/'session-department-change.db'
    monkeypatch.setattr(legacy,'DB',db_path)
    monkeypatch.setattr(legacy,'_SCHEMA_READY',False)
    token='test-session-department-token'
    user={'employeeId':'112','email':'dept@jsw.in','role':'USER_DEPARTMENT','department':'BF1','plantCodes':['1007']}
    with legacy.db() as c:
        c.execute('CREATE TABLE dashboard_config(config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL)')
        legacy._ensure_supply_admin_tables(c)
        legacy._ensure_auth_sessions(c)
        c.execute("INSERT INTO dashboard_users(employee_id,email,role,department,plant_codes_json,active,updated_at) VALUES(?,?,?,?,?,1,'now')",
                  ('112','dept@jsw.in','USER_DEPARTMENT','SMS','[\"1007\"]'))
        now=legacy._now_dt()
        c.execute("INSERT INTO auth_sessions(token_hash,user_json,expires_at,created_at,employee_key,last_seen_at,last_activity_at) VALUES(?,?,?,?,?,?,?)",
                  (hashlib.sha256(token.encode()).hexdigest(),json.dumps(user),(now+timedelta(hours=1)).isoformat(),now.isoformat(),'112',now.isoformat(),now.isoformat()))
        c.commit()
    assert legacy._read_auth_user(token) is None


def test_po_department_scope_uses_any_retained_pr_workflow_snapshot():
    token=legacy._AUTH_USER.set({'role':'USER_DEPARTMENT','department':'BF1'})
    try:
        where=[]; args=[]
        legacy._append_department_pair_scope(where,args,'po.',po_table=True)
        sql=' '.join(where)
        assert 'dept_pt.snapshot_id=po.snapshot_id' not in sql
        assert 'dept_pt.pr_number=po.pr_number' in sql
        assert args==['BF1']
    finally:
        legacy._AUTH_USER.reset(token)


def test_pr_detail_scopes_current_po_and_po_history():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/'app'/'legacy.py').read_text(encoding='utf-8')
    section=source[source.index("@app.get('/api/pr/{pr_number}')"):source.index("@app.get('/api/", source.index("@app.get('/api/pr/{pr_number}')")+10)]
    assert "_append_department_pair_scope(po_where,po_args,'',po_table=True)" in section
    assert "_append_department_pair_scope(po_history_where,po_history_args,'po.',po_table=True)" in section
    assert "_append_department_pair_scope(po_creator_where,po_creator_args,'',po_table=True)" in section


def test_importer_defaults_to_configured_onedrive_folder():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/'import_ariba_reports.py').read_text(encoding='utf-8')
    assert 'JSW_ARIBA_SOURCE_DIR' in source
    assert r'C:\Users\1105520\OneDrive - JSW\PO_Database' in source
    assert 'nargs="*"' in source
    assert 'p.suffix.lower() in {".xlsx", ".xlsm"}' in source
    assert 'p.name.startswith(("~$", "."))' in source
