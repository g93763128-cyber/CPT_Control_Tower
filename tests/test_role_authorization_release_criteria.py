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


def test_auth_provider_config_is_public_for_the_sign_in_page():
    async def next_call(request):
        from starlette.responses import JSONResponse
        return JSONResponse({'ok':True})
    response=asyncio.run(legacy.enforce_demo_rbac(_request(path='/api/auth/config'),next_call))
    assert response.status_code==200


def test_auth_provider_config_is_public_through_the_composed_app():
    from fastapi.testclient import TestClient
    from app.main import app

    response = TestClient(app).get('/api/auth/config')

    assert response.status_code == 200
    assert response.json()['authProvider'] in ('ldap', 'local')
    assert isinstance(response.json()['ldapEnabled'], bool)


def test_login_returns_service_unavailable_when_sql_account_lookup_fails(monkeypatch):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app.api import auth as auth_api
    from app.database.sqlserver import DatabaseError
    from app.main import app

    monkeypatch.setenv('JSW_ENVIRONMENT', 'production')
    monkeypatch.setenv('JSW_AUTH_PROVIDER', 'ldap')
    monkeypatch.setattr(auth_api, 'get_auth_provider', lambda: 'ldap')
    monkeypatch.setattr(
        auth_api,
        'authenticate_ldap_sync',
        lambda email, password: SimpleNamespace(
            display_name='Test User',
            username=email,
            email=email,
            identities=[email],
            employee_no=None,
        ),
    )
    def account_lookup_failed(identity, email):
        raise DatabaseError('connection failed')

    monkeypatch.setattr(auth_api, 'find_dashboard_account', account_lookup_failed)
    monkeypatch.setattr(auth_api, 'check_rate_limit', lambda email, ip: (('account', email), ('ip', ip)))

    response = TestClient(app).post(
        '/api/auth/login',
        headers={'Origin': 'http://testserver'},
        json={'username': 'person@jsw.in', 'password': 'not-logged'},
    )

    assert response.status_code == 503
    assert 'SQL Server is temporarily unavailable' in response.json()['detail']


def test_login_accepts_matching_host_origin():
    req=_request('POST','/api/auth/login')
    req.scope['headers']=[(b'host',b'testserver'),
                          (b'content-type',b'application/json'),(b'content-length',b'2'),
                          (b'origin',b'http://testserver')]
    async def next_call(request):
        from starlette.responses import JSONResponse
        return JSONResponse({'ok':True})
    response=asyncio.run(legacy.enforce_demo_rbac(req,next_call))
    assert response.status_code==200


def test_login_rejects_origin_host_mismatch():
    req=_request('POST','/api/auth/login')
    req.scope['headers']=[(b'host',b'testserver'),
                          (b'content-type',b'application/json'),(b'content-length',b'2'),
                          (b'origin',b'https://other.example.invalid:8446')]
    async def next_call(request):
        from starlette.responses import JSONResponse
        return JSONResponse({'ok':True})
    response=asyncio.run(legacy.enforce_demo_rbac(req,next_call))
    assert response.status_code==403


def test_login_still_rejects_cross_site_fetch():
    req=_request('POST','/api/auth/login')
    req.scope['headers']=[(b'host',b'testserver'),
                          (b'content-type',b'application/json'),(b'content-length',b'2'),
                          (b'origin',b'http://testserver'),(b'sec-fetch-site',b'cross-site')]
    async def next_call(request):
        from starlette.responses import JSONResponse
        return JSONResponse({'ok':True})
    response=asyncio.run(legacy.enforce_demo_rbac(req,next_call))
    assert response.status_code==403


def test_config_audit_retention_uses_two_calendar_months():
    from datetime import datetime
    assert legacy._config_audit_cutoff(datetime(2026, 5, 31, 12, 30, 0)) == '2026-03-31T12:30:00'
    assert legacy._config_audit_cutoff(datetime(2024, 4, 30, 12, 30, 0)) == '2024-02-29T12:30:00'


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


def test_department_pair_scope_filters_real_rows():
    token=legacy._AUTH_USER.set({'role':'USER_DEPARTMENT','department':'BF1','storage_location_pairs':[
        {'plant_code':'1007','storage_location_code':'C001'},
        {'plant_code':'1020','storage_location_code':'C002'}]})
    try:
        where=[]; args=[]
        legacy._append_department_pair_scope(where,args,'')
        sql = ' AND '.join(where)
        assert 'EXISTS (SELECT 1 FROM department_storage_master dept_scope' in sql
        assert 'dept_scope.plant_code=plant' in sql
        assert 'dept_scope.storage_location_code=storage_location_code' in sql
        assert 'dept_scope.plant_code IN (?,?)' in sql
        assert args == ['BF1', '1007', '1020']
    finally:
        legacy._AUTH_USER.reset(token)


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
        'task_map':("def task_map(","def movement_calc(","_append_department_pair_scope(where,args,'')"),
        'summary':("def summary(","@app.get('/api/vertical-owners')","_append_department_pair_scope(pt_where,pt_args,'')"),
        'filters':("def filters(","def department_options(","_append_department_pair_scope(prefix_where,prefix_args,'')"),
        'unmapped':("def unmapped_prs(","@app.get('/api/unmapped-prs.xlsx')","_append_department_pair_scope(where,args,'')"),
    }
    for name,(start,end,needle) in expected.items():
        section=source[source.index(start):source.index(end,source.index(start))]
        assert needle in section, f'{name} missing department scope'


def test_role_change_revokes_existing_session(monkeypatch):
    import hashlib, json
    from contextlib import contextmanager
    from datetime import timedelta
    import app.auth.service as auth_service

    token = 'test-session-token'
    user = {'employeeId': '111', 'email': 'user@jsw.in', 'role': 'ALL_DEPARTMENT', 'department': '', 'plantCodes': ['1007']}
    now = auth_service.now_utc()
    deleted = []

    class _Row(dict):
        pass

    class _Cur:
        def __init__(self, row=None):
            self._row = row

        def fetchone(self):
            return self._row

    class _FakeConn:
        def execute(self, sql, params=()):
            if 'DELETE FROM auth_sessions' in sql:
                deleted.append(params[0])
                return _Cur(None)
            if 'FROM auth_sessions' in sql:
                return _Cur(_Row(
                    user_json=json.dumps(user),
                    last_seen_at=now.isoformat(),
                    last_activity_at=now.isoformat(),
                    expires_at=(now + timedelta(hours=1)).isoformat(),
                ))
            if 'FROM dashboard_users' in sql:
                return _Cur(_Row(
                    employee_id='111', role='USER_DEPARTMENT', department='BF1',
                    plant_codes_json='["1007"]', active=1, email='user@jsw.in',
                ))
            if 'DELETE FROM auth_sessions' in sql:
                deleted.append(params[0])
            return _Cur(None)

        def commit(self):
            pass

    @contextmanager
    def _fake_db():
        yield _FakeConn()

    monkeypatch.setattr(auth_service, 'db', _fake_db)
    assert auth_service.read_auth_user(token) is None
    assert deleted == [hashlib.sha256(token.encode()).hexdigest()]


def test_department_change_revokes_existing_session(monkeypatch):
    import hashlib, json
    from contextlib import contextmanager
    from datetime import timedelta
    import app.auth.service as auth_service

    token = 'test-session-department-token'
    user = {'employeeId': '112', 'email': 'dept@jsw.in', 'role': 'USER_DEPARTMENT', 'department': 'BF1', 'plantCodes': ['1007']}
    now = auth_service.now_utc()
    deleted = []

    class _Row(dict):
        pass

    class _Cur:
        def __init__(self, row=None):
            self._row = row

        def fetchone(self):
            return self._row

    class _FakeConn:
        def execute(self, sql, params=()):
            if 'DELETE FROM auth_sessions' in sql:
                deleted.append(params[0])
                return _Cur(None)
            if 'FROM auth_sessions' in sql:
                return _Cur(_Row(
                    user_json=json.dumps(user),
                    last_seen_at=now.isoformat(),
                    last_activity_at=now.isoformat(),
                    expires_at=(now + timedelta(hours=1)).isoformat(),
                ))
            if 'FROM dashboard_users' in sql:
                return _Cur(_Row(
                    employee_id='112', role='USER_DEPARTMENT', department='SMS',
                    plant_codes_json='["1007"]', active=1, email='dept@jsw.in',
                ))
            if 'DELETE FROM auth_sessions' in sql:
                deleted.append(params[0])
            return _Cur(None)

        def commit(self):
            pass

    @contextmanager
    def _fake_db():
        yield _FakeConn()

    monkeypatch.setattr(auth_service, 'db', _fake_db)
    assert auth_service.read_auth_user(token) is None
    assert deleted == [hashlib.sha256(token.encode()).hexdigest()]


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


