from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from datetime import date, timedelta
from collections import Counter
import os, csv, io, re, json, zipfile, hashlib, datetime, threading, sys, secrets, contextvars, time, logging, tempfile
from contextlib import contextmanager
from starlette.concurrency import run_in_threadpool

# Load LDAP authentication once at application startup. Keep import failures
# separate from authentication failures so the login handler cannot crash with
# UnboundLocalError while trying to catch an exception that was never imported.
_LDAP_IMPORT_ERROR = None
try:
    from app.auth.ldap_auth import authenticate as _ldap_authenticate, LDAPAuthenticationError
except Exception as _ldap_exc:
    _LDAP_IMPORT_ERROR = _ldap_exc
    class LDAPAuthenticationError(Exception):
        pass

    def _ldap_authenticate(email, password):
        raise LDAPAuthenticationError(
            "LDAP authentication module could not be loaded. Check server dependencies and application logs."
        ) from _LDAP_IMPORT_ERROR

_auth_logger = logging.getLogger("jsw.auth")
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.formatting.rule import CellIsRule
from app.services.department_master import ensure_department_master, lookup_department, MASTER_VERSION as DEPARTMENT_MASTER_VERSION
from app.auth.permissions import normalize_role

# Resolve bundled read-only application assets separately from per-user writable data.
if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
    BASE=Path(sys._MEIPASS)
else:
    BASE=Path(__file__).resolve().parents[1]
# Test-only local SQLite adapter path; production connections use SQL Server.
DATA_DIR=Path(os.environ.get('JSW_DATA_DIR', str(BASE/'PO_Database'))).expanduser().resolve()
DB=DATA_DIR/'_test_only.sqlite'
app=FastAPI(title='JSW PR-to-PO Control Tower',version='1.0.0',docs_url=None,redoc_url=None,openapi_url=None)
BUILD_ID='JSW-PRPO-SQL-MIGRATIONS-16DEC2026'

# -------------------- Authentication / server-side session boundary --------------------
# LDAP-only authentication. Application roles are assigned separately after
# the first Super Admin is provisioned through the approved admin process.
_AUTH_PROVIDER = os.getenv('JSW_AUTH_PROVIDER', 'ldap').strip().lower()
_AUTH_USER = contextvars.ContextVar('jsw_auth_user', default=None)
_BF1_STORAGE_LOCATIONS = ('CS-BF MECH','CS-BF INST','CS-BF ELT','CS-BF-OPR','SUB-BF ELT &INST')

# Ariba Excel ingestion is handled by the separate administrator-side importer utility.


# One active browser session per employee. Heartbeat checks connectivity;
# authenticated API calls update the inactivity clock.
SESSION_NETWORK_TIMEOUT_SECONDS = 5 * 60
SESSION_IDLE_TIMEOUT_SECONDS = 30 * 60
SESSION_HEARTBEAT_INTERVAL_SECONDS = 30
LOGIN_WINDOW_SECONDS = 300
LOGIN_MAX_ATTEMPTS = 8
LOGIN_MAX_IP_ATTEMPTS = 40
_LOGIN_ATTEMPTS = {}
_LOGIN_ATTEMPTS_LOCK = threading.Lock()
_SCHEMA_READY = False
def _now_dt():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def _ensure_auth_sessions(c, *, prune_expired=False):
    if not _SCHEMA_READY:
        c.execute("""CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash TEXT PRIMARY KEY, user_json TEXT NOT NULL,
            expires_at TEXT NOT NULL, created_at TEXT NOT NULL,
            employee_key TEXT, last_seen_at TEXT, last_activity_at TEXT
        )""")
        columns = c.columns('auth_sessions')
        for name in ('employee_key', 'last_seen_at', 'last_activity_at'):
            if name not in columns:
                c.execute(f'ALTER TABLE auth_sessions ADD COLUMN {name} TEXT')
        c.execute('CREATE INDEX IF NOT EXISTS idx_auth_sessions_employee ON auth_sessions(employee_key)')
    if prune_expired:
        now = _now_dt()
        network_cutoff = (now - datetime.timedelta(seconds=SESSION_NETWORK_TIMEOUT_SECONDS)).isoformat()
        idle_cutoff = (now - datetime.timedelta(seconds=SESSION_IDLE_TIMEOUT_SECONDS)).isoformat()
        c.execute("DELETE FROM auth_sessions WHERE expires_at<=? OR COALESCE(last_seen_at,created_at) < ? OR COALESCE(last_activity_at,created_at) < ?", (now.isoformat(), network_cutoff, idle_cutoff))


def _read_auth_user(token, *, touch_activity=False, touch_heartbeat=False):
    if not token:
        return None
    digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
    now = _now_dt()
    network_cutoff = (now - datetime.timedelta(seconds=SESSION_NETWORK_TIMEOUT_SECONDS)).isoformat()
    idle_cutoff = (now - datetime.timedelta(seconds=SESSION_IDLE_TIMEOUT_SECONDS)).isoformat()
    with db() as c:
        _ensure_auth_sessions(c)
        row = c.execute('SELECT user_json,last_seen_at,last_activity_at,expires_at FROM auth_sessions WHERE token_hash=?', (digest,)).fetchone()
        if not row:
            return None
        if (str(row['expires_at'] or '') <= now.isoformat() or
                str(row['last_seen_at'] or '') < network_cutoff or
                str(row['last_activity_at'] or '') < idle_cutoff):
            c.execute('DELETE FROM auth_sessions WHERE token_hash=?', (digest,))
            c.commit()
            return None
        try:
            user = json.loads(row['user_json'])
        except Exception:
            return None
        # The employee registry is authoritative. A role, department, plant-scope,
        # or active-status change invalidates the old session on its next request.
        employee_id = str(user.get('employeeId') or '').strip()
        email = str(user.get('email') or '').strip().lower()
        account = c.execute(
            "SELECT employee_id,role,department,plant_codes_json,active,email FROM dashboard_users "
            "WHERE LOWER(TRIM(employee_id))=LOWER(TRIM(?)) OR LOWER(TRIM(email))=LOWER(TRIM(?)) LIMIT 1",
            (employee_id, email)
        ).fetchone()
        if not account or not bool(account['active']):
            c.execute('DELETE FROM auth_sessions WHERE token_hash=?', (digest,))
            c.commit()
            return None
        try:
            current_plants = json.loads(account['plant_codes_json'] or '[]')
        except Exception:
            current_plants = []
        current_role = str(account['role']).upper()
        scope_changed = (current_role == 'USER_DEPARTMENT' and
                         str(account['department'] or '') != str(user.get('department') or ''))
        plant_scope_changed = (current_role != 'SUPER_ADMIN' and
                               sorted(map(str, current_plants)) != sorted(map(str, user.get('plantCodes') or [])))
        if current_role != str(user.get('role') or '').upper() or scope_changed or plant_scope_changed:
            c.execute('DELETE FROM auth_sessions WHERE token_hash=?', (digest,))
            c.commit()
            return None
        stamp = now.isoformat()
        if touch_heartbeat:
            c.execute('UPDATE auth_sessions SET last_seen_at=? WHERE token_hash=?', (stamp, digest))
            c.commit()
        elif touch_activity:
            c.execute('UPDATE auth_sessions SET last_seen_at=?,last_activity_at=? WHERE token_hash=?', (stamp, stamp, digest))
            c.commit()
        return user

def _find_dashboard_account(identity, ad_email):
    with db() as c:
        _ensure_supply_admin_tables(c)
        email_candidates = [ad_email, identity.email,
                            *(x for x in (identity.identities or []) if '@' in str(x))]
        seen=set()
        for candidate in email_candidates:
            candidate=str(candidate or '').strip()
            if not candidate or candidate.casefold() in seen:
                continue
            seen.add(candidate.casefold())
            row = c.execute(
                """SELECT employee_id,display_name,role,department,plant_codes_json,active,email
                   FROM dashboard_users
                   WHERE LOWER(TRIM(email))=LOWER(TRIM(?))
                   LIMIT 1""", (candidate,)
            ).fetchone()
            if row:
                return row
        employee_candidates=[identity.employee_no, identity.username, *list(identity.identities or [])]
        seen.clear()
        for candidate in employee_candidates:
            candidate=str(candidate or '').strip()
            if not candidate or candidate.casefold() in seen:
                continue
            seen.add(candidate.casefold())
            row=c.execute(
                """SELECT employee_id,display_name,role,department,plant_codes_json,active,email
                   FROM dashboard_users
                   WHERE LOWER(TRIM(employee_id))=LOWER(TRIM(?))
                   LIMIT 1""",(candidate,)
            ).fetchone()
            if row:
                return row
    return None

def _create_auth_session(account, digest, employee_key, now, stamp):
    from app.database.sqlserver import UniqueConstraintError
    with db() as c:
        _ensure_auth_sessions(c, prune_expired=True)
        c.commit()
        c.execute('BEGIN IMMEDIATE')
        active = c.execute('SELECT token_hash FROM auth_sessions WHERE employee_key=? AND last_seen_at>=? AND last_activity_at>=? LIMIT 1',
                           (employee_key, (now-datetime.timedelta(seconds=SESSION_NETWORK_TIMEOUT_SECONDS)).isoformat(),
                            (now-datetime.timedelta(seconds=SESSION_IDLE_TIMEOUT_SECONDS)).isoformat())).fetchone()
        if active:
            c.rollback()
            raise HTTPException(status_code=409, detail='This account already has an active Control Tower session on another browser or device. Log out there, or wait for the session to expire.')
        try:
            c.execute('INSERT INTO auth_sessions(token_hash,user_json,expires_at,created_at,employee_key,last_seen_at,last_activity_at) VALUES(?,?,?,?,?,?,?)',
                      (digest, json.dumps(account), (now+datetime.timedelta(hours=8)).isoformat(), stamp, employee_key, stamp, stamp))
        except UniqueConstraintError as exc:
            c.rollback()
            raise HTTPException(status_code=409, detail='This account already has an active Control Tower session. Log out there, or wait for the session to expire.') from exc
        c.commit()

@app.post('/api/auth/login')
async def auth_login(request: Request):
    if int(request.headers.get('content-length') or 0) > 16_384:
        raise HTTPException(status_code=413, detail='Login request is too large.')
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail='Invalid login request.') from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail='Invalid login request.')
    ad_email = str(payload.get('username','')).strip()
    password = str(payload.get('password',''))
    client_ip = request.client.host if request.client else 'unknown'
    attempt_key = ('account', ad_email.casefold())
    ip_key = ('ip', client_ip)
    now_mono = time.monotonic()
    with _LOGIN_ATTEMPTS_LOCK:
        for key, attempts in list(_LOGIN_ATTEMPTS.items()):
            fresh = [stamp for stamp in attempts if now_mono - stamp < LOGIN_WINDOW_SECONDS]
            if fresh:
                _LOGIN_ATTEMPTS[key] = fresh
            else:
                _LOGIN_ATTEMPTS.pop(key, None)
        if len(_LOGIN_ATTEMPTS) > 10_000:
            oldest = sorted(_LOGIN_ATTEMPTS.items(), key=lambda item: item[1][-1] if item[1] else 0)
            for key, _ in oldest[:len(_LOGIN_ATTEMPTS) - 8_000]:
                _LOGIN_ATTEMPTS.pop(key, None)
        if (len(_LOGIN_ATTEMPTS.get(attempt_key, [])) >= LOGIN_MAX_ATTEMPTS or
                len(_LOGIN_ATTEMPTS.get(ip_key, [])) >= LOGIN_MAX_IP_ATTEMPTS):
            raise HTTPException(status_code=429, detail='Too many sign-in attempts. Try again in a few minutes.')
        _LOGIN_ATTEMPTS.setdefault(attempt_key, []).append(now_mono)
        _LOGIN_ATTEMPTS.setdefault(ip_key, []).append(now_mono)
    if _AUTH_PROVIDER == 'ldap':
        # AD verifies the password; the local dashboard user registry grants
        # the application role and plant/department scope. AD membership alone
        # never grants Super Admin or data access.
        try:
            if _LDAP_IMPORT_ERROR is not None:
                _auth_logger.exception("LDAP authentication module import failed", exc_info=_LDAP_IMPORT_ERROR)
            identity = await run_in_threadpool(_ldap_authenticate, ad_email, password)
        except LDAPAuthenticationError as exc:
            message = str(exc)
            status = 503 if any(term in message.lower() for term in ('connect', 'configuration', 'disabled', 'could not be loaded', 'dependency', 'temporarily unavailable')) else 401
            if status == 401:
                raise HTTPException(status_code=401, detail='Sign-in failed. Check your credentials or contact the administrator.') from exc
            raise HTTPException(status_code=status, detail='Directory authentication is temporarily unavailable.') from exc
        except Exception as exc:
            # Never expose LDAP library details, server names, or credentials.
            raise HTTPException(status_code=503, detail='JSW directory authentication is temporarily unavailable.') from exc
        with _LOGIN_ATTEMPTS_LOCK:
            _LOGIN_ATTEMPTS.pop(attempt_key, None)
            _LOGIN_ATTEMPTS.pop(ip_key, None)

        account_row = await run_in_threadpool(_find_dashboard_account, identity, ad_email)
        if not account_row or not bool(account_row['active']):
            # Authentication-only pilot: prove that a JSW employee can sign in
            # to AD without granting any dashboard role or data access.
            return JSONResponse({
                'authenticated': True,
                'accessAssigned': False,
                'message': 'JSW authentication successful. Control Tower access has not yet been assigned. Please contact the Control Tower administrator.'
            })
        try:
            assigned_plants = json.loads(account_row['plant_codes_json'] or '[]')
        except Exception:
            assigned_plants = []
        role = normalize_role(account_row['role'])
        if role not in ('SUPER_ADMIN', 'USER_DEPARTMENT', 'ALL_DEPARTMENT'):
            raise HTTPException(status_code=403, detail='Your Control Tower role is invalid. Contact the administrator.')
        if role == 'SUPER_ADMIN':
            assigned_plants = ['1007','1020','1021','9041','9042','1029','1811']
        account = {
            'role': role,
            'employeeId': str(account_row['employee_id']),
            'plant': 'ALL' if role == 'SUPER_ADMIN' else (assigned_plants[0] if assigned_plants else ''),
            'plantCode': assigned_plants[0] if assigned_plants else '',
            'plantCodes': assigned_plants,
            'department': 'ALL' if role in ('SUPER_ADMIN','ALL_DEPARTMENT') else str(account_row['department'] or ''),
            'displayName': str(account_row['display_name'] or identity.display_name or identity.username),
            'email': str(account_row['email'] or identity.email or ''),
            'authProvider': 'JSW Active Directory'
        }
    else:
        raise HTTPException(status_code=503, detail='JSW LDAP authentication is the only enabled sign-in method. Contact IT to configure the directory connection.')
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
    now = _now_dt()
    stamp = now.isoformat()
    employee_key = str(account.get('employeeId') or account.get('email') or '').strip().casefold()
    if not employee_key:
        raise HTTPException(status_code=403, detail='Your account has no valid employee identity. Contact the administrator.')
    await run_in_threadpool(_create_auth_session, account, digest, employee_key, now, stamp)
    response = JSONResponse({'authenticated':True,'user':account})
    with _LOGIN_ATTEMPTS_LOCK:
        _LOGIN_ATTEMPTS.pop(attempt_key, None)
        _LOGIN_ATTEMPTS.pop(ip_key, None)
    cookie_secure = os.getenv('JSW_COOKIE_SECURE', '1').strip().lower() in {'1','true','yes','on'}
    response.set_cookie('jsw_prpo_session', token, httponly=True, samesite='lax', secure=cookie_secure, max_age=8*60*60, path='/')
    return response

@app.get('/api/auth/me')
def auth_me(request: Request):
    user = _read_auth_user(request.cookies.get('jsw_prpo_session',''), touch_activity=True)
    if not user:
        raise HTTPException(status_code=401, detail='Session expired. Please sign in again.')
    return {'authenticated':True,'user':user}

@app.post('/api/auth/activity')
def auth_activity(request: Request):
    user = _read_auth_user(request.cookies.get('jsw_prpo_session',''), touch_activity=True)
    if not user:
        raise HTTPException(status_code=401, detail='Session expired. Please sign in again.')
    return {'active':True}

@app.post('/api/auth/heartbeat')
def auth_heartbeat(request: Request):
    user = _read_auth_user(request.cookies.get('jsw_prpo_session',''), touch_heartbeat=True)
    if not user:
        raise HTTPException(status_code=401, detail='Session expired. Please sign in again.')
    return {'active':True, 'heartbeat_interval_seconds':SESSION_HEARTBEAT_INTERVAL_SECONDS,
            'network_timeout_seconds':SESSION_NETWORK_TIMEOUT_SECONDS,
            'idle_timeout_seconds':SESSION_IDLE_TIMEOUT_SECONDS}

@app.post('/api/auth/logout')
def auth_logout(request: Request):
    token=request.cookies.get('jsw_prpo_session','')
    digest=hashlib.sha256(token.encode('utf-8')).hexdigest() if token else ''
    if digest:
        with db() as c:
            _ensure_auth_sessions(c)
            c.execute("DELETE FROM auth_sessions WHERE token_hash=?",(digest,))
            c.commit()
    response = JSONResponse({'logged_out':True})
    response.delete_cookie('jsw_prpo_session', path='/')
    return response

@app.middleware('http')
async def enforce_demo_rbac(request: Request, call_next):
    path = request.url.path
    if path.startswith('/api/'):
        content_length = request.headers.get('content-length')
        json_body_paths = {
            '/api/auth/login', '/api/dashboard-settings',
            '/api/plant/1007/department-mapping', '/api/department-mapping',
            '/api/records/search', '/api/movement/compare', '/api/admin/users',
            '/api/admin/supply/creators',
        }
        expects_json = ('application/json' in request.headers.get('content-type', '').casefold() or
                        path in json_body_paths or
                        (path.startswith('/api/admin/supply/creators/') and path != '/api/admin/supply/creators/refresh'))
        try:
            body_length = int(content_length or 0)
        except ValueError:
            return JSONResponse({'detail': 'Invalid request length.'}, status_code=400)
        if (request.method not in ('GET', 'HEAD', 'OPTIONS') and
                expects_json and content_length is None):
            return JSONResponse({'detail': 'Content-Length is required for JSON requests.'}, status_code=411)
        max_body = 2 * 1024 * 1024
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and body_length > max_body:
            return JSONResponse({'detail': 'Request body is too large.'}, status_code=413)
        origin = request.headers.get('origin')
        referer = request.headers.get('referer')
        host = request.headers.get('host', '').casefold()
        source_host = ''
        if origin:
            from urllib.parse import urlsplit
            source_host = urlsplit(origin).netloc.casefold()
        elif referer:
            from urllib.parse import urlsplit
            source_host = urlsplit(referer).netloc.casefold()
        fetch_site = request.headers.get('sec-fetch-site', '').casefold()
        if fetch_site == 'cross-site' or (source_host and host and source_host != host):
            return JSONResponse({'detail': 'Cross-origin request rejected.'}, status_code=403)
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and (not source_host or not host):
            return JSONResponse({'detail': 'Cross-origin request rejected.'}, status_code=403)
    if not path.startswith('/api/') or path in ('/api/auth/login','/api/auth/me','/api/auth/heartbeat','/api/auth/logout','/api/build-info'):
        return await call_next(request)
    token = request.cookies.get('jsw_prpo_session','')
    user = getattr(request.state, 'authenticated_user', None)
    if not user:
        user = await run_in_threadpool(_read_auth_user, token)
    if not user:
        return JSONResponse({'detail':'Authentication required. Please sign in again.'}, status_code=401)
    # Administrative identity/configuration endpoints are private to SUPER_ADMIN,
    # including their GET/list variants. Read-only business reporting remains
    # available to ALL_DEPARTMENT and USER_DEPARTMENT.
    if user.get('role') != 'SUPER_ADMIN' and (path == '/api/admin' or path.startswith('/api/admin/')):
        return JSONResponse({'detail':'Super Admin permission required.'}, status_code=403)
    if user.get('role') == 'USER_DEPARTMENT':
        user=await run_in_threadpool(_resolve_department_scope, user)
        blocked = (
            '/api/import', '/api/scan', '/api/database',
            '/api/department-mapping', '/api/plant/1007/department-mapping', '/api/delete',
        )
        if any(path == x or path.startswith(x + '/') for x in blocked) or (request.method not in ('GET','HEAD') and path not in ('/api/records/search','/api/movement/compare')):
            return JSONResponse({'detail':'Administrator permission required.'}, status_code=403)
    elif user.get('role') == 'ALL_DEPARTMENT':
        # Viewer is read-only. POST is allowed only for read/query operations.
        read_only_posts = ('/api/records/search', '/api/movement/compare')
        if request.method not in ('GET','HEAD','OPTIONS') and path not in read_only_posts:
            return JSONResponse({'detail':'Viewer access is read-only.'}, status_code=403)
    token_ctx = _AUTH_USER.set(user)
    try:
        response = await call_next(request)
        return response
    finally:
        _AUTH_USER.reset(token_ctx)


@app.middleware('http')
async def prevent_stale_dashboard_cache(request: Request, call_next):
    response=await call_next(request)
    if request.url.path == '/' or request.url.path.startswith('/static/'):
        response.headers['Cache-Control']='no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma']='no-cache'
        response.headers['Expires']='0'
    return response


app.mount('/static',StaticFiles(directory=BASE/'app'/'static'),name='static')

SUPPLY_DEFAULTS = {
    "vertical": "supply",
    "business": ["JSW Steel Ltd.", "JSW Green Steel Ltd."],
    "locations": ["Dolvi", "Salav", "Anjar Gujrat"],
    "plants": ["1007", "1020", "1021", "9041", "9042", "1029", "1811"],
    "plant_groups": {
        "Dolvi": ["1007", "1020", "1021", "9041", "9042"],
        "Anjar Gujrat": ["1029"],
        "Salav": ["1811"]
    },
    "plant_defaults_configured": True,
    "missing_creator_policy": "preserve_dash_and_classify_by_current_workflow_task",
    "creators": [
        "Gourav Kulaste", "Gunasree Addanki", "Hiranmayi Toutam",
        "Kunwar Adhiraj Singh", "Mahesh V Todkar", "Priyanka K Yengandalwar",
        "Roydane Viegas", "Sayali Temkar", "Tejas Narsale",
        "Vandhana Karri", "Yuti Rajurkar", "Vivek Sawant", "Pooja Patil",
        "Sagar Gupta"
    ]
}

def ensure_settings(c):
    if not _SCHEMA_READY:
        c.execute("CREATE TABLE IF NOT EXISTS dashboard_config (config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL)")
    row=c.execute("SELECT config_value FROM dashboard_config WHERE config_key='supply_defaults'").fetchone()
    if not row:
        c.execute("INSERT INTO dashboard_config(config_key,config_value) VALUES('supply_defaults',?)",(json.dumps(SUPPLY_DEFAULTS),))
        c.commit()
        return dict(SUPPLY_DEFAULTS)
    try:
        cfg=json.loads(row[0])
        changed=False
        # One-time migration: older installs had an empty plant list meaning 'all'.
        # Seed the user's originally specified seven Supply defaults once, then preserve later edits.
        if 'plant_defaults_configured' not in cfg:
            if not cfg.get('plants'):
                cfg['plants']=list(SUPPLY_DEFAULTS['plants'])
            cfg['plant_defaults_configured']=True; changed=True
        for k,v in SUPPLY_DEFAULTS.items():
            if k not in cfg:
                cfg[k]=v; changed=True
        # Confirmed plant grouping from the user's 11-Dec-2026 plant-code review.
        # Preserve any administrator-edited mapping after initial seeding.
        if not cfg.get('plant_groups_confirmed_seeded'):
            cfg['plant_groups']=dict(SUPPLY_DEFAULTS['plant_groups'])
            cfg['plant_groups_confirmed_seeded']=True
            changed=True
        # One-time location migration: make Salav and its known plant code
        # part of saved Supply defaults without overwriting user customizations.
        if not cfg.get('salav_default_migrated'):
            locations=list(cfg.get('locations') or [])
            if not any(str(x).strip().casefold()=='salav' for x in locations):
                locations.append('Salav')
            plants=list(cfg.get('plants') or [])
            if '1020' not in [str(x).strip() for x in plants]:
                plants.append('1020')
            cfg['locations']=locations
            cfg['plants']=plants
            cfg['salav_default_migrated']=True
            changed=True
        # One-time Salav Green Steel migration, based on the confirmed Ariba rows:
        # Location=Salav, Business=JSW Green Steel Ltd., Plant=1811, PR prefix=084.
        if not cfg.get('salav_green_steel_1811_migrated'):
            businesses=list(cfg.get('business') or [])
            if not any(str(x).strip().casefold()=='jsw green steel ltd.' for x in businesses):
                businesses.append('JSW Green Steel Ltd.')
            plants=list(cfg.get('plants') or [])
            if '1811' not in [str(x).strip() for x in plants]:
                plants.append('1811')
            locations=list(cfg.get('locations') or [])
            if not any(str(x).strip().casefold()=='salav' for x in locations):
                locations.append('Salav')
            cfg['business']=businesses
            cfg['plants']=plants
            cfg['locations']=locations
            cfg['salav_green_steel_1811_migrated']=True
            changed=True
        # 10 Dec 2026 user correction: Plant 1810 must not be selected by
        # default. Remove only this code from saved defaults, preserving all
        # other plant selections and custom settings.
        if not cfg.get('salav_plant_1810_removed'):
            plants=list(cfg.get('plants') or [])
            filtered=[str(x).strip() for x in plants if str(x).strip() != '1810']
            if filtered != [str(x).strip() for x in plants]:
                cfg['plants']=filtered
                changed=True
            cfg['salav_plant_1810_removed']=True
            changed=True
        # One-time creator-alias migration: Sagar Gupta was missing from the
        # saved defaults although his source PR Creator ID is present in reports.
        if not cfg.get('creator_alias_sagar_migrated'):
            creators=list(cfg.get('creators') or [])
            if not any(str(x).strip().casefold()=='sagar gupta' for x in creators):
                creators.append('Sagar Gupta')
            cfg['creators']=creators
            cfg['creator_alias_sagar_migrated']=True
            changed=True
        if changed:
            c.execute("UPDATE dashboard_config SET config_value=? WHERE config_key='supply_defaults'",(json.dumps(cfg),)); c.commit()
        return cfg
    except Exception: return dict(SUPPLY_DEFAULTS)


# Apply Dashboard Settings as a hard data boundary to every dashboard view,
# while deliberately leaving PR Search and its exports unrestricted.
from urllib.parse import parse_qsl, urlencode

_DEFAULT_SCOPE_EXEMPT = (
    '/api/records', '/api/records/search', '/api/export.xlsx', '/api/export.csv',
    '/api/pr/', '/api/dashboard-settings', '/api/meta', '/api/dates',
    '/api/snapshot-status', '/api/config-status', '/api/config-audit',
    '/api/auth', '/api/build-info', '/api/system'
)

def _dashboard_settings_for_middleware():
    with db() as c:
        return ensure_settings(c)

def _dashboard_cache_revisions():
    with db() as c:
        ensure_app_meta(c)
        cr=c.execute("SELECT meta_value FROM app_meta WHERE meta_key='config_revision'").fetchone()
        dr=c.execute("SELECT meta_value FROM app_meta WHERE meta_key='data_revision'").fetchone()
        snaprow=c.execute("SELECT id FROM snapshot_runs ORDER BY report_date DESC,id DESC LIMIT 1").fetchone()
        return (cr[0] if cr else '1', dr[0] if dr else '0', snaprow[0] if snaprow else 'none')

def _scope_values(current, allowed):
    allowed=[str(x).strip() for x in (allowed or []) if str(x).strip()]
    if not allowed: return '__NO_MATCH__'
    current=[x.strip() for x in str(current or '').split('|') if x.strip()]
    if not current: return '|'.join(allowed)
    allowed_l={x.casefold():x for x in allowed}
    matched=[allowed_l[x.casefold()] for x in current if x.casefold() in allowed_l]
    return '|'.join(dict.fromkeys(matched)) if matched else '__NO_MATCH__'

@app.middleware("http")
async def enforce_dashboard_setting_defaults(request: Request, call_next):
    path=request.url.path
    if path.startswith('/api/') and not any(path == x or path.startswith(x.rstrip('/') + '/') for x in ('/api/auth','/api/build-info','/api/system')):
        user = getattr(request.state, 'authenticated_user', None)
        if not user:
            user = await run_in_threadpool(_read_auth_user, request.cookies.get('jsw_prpo_session',''))
        if not user:
            return JSONResponse({'detail':'Authentication required. Please sign in again.'}, status_code=401)
        request.state.authenticated_user=user
    if path.startswith('/api/') and not any(path == x or path.startswith(x.rstrip('/') + '/') for x in _DEFAULT_SCOPE_EXEMPT):
        try:
            cfg=await run_in_threadpool(_dashboard_settings_for_middleware)
            pairs=parse_qsl(request.scope.get('query_string',b'').decode('latin1'),keep_blank_values=True)
            query={}
            for k,v in pairs: query.setdefault(k,[]).append(v)
            defaults={'business':cfg.get('business') or [],'location':cfg.get('locations') or [],
                      'plant':cfg.get('plants') or [],'pr_creator':cfg.get('creators') or [],
                      'pr_prefix':[cfg.get('vertical') or 'supply']}
            for key,allowed in defaults.items():
                merged=_scope_values('|'.join(query.get(key,[])),allowed)
                if merged: query[key]=[merged]
                else: query.pop(key,None)
            request.scope['query_string']=urlencode([(k,v) for k,vs in query.items() for v in vs],doseq=True).encode('latin1')
        except Exception:
            # This middleware applies configured cohort defaults to dashboard
            # reads. Continue only when those settings were read successfully.
            return JSONResponse({'detail':'Dashboard settings are temporarily unavailable.'}, status_code=503)
    return await call_next(request)

_DASHBOARD_API_CACHE={}
_DASHBOARD_API_CACHE_LOCK=threading.RLock()
_DASHBOARD_CACHE_TTL_SECONDS=30
_DASHBOARD_CACHE_PATHS={
    '/api/summary','/api/vertical-owners','/api/filters',
    '/api/department-options','/api/action-center','/api/data-quality'
}

@app.middleware("http")
async def cache_readonly_dashboard_responses(request: Request, call_next):
    if request.method!='GET' or request.url.path not in _DASHBOARD_CACHE_PATHS:
        return await call_next(request)
    token=request.cookies.get('jsw_prpo_session','')
    user=await run_in_threadpool(_read_auth_user, token) or {}
    if user:
        request.state.authenticated_user=user
    try:
        config_rev,data_rev,snapshot_id=await run_in_threadpool(_dashboard_cache_revisions)
    except Exception:
        return await call_next(request)
    identity=(user.get('employeeId'),user.get('role'),user.get('department'),tuple(user.get('storage_locations') or []))
    key=(request.url.path,request.scope.get('query_string',b'').decode('latin1'),identity,str(config_rev),str(data_rev),str(snapshot_id))
    now=time.monotonic()
    with _DASHBOARD_API_CACHE_LOCK:
        cached=_DASHBOARD_API_CACHE.get(key)
        if cached and now-cached[0]<_DASHBOARD_CACHE_TTL_SECONDS:
            body,status,headers,media_type=cached[1:]
            out=Response(content=body,status_code=status,headers=headers,media_type=media_type)
            out.headers['X-Dashboard-Cache']='HIT'
            return out
        # Drop expired entries and bound memory.
        for oldkey,value in list(_DASHBOARD_API_CACHE.items()):
            if now-value[0]>_DASHBOARD_CACHE_TTL_SECONDS*3:
                _DASHBOARD_API_CACHE.pop(oldkey,None)
        if len(_DASHBOARD_API_CACHE)>1500:
            _DASHBOARD_API_CACHE.clear()
    response=await call_next(request)
    if response.status_code==200 and 'application/json' in response.headers.get('content-type',''):
        body=b''.join([chunk async for chunk in response.body_iterator])
        headers={k:v for k,v in response.headers.items() if k.lower() not in ('content-length','content-encoding','transfer-encoding','set-cookie')}
        with _DASHBOARD_API_CACHE_LOCK:
            _DASHBOARD_API_CACHE[key]=(now,body,response.status_code,headers,'application/json')
        out=Response(content=body,status_code=response.status_code,headers=headers,media_type='application/json')
        out.headers['X-Dashboard-Cache']='MISS'
        return out
    return response

VERTICAL_MAP = {
    '1a. verify pr details':'GBS',
    'a. seek clarification from buyer to publish rfp':'LB',
    'b. seek clarification from user to publish rfp':'CPT',
    'c. define,create and publish rfp':'GBS',
    'd. monitor rfp event':'GBS',
    'e. respond to supplier queries':'CPT',
    'g. provide technical rating':'CPT',
    'h. prepare final consolidated technical rating':'GBS',
    'i. tr approval':'CPT',
    'k. check initial cs and assign buyer':'LB',
    'k1. budget approval/clarification from user':'CPT',
    'l. conduct negotiation with suppliers':'LB',
    'm. update nfa section and proposal value':'LB',
    'n. nfa approval':'LB',
    'o. seek buyer clarification for po creation':'GBS',
    'p. seek user clarification for po creation':'CPT',
    'q.trigger po creation':'GBS',
    's. create and review auction':'LB',
    't. monitor auction':'LB',
    'x. trigger po creation':'GBS',
    'y. sourcing project closure':'GBS',
}
# Department grouping based on the user's supplied Storage Location List.xlsx.
# Unmapped labels remain visible as individual locations under "Unmapped / Other".
DEPARTMENT_MAP = {'CSSMS2MECH': 'SMS 2', 'CSBFMECH': 'BF 1', 'CSSMS2EA': 'SMS 2', 'CSPELLET2EA': 'Pellet Plant 2', 'CSGSHRD': 'HR', 'CSHSM2MECH': 'HSM 2', 'CSBF2ELECTRICL': 'BF 2', 'CSOXEA': 'Oxygen', 'CSCOKE2ELECT': 'Coke Oven 2', 'CSBF2MECHANICL': 'BF  2', 'CENTRALIZEDEA': 'CEMD', 'CSHSM2ELEC': 'HSM 2', 'CSMRSS': 'MRSS', 'CSHSMINST': 'CSP Mill', 'PELLETELECTRICL': 'Pellet Plant 1', 'REFSTOREBAY1': 'Store', 'CSCOKE2MECH': 'Coke Oven 2', 'COKEMECHANICAL': 'Coke Oven 1', 'CSRMHSEA': 'RMHS', 'RHMSELECTRICAL': 'RMHS', 'RMHSELECTRICAL': 'RMHS', 'RMHSMECHANICAL': 'RMHS', 'CSMILMECH': 'CSP Mill', 'PELLETMECHNICAL': 'Pellet Plant 1', 'CSMILEA': 'CSP Mill', 'CSSMSMECH': 'SMS 1', 'CSCEMD': 'CEMD', 'CSPELLET2MECH': 'Pellet Plant 2', 'CSLCP567EA': 'LCP 567', 'CSSP2ELECAUTM': 'Sinter Plant 2', 'CSMILLLAB': 'CSP Mill', 'CSBRMMECHMAINT': 'Bar Mill', 'CSSINTEA': 'Sinter Plant 1', 'CSUTILITY': 'Utility', 'CSBRMELECINST': 'Bar Mill', 'CSRMHSMECH': 'RMHS', 'CSBFINST': 'BF 1', 'CSENERGYMGMNT': 'EMD', 'CSCASTMECH': 'CSP Caster', 'CSLCPEA': 'LCP 1-4', 'CSSMS2CASTMSS': 'SMS 2', 'CSPPEA': 'Pellet Plant 1', 'CSBFELT': 'BF 1', 'CSSIPMECH': 'SIP', 'CSCRANEELECP2': 'Crane Maintenance', 'CSPPMECH': 'PP 1', 'CSSIPINST': 'SIP', 'CSCASTEA': 'CSP Caster', 'CSCRS': 'CRS', 'CSSTORESDEPT': 'Store', 'CSHSM2OPER': 'HSM 2', 'CSSIPEA': 'SIP', 'CSARS': 'ARS', 'COKECK1MECHANI': 'Coke Oven 1', 'CSSINTMECH': 'Sinter Plant 1', 'CSBCMECHMAINT': 'Billet Caster', 'CSBFLAB': 'LAB', 'CSCRANMECH': 'Crane Maintenance', 'CSSP2MECHMAINT': 'Sinter Plant 2', 'CSBRMOPERATION': 'Bar Mill', 'CSCOKE2LAB': 'Coke Oven 2', 'CSCRANEMECHP2': 'Crane Maintenance', 'CSTLRS': 'Loco Track', 'CSLCP567MECH': 'LCP 567', 'CSROLLSHOP': 'SMS 1', 'CSBCELECINST': 'Billet Caster', 'CSLCPMECH': 'LCP 1-4', 'CSSMS2OPR': 'SMS 2', 'CSUTILITYPH2': 'Utility Oven 2', 'CSCMEA': 'Utility', 'CSMSEG': 'CSP Mill', 'CSBF2OPERATION': 'BF 2', 'CSCMD': 'CMMD', 'COKEELECTIRCAL': 'Coke Oven 1', 'CSCMMD': 'CMMD', 'CSRAILYARD': 'Loco Track', 'CSSMSOPR': 'SMS 1', 'CSBFOPR': 'BF 1', 'CSBRMROLLSHOP': 'Bar Mill', 'LAB': 'LAB', 'CSFIRESAFETY': 'Safety', 'CSCDQ1ELECT': 'Coke Oven 1', 'CSMILOPR': 'CSP Mill', 'CSCASTOPR': 'CSP Caster', 'ENVRNMENTLAB': 'LAB', 'CSCOKE2OPRN': 'Coke Oven 2', 'CSTUNNELFURN': 'CSM Mill', 'PELLETP1MECHN': 'Pellet Plant 1', 'CSIT': 'IT', 'PELLETOPERATION': 'Pellet Plant 1', 'COKEOPERATION': 'Coke Oven 1', 'CSSIPOPR': 'SIP', 'SUBPELLET2OPRN': 'Pellet Plant 2', 'CSLCP567OPRN': 'LCP 567', 'CSPELLET2OPRN': 'Pellet Plant 2', 'SUBHORTI': 'Horticulture', 'CSUTILTYELEP2': 'Utility', 'CSBCOPERATION': 'Billet Caster', 'CSSP2OPERATION': 'Sinter Plant 2', 'CSSECURITY': 'Security', 'CSLCPOPR': 'LCP 1-4', 'CSSINTOPR': 'Sinter Plant 1', 'CSHORTICULTURE': 'Horticulture', 'CSLFMECH': 'SMS 1', 'CSSMSEA': 'SMS 1', 'CSRMHSOPR': 'RMHS', 'OXYGENLIQGAS': 'Oxygen', 'SUBBFELTINST': 'BF 1', 'SUBBOF3ELEC': 'BOF 3', 'SUBSMSEA': 'SMS 1', 'SUBSTRHSM2ELEC': 'HSM 2'}
PLANT1007_REGISTER = {'CS-ARS': {'plant': '1007', 'department': 'ARS', 'distinct_prs': 42, 'task_rows': 76}, 'CS-BRM-ELEC&INST': {'plant': '1007', 'department': 'Bar Mill', 'distinct_prs': 82, 'task_rows': 127}, 'CS-BRM-MECHMAINT': {'plant': '1007', 'department': 'Bar Mill', 'distinct_prs': 94, 'task_rows': 152}, 'CS-BRM-OPERATION': {'plant': '1007', 'department': 'Bar Mill', 'distinct_prs': 36, 'task_rows': 58}, 'CS-BRM-ROLL SHOP': {'plant': '1007', 'department': 'Bar Mill', 'distinct_prs': 25, 'task_rows': 44}, 'CS-BF2-MECHANICL': {'plant': '1007', 'department': 'BF  2', 'distinct_prs': 201, 'task_rows': 393}, 'CS-BF ELT': {'plant': '1007', 'department': 'BF 1', 'distinct_prs': 62, 'task_rows': 117}, 'CS-BF INST': {'plant': '1007', 'department': 'BF 1', 'distinct_prs': 77, 'task_rows': 148}, 'CS-BF MECH': {'plant': '1007', 'department': 'BF 1', 'distinct_prs': 259, 'task_rows': 473}, 'CS-BF-OPR': {'plant': '1007', 'department': 'BF 1', 'distinct_prs': 25, 'task_rows': 43}, 'SUB-BF ELT &INST': {'plant': '1007', 'department': 'BF 1', 'distinct_prs': 1, 'task_rows': 1}, 'CS-BF2-ELECTRICL': {'plant': '1007', 'department': 'BF 2', 'distinct_prs': 219, 'task_rows': 376}, 'CS-BF2-OPERATION': {'plant': '1007', 'department': 'BF 2', 'distinct_prs': 31, 'task_rows': 49}, 'CS-BC-ELEC&INST': {'plant': '1007', 'department': 'Billet Caster', 'distinct_prs': 33, 'task_rows': 43}, 'CS-BC-MECHMAINT': {'plant': '1007', 'department': 'Billet Caster', 'distinct_prs': 40, 'task_rows': 56}, 'CS-BC-OPERATION': {'plant': '1007', 'department': 'Billet Caster', 'distinct_prs': 9, 'task_rows': 16}, 'SUB-BOF3-ELEC': {'plant': '1007', 'department': 'BOF 3', 'distinct_prs': 1, 'task_rows': 1}, 'CENTRALIZED E&A': {'plant': '1007', 'department': 'CEMD', 'distinct_prs': 166, 'task_rows': 234}, 'CS-CEMD': {'plant': '1007', 'department': 'CEMD', 'distinct_prs': 109, 'task_rows': 179}, 'CS-CMD': {'plant': '1007', 'department': 'CMMD', 'distinct_prs': 31, 'task_rows': 74}, 'CS-CMMD': {'plant': '1007', 'department': 'CMMD', 'distinct_prs': 29, 'task_rows': 74}, 'COKE ELECTIRCAL-': {'plant': '1007', 'department': 'Coke Oven 1', 'distinct_prs': 29, 'task_rows': 54}, 'COKE OPERATION': {'plant': '1007', 'department': 'Coke Oven 1', 'distinct_prs': 16, 'task_rows': 25}, 'COKE-CK1 MECHANI': {'plant': '1007', 'department': 'Coke Oven 1', 'distinct_prs': 41, 'task_rows': 74}, 'CS-CDQ-1 Elect': {'plant': '1007', 'department': 'Coke Oven 1', 'distinct_prs': 21, 'task_rows': 41}, 'CS-COKE2_ELECT': {'plant': '1007', 'department': 'Coke Oven 2', 'distinct_prs': 206, 'task_rows': 392}, 'CS-COKE2_LAB': {'plant': '1007', 'department': 'Coke Oven 2', 'distinct_prs': 36, 'task_rows': 78}, 'CS-COKE2_MECH': {'plant': '1007', 'department': 'Coke Oven 2', 'distinct_prs': 115, 'task_rows': 245}, 'CS-COKE2_OPRN': {'plant': '1007', 'department': 'Coke Oven 2', 'distinct_prs': 18, 'task_rows': 24}, 'CS-CRAN MECH': {'plant': '1007', 'department': 'Crane Maintenance', 'distinct_prs': 39, 'task_rows': 60}, 'CS-CRANE ELEC-P2': {'plant': '1007', 'department': 'Crane Maintenance', 'distinct_prs': 60, 'task_rows': 136}, 'CS-CRANE MECH-P2': {'plant': '1007', 'department': 'Crane Maintenance', 'distinct_prs': 36, 'task_rows': 76}, 'CS-CRS': {'plant': '1007', 'department': 'CRS', 'distinct_prs': 51, 'task_rows': 106}, 'CS_TUNNEL FURN': {'plant': '1007', 'department': 'CSM Mill', 'distinct_prs': 18, 'task_rows': 32}, 'CS-CAST-E&A': {'plant': '1007', 'department': 'CSP Caster', 'distinct_prs': 52, 'task_rows': 76}, 'CS-CAST-MECH': {'plant': '1007', 'department': 'CSP Caster', 'distinct_prs': 73, 'task_rows': 154}, 'CS-CAST-OPR': {'plant': '1007', 'department': 'CSP Caster', 'distinct_prs': 19, 'task_rows': 24}, 'CS-HSM-INST': {'plant': '1007', 'department': 'CSP Mill', 'distinct_prs': 126, 'task_rows': 237}, 'CS-MILE&A': {'plant': '1007', 'department': 'CSP Mill', 'distinct_prs': 110, 'task_rows': 192}, 'CS-MILL LAB': {'plant': '1007', 'department': 'CSP Mill', 'distinct_prs': 100, 'task_rows': 162}, 'CS-MILMECH': {'plant': '1007', 'department': 'CSP Mill', 'distinct_prs': 113, 'task_rows': 223}, 'CS-MILOPR': {'plant': '1007', 'department': 'CSP Mill', 'distinct_prs': 20, 'task_rows': 26}, 'CS-MSEG': {'plant': '1007', 'department': 'CSP Mill', 'distinct_prs': 32, 'task_rows': 74}, 'CS-Energy Mgmnt': {'plant': '1007', 'department': 'EMD', 'distinct_prs': 76, 'task_rows': 139}, 'CS-HORTICULTURE': {'plant': '1007', 'department': 'Horticulture', 'distinct_prs': 2, 'task_rows': 2}, 'SUB-HORTI': {'plant': '1007', 'department': 'Horticulture', 'distinct_prs': 11, 'task_rows': 28}, 'CS_GS&HRD': {'plant': '1007', 'department': 'HR', 'distinct_prs': 229, 'task_rows': 260}, 'CS-HSM2_ELEC': {'plant': '1007', 'department': 'HSM 2', 'distinct_prs': 132, 'task_rows': 237}, 'CS-HSM2_MECH': {'plant': '1007', 'department': 'HSM 2', 'distinct_prs': 220, 'task_rows': 362}, 'CS-HSM2_OPER': {'plant': '1007', 'department': 'HSM 2', 'distinct_prs': 49, 'task_rows': 99}, 'SUBSTR-HSM2-ELEC': {'plant': '1007', 'department': 'HSM 2', 'distinct_prs': 1, 'task_rows': 1}, 'CS-IT': {'plant': '1007', 'department': 'IT', 'distinct_prs': 17, 'task_rows': 24}, 'CS-BF LAB': {'plant': '1007', 'department': 'LAB', 'distinct_prs': 39, 'task_rows': 85}, 'ENVRNMENT LAB': {'plant': '1007', 'department': 'LAB', 'distinct_prs': 19, 'task_rows': 36}, 'LAB': {'plant': '1007', 'department': 'LAB', 'distinct_prs': 23, 'task_rows': 29}, 'CS-LCP OPR': {'plant': '1007', 'department': 'LCP 1-4', 'distinct_prs': 3, 'task_rows': 7}, 'CS-LCP-E&A': {'plant': '1007', 'department': 'LCP 1-4', 'distinct_prs': 67, 'task_rows': 121}, 'CS-LCP-MECH': {'plant': '1007', 'department': 'LCP 1-4', 'distinct_prs': 33, 'task_rows': 139}, 'CS-LCP567_E&A': {'plant': '1007', 'department': 'LCP 567', 'distinct_prs': 108, 'task_rows': 155}, 'CS-LCP567_MECH': {'plant': '1007', 'department': 'LCP 567', 'distinct_prs': 34, 'task_rows': 92}, 'CS-LCP567_OPRN': {'plant': '1007', 'department': 'LCP 567', 'distinct_prs': 12, 'task_rows': 17}, 'CS-RAILYARD': {'plant': '1007', 'department': 'Loco Track', 'distinct_prs': 29, 'task_rows': 54}, 'CS_TLRS': {'plant': '1007', 'department': 'Loco Track', 'distinct_prs': 35, 'task_rows': 58}, 'CS-MRSS': {'plant': '1007', 'department': 'MRSS', 'distinct_prs': 127, 'task_rows': 206}, 'CS-OXE&A': {'plant': '1007', 'department': 'Oxygen', 'distinct_prs': 216, 'task_rows': 360}, 'Oxygen Liq Gas': {'plant': '1007', 'department': 'Oxygen', 'distinct_prs': 1, 'task_rows': 1}, 'CS-PP E&A': {'plant': '1007', 'department': 'Pellet Plant 1', 'distinct_prs': 63, 'task_rows': 119}, 'PELLET ELECTRICL': {'plant': '1007', 'department': 'Pellet Plant 1', 'distinct_prs': 126, 'task_rows': 195}, 'PELLET MECHNICAL': {'plant': '1007', 'department': 'Pellet Plant 1', 'distinct_prs': 111, 'task_rows': 150}, 'PELLET OPERATION': {'plant': '1007', 'department': 'Pellet Plant 1', 'distinct_prs': 17, 'task_rows': 24}, 'PELLET-P1\xa0 MECHN': {'plant': '1007', 'department': 'Pellet Plant 1', 'distinct_prs': 18, 'task_rows': 25}, 'CS-PELLET2_E&A': {'plant': '1007', 'department': 'Pellet Plant 2', 'distinct_prs': 234, 'task_rows': 366}, 'CS-PELLET2_MECH': {'plant': '1007', 'department': 'Pellet Plant 2', 'distinct_prs': 109, 'task_rows': 214}, 'CS-PELLET2_OPRN': {'plant': '1007', 'department': 'Pellet Plant 2', 'distinct_prs': 11, 'task_rows': 24}, 'SUB_PELLET2_OPRN': {'plant': '1007', 'department': 'Pellet Plant 2', 'distinct_prs': 15, 'task_rows': 38}, 'BF 3 PROJECT': {'plant': '1007', 'department': '', 'distinct_prs': 277, 'task_rows': 308}, 'Conveyor Maint': {'plant': '1007', 'department': '', 'distinct_prs': 5, 'task_rows': 5}, 'CS-CBP_OPRATION': {'plant': '1007', 'department': '', 'distinct_prs': 1, 'task_rows': 4}, 'CS-CTL': {'plant': '1007', 'department': '', 'distinct_prs': 10, 'task_rows': 25}, 'CS-MPPG-CIC-JSW': {'plant': '1007', 'department': '', 'distinct_prs': 15, 'task_rows': 15}, 'CS_DRAWING': {'plant': '1007', 'department': '', 'distinct_prs': 5, 'task_rows': 16}, 'DO NOT USE': {'plant': '1007', 'department': '', 'distinct_prs': 2, 'task_rows': 2}, 'Hose Bank': {'plant': '1007', 'department': '', 'distinct_prs': 2, 'task_rows': 2}, 'JSW PROJECT STR': {'plant': '1007', 'department': '', 'distinct_prs': 9, 'task_rows': 13}, 'NA': {'plant': '1007', 'department': '', 'distinct_prs': 23106, 'task_rows': 27558}, 'SCRAP YARD-GEN': {'plant': '1007', 'department': '', 'distinct_prs': 1, 'task_rows': 2}, 'SITE UNLOAD MATL': {'plant': '1007', 'department': '', 'distinct_prs': 2190, 'task_rows': 2507}, 'SUB-AGGLO-CAPEX': {'plant': '1007', 'department': '', 'distinct_prs': 3, 'task_rows': 3}, 'SUBSTR-ELEC-CPP4': {'plant': '1007', 'department': '', 'distinct_prs': 5, 'task_rows': 10}, 'SUBSTR-MECH-CPP4': {'plant': '1007', 'department': '', 'distinct_prs': 11, 'task_rows': 12}, 'CS-PP MECH': {'plant': '1007', 'department': 'PP 1', 'distinct_prs': 54, 'task_rows': 125}, 'CS-RMHS-E&A': {'plant': '1007', 'department': 'RHMS', 'distinct_prs': 114, 'task_rows': 210}, 'CS-RMHS-MECH': {'plant': '1007', 'department': 'RMHS', 'distinct_prs': 78, 'task_rows': 153}, 'CS-RMHS-OPR': {'plant': '1007', 'department': 'RMHS', 'distinct_prs': 1, 'task_rows': 1}, 'CS-FIRE SAFETY': {'plant': '1007', 'department': 'Safety', 'distinct_prs': 22, 'task_rows': 46}, 'CS-SECURITY': {'plant': '1007', 'department': 'Security', 'distinct_prs': 7, 'task_rows': 9}, 'CS-SINT-E&A': {'plant': '1007', 'department': 'Sinter Plant 1', 'distinct_prs': 86, 'task_rows': 110}, 'CS-SINT-MECH': {'plant': '1007', 'department': 'Sinter Plant 1', 'distinct_prs': 41, 'task_rows': 71}, 'CS-SINT-OPR': {'plant': '1007', 'department': 'Sinter Plant 1', 'distinct_prs': 3, 'task_rows': 3}, 'CS-SP2-ELEC&AUTM': {'plant': '1007', 'department': 'Sinter Plant 2', 'distinct_prs': 108, 'task_rows': 153}, 'CS-SP2-MECHMAINT': {'plant': '1007', 'department': 'Sinter Plant 2', 'distinct_prs': 38, 'task_rows': 61}, 'CS-SP2-OPERATION': {'plant': '1007', 'department': 'Sinter Plant 2', 'distinct_prs': 8, 'task_rows': 16}, 'CS-SIP-E&A': {'plant': '1007', 'department': 'SIP', 'distinct_prs': 49, 'task_rows': 68}, 'CS-SIP-INST': {'plant': '1007', 'department': 'SIP', 'distinct_prs': 54, 'task_rows': 102}, 'CS-SIP-MECH': {'plant': '1007', 'department': 'SIP', 'distinct_prs': 61, 'task_rows': 84}, 'CS-SIP-OPR': {'plant': '1007', 'department': 'SIP', 'distinct_prs': 16, 'task_rows': 28}, 'CS-LF-MECH': {'plant': '1007', 'department': 'SMS 1', 'distinct_prs': 2, 'task_rows': 2}, 'CS-ROLL-SHOP': {'plant': '1007', 'department': 'SMS 1', 'distinct_prs': 34, 'task_rows': 59}, 'CS-SMS-E&A': {'plant': '1007', 'department': 'SMS 1', 'distinct_prs': 2, 'task_rows': 2}, 'CS-SMS-MECH': {'plant': '1007', 'department': 'SMS 1', 'distinct_prs': 110, 'task_rows': 217}, 'CS-SMS-OPR': {'plant': '1007', 'department': 'SMS 1', 'distinct_prs': 27, 'task_rows': 43}, 'SUB-SMS-E&A': {'plant': '1007', 'department': 'SMS 1', 'distinct_prs': 1, 'task_rows': 1}, 'CS-SMS2-CAST-MSS': {'plant': '1007', 'department': 'SMS 2', 'distinct_prs': 66, 'task_rows': 137}, 'CS-SMS2-E&A': {'plant': '1007', 'department': 'SMS 2', 'distinct_prs': 255, 'task_rows': 381}, 'CS-SMS2-MECH': {'plant': '1007', 'department': 'SMS 2', 'distinct_prs': 293, 'task_rows': 450}, 'CS-SMS2-OPR': {'plant': '1007', 'department': 'SMS 2', 'distinct_prs': 33, 'task_rows': 54}, 'CS-STORES DEPT': {'plant': '1007', 'department': 'Store', 'distinct_prs': 51, 'task_rows': 66}, 'REF STORE  BAY-1': {'plant': '1007', 'department': 'Store', 'distinct_prs': 118, 'task_rows': 167}, 'CS-UTILITY': {'plant': '1007', 'department': 'Utility', 'distinct_prs': 86, 'task_rows': 140}, 'CS-UTILTY ELE-P2': {'plant': '1007', 'department': 'Utility', 'distinct_prs': 10, 'task_rows': 18}, 'CS_CMEA': {'plant': '1007', 'department': 'Utility', 'distinct_prs': 33, 'task_rows': 37}, 'CS-UTILITY PH2': {'plant': '1007', 'department': 'Utility Oven 2', 'distinct_prs': 33, 'task_rows': 87}}
PLANT1007_INITIAL_ASSIGNMENTS = {'CS-ARS': 'ARS', 'CS-BRM-ELEC&INST': 'Bar Mill', 'CS-BRM-MECHMAINT': 'Bar Mill', 'CS-BRM-OPERATION': 'Bar Mill', 'CS-BRM-ROLL SHOP': 'Bar Mill', 'CS-BF2-MECHANICL': 'BF  2', 'CS-BF ELT': 'BF 1', 'CS-BF INST': 'BF 1', 'CS-BF MECH': 'BF 1', 'CS-BF-OPR': 'BF 1', 'SUB-BF ELT &INST': 'BF 1', 'CS-BF2-ELECTRICL': 'BF 2', 'CS-BF2-OPERATION': 'BF 2', 'CS-BC-ELEC&INST': 'Billet Caster', 'CS-BC-MECHMAINT': 'Billet Caster', 'CS-BC-OPERATION': 'Billet Caster', 'SUB-BOF3-ELEC': 'BOF 3', 'CENTRALIZED E&A': 'CEMD', 'CS-CEMD': 'CEMD', 'CS-CMD': 'CMMD', 'CS-CMMD': 'CMMD', 'COKE ELECTIRCAL-': 'Coke Oven 1', 'COKE OPERATION': 'Coke Oven 1', 'COKE-CK1 MECHANI': 'Coke Oven 1', 'CS-CDQ-1 Elect': 'Coke Oven 1', 'CS-COKE2_ELECT': 'Coke Oven 2', 'CS-COKE2_LAB': 'Coke Oven 2', 'CS-COKE2_MECH': 'Coke Oven 2', 'CS-COKE2_OPRN': 'Coke Oven 2', 'CS-CRAN MECH': 'Crane Maintenance', 'CS-CRANE ELEC-P2': 'Crane Maintenance', 'CS-CRANE MECH-P2': 'Crane Maintenance', 'CS-CRS': 'CRS', 'CS_TUNNEL FURN': 'CSM Mill', 'CS-CAST-E&A': 'CSP Caster', 'CS-CAST-MECH': 'CSP Caster', 'CS-CAST-OPR': 'CSP Caster', 'CS-HSM-INST': 'CSP Mill', 'CS-MILE&A': 'CSP Mill', 'CS-MILL LAB': 'CSP Mill', 'CS-MILMECH': 'CSP Mill', 'CS-MILOPR': 'CSP Mill', 'CS-MSEG': 'CSP Mill', 'CS-Energy Mgmnt': 'EMD', 'CS-HORTICULTURE': 'Horticulture', 'SUB-HORTI': 'Horticulture', 'CS_GS&HRD': 'HR', 'CS-HSM2_ELEC': 'HSM 2', 'CS-HSM2_MECH': 'HSM 2', 'CS-HSM2_OPER': 'HSM 2', 'SUBSTR-HSM2-ELEC': 'HSM 2', 'CS-IT': 'IT', 'CS-BF LAB': 'LAB', 'ENVRNMENT LAB': 'LAB', 'LAB': 'LAB', 'CS-LCP OPR': 'LCP 1-4', 'CS-LCP-E&A': 'LCP 1-4', 'CS-LCP-MECH': 'LCP 1-4', 'CS-LCP567_E&A': 'LCP 567', 'CS-LCP567_MECH': 'LCP 567', 'CS-LCP567_OPRN': 'LCP 567', 'CS-RAILYARD': 'Loco Track', 'CS_TLRS': 'Loco Track', 'CS-MRSS': 'MRSS', 'CS-OXE&A': 'Oxygen', 'Oxygen Liq Gas': 'Oxygen', 'CS-PP E&A': 'Pellet Plant 1', 'PELLET ELECTRICL': 'Pellet Plant 1', 'PELLET MECHNICAL': 'Pellet Plant 1', 'PELLET OPERATION': 'Pellet Plant 1', 'PELLET-P1\xa0 MECHN': 'Pellet Plant 1', 'CS-PELLET2_E&A': 'Pellet Plant 2', 'CS-PELLET2_MECH': 'Pellet Plant 2', 'CS-PELLET2_OPRN': 'Pellet Plant 2', 'SUB_PELLET2_OPRN': 'Pellet Plant 2', 'CS-PP MECH': 'PP 1', 'CS-RMHS-E&A': 'RMHS', 'CS-RMHS-MECH': 'RMHS', 'RMHS ELECTRICAL': 'RMHS', 'RMHS MECHANICAL': 'RMHS', 'COKE MECHANICAL': 'Coke Oven 1', 'CS-RMHS-OPR': 'RMHS', 'CS-FIRE SAFETY': 'Safety', 'CS-SECURITY': 'Security', 'CS-SINT-E&A': 'Sinter Plant 1', 'CS-SINT-MECH': 'Sinter Plant 1', 'CS-SINT-OPR': 'Sinter Plant 1', 'CS-SP2-ELEC&AUTM': 'Sinter Plant 2', 'CS-SP2-MECHMAINT': 'Sinter Plant 2', 'CS-SP2-OPERATION': 'Sinter Plant 2', 'CS-SIP-E&A': 'SIP', 'CS-SIP-INST': 'SIP', 'CS-SIP-MECH': 'SIP', 'CS-SIP-OPR': 'SIP', 'CS-LF-MECH': 'SMS 1', 'CS-ROLL-SHOP': 'SMS 1', 'CS-SMS-E&A': 'SMS 1', 'CS-SMS-MECH': 'SMS 1', 'CS-SMS-OPR': 'SMS 1', 'SUB-SMS-E&A': 'SMS 1', 'CS-SMS2-CAST-MSS': 'SMS 2', 'CS-SMS2-E&A': 'SMS 2', 'CS-SMS2-MECH': 'SMS 2', 'CS-SMS2-OPR': 'SMS 2', 'CS-STORES DEPT': 'Store', 'REF STORE  BAY-1': 'Store', 'CS-UTILITY': 'Utility', 'CS-UTILTY ELE-P2': 'Utility', 'CS_CMEA': 'Utility', 'CS-UTILITY PH2': 'Utility Oven 2'}

def normalize_storage_location(value):
    """Normalize Ariba storage-location labels for stable mapping lookups."""
    return re.sub(r'[^A-Z0-9]+', '', str(value or '').strip().upper())


def canonical_plant1007_department(value):
    """Normalize known Plant 1007 department spelling variants."""
    label=str(value or '').strip()
    if label.casefold() in ('bf 1','bf1','bf-1'):
        return 'BF1'
    if label.casefold() == 'rhms':
        return 'RMHS'
    return label

DEPARTMENT_UNMAPPED = set(['NA', 'SITEUNLOADMATL', 'BF3PROJECT', 'CSMPPGCICJSW', 'SUBSTRMECHCPP4', 'CSCTL', 'JSWPROJECTSTR', 'CSDRAWING', 'CONVEYORMAINT', 'SUBSTRELECCPP4', 'SUBAGGLOCAPEX', 'DONOTUSE', 'HOSEBANK', 'CSCBPOPRATION', 'SCRAPYARDGEN'])

def _ensure_department_master(conn):
    # Provisioning loads the versioned master. Runtime queries must not issue DDL
    # or re-import the master file into SQL.
    if not _SCHEMA_READY:
        return ensure_department_master(conn)
    return None

def department_for_storage(value, plant='', conn=None):
    """Resolve strictly from approved Plant Code + Storage Location Code master."""
    if conn is not None:
        return lookup_department(conn, plant, value)
    with db() as c:
        _ensure_department_master(c)
        return lookup_department(c, plant, value)

def load_department_mapping(c):
    # Load the approved plant+storage-code master. This is independent of legacy name-only mappings.
    _ensure_department_master(c)
    row=c.execute("SELECT config_value FROM dashboard_config WHERE config_key='department_mapping'").fetchone()
    mapping_version='plant1007-final-20261202-v1'
    if row:
        try: payload=json.loads(row[0])
        except Exception: payload={}
    else:
        payload={}
    # The approved Plant 1007 mapping workbook is the source of truth for this release.
    # Replace older default mappings once; future user edits are then retained.
    if payload.get('mapping_version') != mapping_version:
        payload={'mapping_version':mapping_version,'assignments':dict(DEPARTMENT_MAP),'unmapped':sorted(DEPARTMENT_UNMAPPED)}
        c.execute("INSERT INTO dashboard_config(config_key,config_value) VALUES('department_mapping',?) ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value",(json.dumps(payload),))
        c.commit()
    assignments=payload.get('assignments') or {}
    # Add approved defaults for labels present in the dashboard but missing from the mapping.
    approved_additions={'RMHS ELECTRICAL':'RMHS','RMHS MECHANICAL':'RMHS','COKE MECHANICAL':'Coke Oven 1'}
    existing_keys={normalize_storage_location(k) for k in assignments}
    additions_made=False
    for label,department in approved_additions.items():
        if normalize_storage_location(label) not in existing_keys:
            assignments[label]=department
            existing_keys.add(normalize_storage_location(label))
            additions_made=True
    if additions_made:
        payload['assignments']=assignments
        c.execute("INSERT INTO dashboard_config(config_key,config_value) VALUES('department_mapping',?) ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value",(json.dumps(payload),))
        c.commit()
    unmapped={normalize_storage_location(x) for x in (payload.get('unmapped') or [])}
    # Keep original defaults for legacy installs while allowing explicit removals.
    merged=dict(DEPARTMENT_MAP)
    merged.update({normalize_storage_location(k):str(v).strip() for k,v in assignments.items() if str(v).strip()})
    DEPARTMENT_MAP.clear(); DEPARTMENT_MAP.update(merged)
    DEPARTMENT_UNMAPPED.clear(); DEPARTMENT_UNMAPPED.update(unmapped)
    return payload


def norm_step_sql(alias=''):
    col=f"{alias + '.' if alias else ''}step_name"
    return f"lower(trim(replace(replace(replace({col},'  ',' '),'  ',' '),', ',',')))"
def vertical_sql(alias=''):
    expr=norm_step_sql(alias)
    cases=' '.join(f"WHEN {expr} = '{k.replace(chr(39), chr(39)*2)}' THEN '{v}'" for k,v in VERTICAL_MAP.items())
    return f"(CASE WHEN {expr} IS NULL OR trim({expr})='' OR {expr}='#n/a' OR {expr}='arcl' THEN 'Exception / Untracked' {cases} ELSE 'Unmapped / Review' END)"

def step_vertical(step):
    key=' '.join(str(step or '').lower().replace(', ', ',').split())
    if key in ('#n/a','arcl','', 'none'): return 'Exception / Untracked'
    return VERTICAL_MAP.get(key,'Unmapped / Review')

@contextmanager
def db():
    """Yield a request-scoped SQL Server connection with commit/rollback safety.

    Production defaults to SQL Server and fails closed when IT has not supplied
    its private .env settings. A separate SQLite adapter is used only by the unit-test suite.
    """
    from app.database.sqlserver import connect
    c=connect()
    try:
        yield c
        if getattr(c, 'in_transaction', False):
            c.commit()
    except Exception:
        if getattr(c, 'in_transaction', False):
            c.rollback()
        raise
    finally:
        c.close()

def ensure_app_meta(c):
    if not _SCHEMA_READY:
        c.execute("""CREATE TABLE IF NOT EXISTS app_meta(
            meta_key TEXT PRIMARY KEY, meta_value TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS config_audit_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            revision INTEGER NOT NULL,
            actor_employee_id TEXT,
            actor_role TEXT,
            action TEXT NOT NULL,
            changed_at TEXT NOT NULL,
            old_value TEXT,
            new_value TEXT
        )""")
    c.execute("INSERT OR IGNORE INTO app_meta(meta_key,meta_value) VALUES('config_revision','1')")
    c.execute("INSERT OR IGNORE INTO app_meta(meta_key,meta_value) VALUES('data_revision','0')")

def bump_config_revision(c, action, old_value=None, new_value=None):
    ensure_app_meta(c)
    c.execute("UPDATE app_meta SET meta_value=CAST(meta_value AS INTEGER)+1 WHERE meta_key='config_revision'")
    row=c.execute("SELECT meta_value FROM app_meta WHERE meta_key='config_revision'").fetchone()
    revision=int(row[0] if row else 1)
    user=_AUTH_USER.get() or {}
    c.execute("""INSERT INTO config_audit_log(
        revision,actor_employee_id,actor_role,action,changed_at,old_value,new_value
    ) VALUES(?,?,?,?,?,?,?)""",(
        revision,user.get('employeeId'),user.get('role'),str(action),
        datetime.datetime.now().isoformat(timespec='seconds'),
        json.dumps(old_value,ensure_ascii=False,default=str) if old_value is not None else None,
        json.dumps(new_value,ensure_ascii=False,default=str) if new_value is not None else None
    ))
    return revision

def require_super_admin():
    user=_AUTH_USER.get() or {}
    if user.get('role')!='SUPER_ADMIN':
        raise HTTPException(403,'Super Admin permission required.')

def latest(c):
    r=c.execute('SELECT * FROM snapshot_runs ORDER BY report_date DESC,id DESC LIMIT 1').fetchone()
    if not r: raise HTTPException(503,'No report snapshot loaded')
    return r

def snap(c,d):
    r=c.execute('SELECT * FROM snapshot_runs WHERE report_date=? ORDER BY id DESC LIMIT 1',(d,)).fetchone()
    if not r: raise HTTPException(404,f'No report snapshot for {d}')
    return r

def vals(v):
    return [x.strip() for x in str(v or '').split('|') if x.strip()]

# Dashboard default population: keep all KPIs, charts, tracker and comparisons
# restricted to the selected JSW plants, locations and creator cohort.
# Procurement vertical classification is derived from PR number prefixes.
# Supply: 160* and 84*; Service: 150*; Capex: 130*.
PROCUREMENT_PREFIXES = {
    'supply': ('160', '084', '84'),
    'service': ('150',),
    'capex': ('130',),
}

def apply_dashboard_defaults(pr_creator='', plant='', location=''):
    # Supply-specific defaults are populated from the report-driven filter endpoint.
    return pr_creator, plant, location

def procurement_vertical(pr_number):
    p=str(pr_number or '').lstrip('0')
    if p.startswith('160') or p.startswith('84'): return 'Supply'
    if p.startswith('150'): return 'Service'
    if p.startswith('130'): return 'Capex'
    return 'Other / Unclassified'

def _norm_department_key(value):
    return re.sub(r'[^a-z0-9]+','',str(value or '').casefold())

def _resolve_department_scope(user, c=None):
    """Resolve department access from the approved plant + storage-code master."""
    user=dict(user or {})
    if user.get('role')!='USER_DEPARTMENT':
        return user
    if c is None:
        with db() as conn:
            return _resolve_department_scope(user, conn)
    conn=c
    try:
        target=_norm_department_key(user.get('department'))
        plants=[str(x).strip() for x in (user.get('plantCodes') or []) if str(x).strip()]
        if not plants and user.get('plantCode'):
            plants=[str(user.get('plantCode')).strip()]
        pairs=[]
        if conn is not None:
            _ensure_department_master(conn)
            sql="SELECT plant_code,storage_location_code,storage_location_name FROM department_storage_master WHERE mapping_status='CONFIRMED' AND LOWER(TRIM(department))=LOWER(TRIM(?))"
            args=[str(user.get('department') or '')]
            if plants:
                sql += " AND plant_code IN (" + ','.join(['?']*len(plants)) + ")"
                args.extend(plants)
            for r in conn.execute(sql,args):
                pairs.append({'plant_code':str(r['plant_code']),'storage_location_code':str(r['storage_location_code']),'storage_location_name':str(r['storage_location_name'] or '').strip()})
        user['storage_location_pairs']=pairs
        user['storage_locations']=sorted({x['storage_location_name'] for x in pairs if x['storage_location_name']},key=str.casefold)
        user['plantCodes']=plants
    except Exception:
        user['storage_locations']=[]
        user['storage_location_pairs']=[]
    return user

def _append_department_pair_scope(where, args, alias='', *, po_table=False):
    """Apply the authenticated department boundary using the approved plant+storage-code master.

    PO rows do not carry storage_location_code in the source schema, so their
    department is resolved through the PR's pending-task history. Unmapped PRs
    are deliberately not exposed to a department-scoped user.
    """
    user = _AUTH_USER.get() or {}
    if user.get('role') != 'USER_DEPARTMENT':
        return
    department = str(user.get('department') or '').strip()
    if not department:
        where.append('1=0')
        return
    if po_table:
        a = alias or 'o.'
        # Attribute PO records through any retained PR workflow snapshot.
        # Completed PRs may have no pending task in the PO's own snapshot.
        where.append(f"EXISTS (SELECT 1 FROM pending_tasks dept_pt "
                     f"JOIN department_storage_master dept_map "
                     f"ON dept_map.plant_code=dept_pt.plant "
                     f"AND dept_map.storage_location_code=dept_pt.storage_location_code "
                     f"AND dept_map.mapping_status='CONFIRMED' "
                     f"WHERE dept_pt.pr_number={a}pr_number "
                     f"AND LOWER(TRIM(dept_map.department))=LOWER(TRIM(?)))")
        args.append(department)
        return
    else:
        a = alias
        pairs = user.get('storage_location_pairs') or []
        if not pairs:
            where.append('1=0')
            return
        pair_sql=[]
        for pair in pairs:
            pair_sql.append(f"({a}plant=? AND {a}storage_location_code=?)")
            args.extend([str(pair.get('plant_code') or ''), str(pair.get('storage_location_code') or '')])
        where.append('('+' OR '.join(pair_sql)+')')


def _department_user_can_access_pr(c, pr_number, user=None):
    user = user or _AUTH_USER.get() or {}
    if user.get('role') != 'USER_DEPARTMENT':
        return True
    department = str(user.get('department') or '').strip()
    if not department:
        return False
    row = c.execute("""SELECT 1 FROM pending_tasks pt
        JOIN department_storage_master dm
          ON dm.plant_code=pt.plant AND dm.storage_location_code=pt.storage_location_code
         AND dm.mapping_status='CONFIRMED'
        WHERE pt.pr_number=? AND LOWER(TRIM(dm.department))=LOWER(TRIM(?)) LIMIT 1""",
        (str(pr_number), department)).fetchone()
    return bool(row)


def add_filter(where,args,value,col,alias=''):
    # Authorization scope is applied by _append_department_pair_scope at each
    # query boundary. User-selected filters remain ordinary narrowing filters;
    # they can never widen the approved department pair set.
    pre = alias
    items=vals(value)
    if items:
        if col == 'location':
            # Ariba exports can contain inconsistent case, whitespace or site suffixes.
            patterns=[]
            for item in items:
                token=str(item).strip().casefold()
                if token in ('anjar gujrat','gujarat anjar'):
                    token='anjar'
                patterns.append(f"LOWER(TRIM(COALESCE({alias}{col},''))) LIKE ?")
                args.append(f"%{token}%")
            where.append('('+' OR '.join(patterns)+')')
        else:
            where.append(f"{alias}{col} IN ({','.join(['?']*len(items))})")
            args.extend(items)


def add_creator_filter(where,args,value,alias='',cfg=None):
    """Filter by PR Creator, with narrowly-scoped Ariba ID/owner fallbacks.

    A task owner is never substituted for a populated, valid PR Creator. The
    Priyanka K fallback is used only when the PR Creator field is blank or '-'.
    """
    items=vals(value)
    if not items:
        return
    col=f"{alias}pr_creator_name"
    idcol=f"{alias}pr_creator"
    prcol=f"{alias}pr_number"
    invalid=f"LOWER(TRIM(COALESCE({col},''))) IN ('','-','na','n/a','none','null','nan','not specified','not available')"
    clauses=[]
    for name in items:
        low=name.casefold().strip()
        if low in ('not specified','unassigned'):
            missing=f"NOT EXISTS (SELECT 1 FROM pending_tasks pc WHERE pc.pr_number={prcol} AND LOWER(TRIM(COALESCE(pc.pr_creator_name,''))) NOT IN ('','-','na','n/a','none','null','nan','not specified','not available')) AND NOT EXISTS (SELECT 1 FROM po_records oc WHERE oc.pr_number={prcol} AND LOWER(TRIM(COALESCE(oc.pr_creator_name,''))) NOT IN ('','-','na','n/a','none','null','nan','not specified','not available'))"
            clauses.append((f"({missing})",[]))
            continue
        tokens=[t for t in re.findall(r'[a-z0-9]+',low) if t not in ('mr','mrs','ms')]
        name_clause=''
        name_params=[]
        if tokens:
            name_clause='('+' AND '.join(f"LOWER(COALESCE({col},'')) LIKE ?" for _ in tokens)+')'
            name_params=[f"%{token}%" for token in tokens]
        alias_clauses=[]
        if 'sagar' in low and 'gupta' in low:
            alias_clauses.append(f"{idcol}='01095091'")
        if 'priyanka' in low:
            alias_clauses.append(f"{idcol}='01092322'")
            if alias != 'o.':
                owner_col=f"{alias}task_owner"
                alias_clauses.append(f"({invalid} AND LOWER(TRIM(COALESCE({owner_col},''))) LIKE '%priyanka k%')")
        pieces=[]; params=[]
        if name_clause:
            pieces.append(name_clause); params.extend(name_params)
        pieces.extend(alias_clauses)
        if pieces:
            clauses.append(('('+' OR '.join(pieces)+')',params))
    if clauses:
        where.append('('+' OR '.join(x[0] for x in clauses)+')')
        for _,params in clauses:
            args.extend(params)


def add_pr_prefix(where,args,prefix,alias=''):
    col=f"{alias}pr_number"
    if prefix in PROCUREMENT_PREFIXES:
        clauses=[]
        for p in PROCUREMENT_PREFIXES[prefix]:
            clauses.append(f"{col} LIKE ?")
            args.append(p+'%')
        where.append('('+' OR '.join(clauses)+')')
    elif prefix == 'other':
        where.append(f"({col} NOT LIKE '160%' AND {col} NOT LIKE '84%' AND {col} NOT LIKE '084%' AND {col} NOT LIKE '150%' AND {col} NOT LIKE '130%')")

def scope_sql(scope, alias=''):
    pre=alias+'.' if alias else ''
    auth_user = _AUTH_USER.get()
    if auth_user and auth_user.get('role') == 'USER_DEPARTMENT':
        # Department users are scoped separately by _append_department_pair_scope,
        # which uses the approved plant + storage-location-code master. Never
        # hardcode a single company, plant or location here (users may belong to
        # departments spanning Dolvi, Salav and Anjar).
        return ''
    if scope == 'all': return ''
    return f" AND {pre}business IN ('JSW Steel Ltd.','JSW Green Steel Ltd.','JSW JFE Steel Limited')"

def task_map(c,sid,scope='focus',pr_creator='',vertical='',filters=None,pr_numbers=None):
    filters=filters or {}; pr_numbers=set(pr_numbers or [])
    filters=dict(filters)
    _ensure_supply_admin_tables(c)
    extra=scope_sql(scope)
    where=["snapshot_id=?", _supply_creator_exclusion_sql(), "COALESCE(pr_number,'')<>''", "(LOWER(TRIM(COALESCE(step_name,''))) NOT LIKE '1.a verify pr details%' AND LOWER(TRIM(COALESCE(step_name,'')))<>'1a. verify pr details')", "1=1"+extra]; args=[sid]
    _append_department_pair_scope(where,args,'')
    for value,col in [(pr_creator,'pr_creator_name'),(filters.get('business',''),'business'),(filters.get('plant',''),'plant'),(filters.get('location',''),'location'),(filters.get('sourcing',''),'sourcing'),(filters.get('step',''),'step_name'),(filters.get('tat',''),'tat_status'),(filters.get('task_owner',''),'task_owner'),(filters.get('storage_location',''),'storage_location')]:
        add_filter(where,args,value,col)
    add_pr_prefix(where,args,filters.get('pr_prefix',''))
    if pr_numbers:
        c.execute('CREATE TEMP TABLE IF NOT EXISTS requested_pr_numbers (pr_number TEXT PRIMARY KEY)')
        c.execute('DELETE FROM requested_pr_numbers')
        c.executemany('INSERT OR IGNORE INTO requested_pr_numbers(pr_number) VALUES(?)', [(str(x),) for x in pr_numbers])
        where.append('EXISTS (SELECT 1 FROM requested_pr_numbers q WHERE q.pr_number=pending_tasks.pr_number)')
    rows=c.execute('''SELECT pr_number,step_name,sourcing,task_owner,task_start_date,tat_status,tat_days,total_days,project_owner,pr_creator_name,pr_value,plant,business,location,project_id,rfq,state,storage_location_code,storage_location
                      FROM pending_tasks WHERE '''+' AND '.join(where)+''' ORDER BY pr_number,task_start_date''',args).fetchall()
    if vertical:
        rows=[r for r in rows if step_vertical(r['step_name']) in vals(vertical)]
    out={}
    for r in rows: out.setdefault(r['pr_number'],[]).append(dict(r))
    return out

def normset(vals):
    return sorted({str(v).strip() for v in vals if v and str(v).strip()})

def movement_calc(c,old_s,new_s,scope='focus',pr_creator='',vertical='',filters=None,pr_numbers=None):
    filters=filters or {}; pr_numbers=list(dict.fromkeys(str(x).strip() for x in (pr_numbers or []) if str(x).strip()))
    # An explicit PR list is an audit-style lookup against the complete two snapshots.
    # Do not silently drop pasted numbers because of dashboard default filters.
    explicit_list=bool(pr_numbers)
    if explicit_list:
        compare_scope='all'; creator_for_compare=''; compare_vertical=''
        # Explicit PR lookup ignores default dashboard filters, but honours an
        # explicitly selected Department/Storage Location cohort.
        base_filters={'storage_location': (filters or {}).get('storage_location','')}
    else:
        compare_scope=scope; creator_for_compare=pr_creator; compare_vertical=vertical
        base_filters=dict(filters)
    storage_values=vals(base_filters.get('storage_location',''))
    base_filters=dict(base_filters); base_filters['storage_location']=''
    old_full=task_map(c,old_s['id'],compare_scope,creator_for_compare,compare_vertical,base_filters,pr_numbers)
    new_full=task_map(c,new_s['id'],compare_scope,creator_for_compare,compare_vertical,base_filters,pr_numbers)
    if storage_values:
        def in_storage(rows):
            return {pr for pr,items in rows.items() if any((x.get('storage_location') or '').strip() in storage_values for x in items)}
        cohort=in_storage(old_full)|in_storage(new_full)
        old={pr:rows for pr,rows in old_full.items() if pr in cohort}
        new={pr:rows for pr,rows in new_full.items() if pr in cohort}
    else:
        old,new=old_full,new_full
    extra='' if explicit_list else scope_sql(scope,'o')
    _ensure_supply_admin_tables(c)
    exclusion=_supply_creator_exclusion_sql('o.')
    old_po_where=['o.snapshot_id=?','o.pr_number IS NOT NULL',exclusion+extra]; old_po_args=[old_s['id']]
    new_po_where=['o.snapshot_id=?','o.pr_number IS NOT NULL',exclusion+extra]; new_po_args=[new_s['id']]
    if not explicit_list:
        _append_department_pair_scope(old_po_where,old_po_args,'o.',po_table=True)
        _append_department_pair_scope(new_po_where,new_po_args,'o.',po_table=True)
    oldpo={r['pr_number'] for r in c.execute('SELECT DISTINCT o.pr_number FROM po_records o WHERE '+' AND '.join(old_po_where),old_po_args)}
    newpo={r['pr_number'] for r in c.execute('SELECT DISTINCT o.pr_number FROM po_records o WHERE '+' AND '.join(new_po_where),new_po_args)}
    # PO-only rows cannot be attributed to storage/owner/stage filters; when these are applied,
    # restrict PO transitions to PRs represented by matching pending task rows in either snapshot.
    if (not explicit_list and (vertical or any(filters.values()))) or storage_values:
        eligible=set(old)|set(new); oldpo &= eligible; newpo &= eligible
    if explicit_list:
        oldpo &= set(pr_numbers); newpo &= set(pr_numbers)
    result=[]
    pr_population=pr_numbers if explicit_list else sorted(set(old)|set(new)|oldpo|newpo)
    for pr in pr_population:
        a=old.get(pr,[]); b=new.get(pr,[])
        osrc=normset(x['sourcing'] for x in a); nsrc=normset(x['sourcing'] for x in b)
        ostage=normset(x['step_name'] for x in a); nstage=normset(x['step_name'] for x in b)
        if not a and b: status='New PR'
        elif pr not in oldpo and pr in newpo: status='PO generated'
        elif a and b and osrc!=nsrc and len(osrc)==1 and len(nsrc)==1: status='Ownership transferred'
        elif a and b and osrc!=nsrc: status='Multiple sourcing groups / review'
        elif a and b and ostage!=nstage: status='Workflow stage changed'
        elif a and b: status='No movement'
        elif pr in oldpo and pr not in newpo: status='PO record no longer present / verify'
        elif a and not b and pr not in newpo: status='No longer pending / verify'
        elif not a and not b and pr not in oldpo and pr not in newpo: status='Not found in either report'
        else: continue
        # Derive verticals from each snapshot's actual workflow Step Name using the
        # approved 21-stage mapping. Exception/unmapped labels remain review labels,
        # never a fourth procurement vertical.
        old_verticals=sorted({step_vertical(x.get('step_name')) for x in a})
        new_verticals=sorted({step_vertical(x.get('step_name')) for x in b})
        vertical_order={'GBS':0,'LB':1,'CPT':2,'Exception / Untracked':3,'Unmapped / Review':4}
        old_verticals.sort(key=lambda x: vertical_order.get(x,9))
        new_verticals.sort(key=lambda x: vertical_order.get(x,9))
        creator_names=normset([x.get('pr_creator_name') for x in (b or a) if x.get('pr_creator_name')])
        if not creator_names:
            for snap_id in (new_s['id'],old_s['id']):
                cr=c.execute('SELECT GROUP_CONCAT(DISTINCT pr_creator_name) FROM po_records WHERE snapshot_id=? AND pr_number=?',(snap_id,pr)).fetchone()[0]
                if cr:
                    creator_names=normset(cr.split(','))
                    break
        po_snap_id = new_s['id'] if pr in newpo else old_s['id']
        po_rows = c.execute('SELECT DISTINCT po_number FROM po_records WHERE snapshot_id=? AND pr_number=? AND COALESCE(TRIM(po_number),\'\')<>\'\' ORDER BY po_number',(po_snap_id,pr)).fetchall()
        po_numbers = ', '.join(normset(r['po_number'] for r in po_rows))
        previous_departments=normset(department_for_storage(x.get('storage_location_code'), x.get('plant'), c) for x in a)
        current_departments=normset(department_for_storage(x.get('storage_location_code'), x.get('plant'), c) for x in b)
        result.append({'pr_number':pr,'po_numbers':po_numbers,'found_in_reports':bool(a or b or pr in oldpo or pr in newpo),'pr_creator_name':', '.join(creator_names) or 'Not available','movement':status,'last_sourcing':', '.join(osrc) or None,'current_sourcing':', '.join(nsrc) or None,
                       'last_stage':', '.join(ostage) or None,'current_stage':', '.join(nstage) or None,
                       'last_verticals':', '.join(old_verticals) or None,'current_verticals':', '.join(new_verticals) or None,
                       'last_task_rows':len(a),'current_task_rows':len(b),
                       'last_storage_locations':', '.join(normset(x.get('storage_location') for x in a)) or None,
                       'current_storage_locations':', '.join(normset(x.get('storage_location') for x in b)) or None,
                       'last_departments':', '.join(previous_departments) or ('Unmapped' if a else None),
                       'current_departments':', '.join(current_departments) or ('Unmapped' if b else None),
                       'pr_value':next((x.get('pr_value') for x in (b or a) if x.get('pr_value') not in (None,'')),None),
                       'current_task_owners':', '.join(normset(x.get('task_owner') for x in b)) or None,
                       'previous_task_owners':', '.join(normset(x.get('task_owner') for x in a)) or None,
                       'tat_days':max([int(x.get('tat_days') or 0) for x in (b or a)] or [0]),
                       'tat_status':', '.join(normset(x.get('tat_status') for x in (b or a))) or None,
                       'po_status':'PO generated' if po_numbers else 'Pending'})
    counts=dict(Counter(x['movement'] for x in result))
    transfers=Counter(f"{x['last_sourcing']} → {x['current_sourcing']}" for x in result if x['movement']=='Ownership transferred')
    old_task_rows=sum(len(v) for v in old_full.values())
    new_task_rows=sum(len(v) for v in new_full.values())
    old_cohort_rows=sum(len(v) for v in old.values())
    new_cohort_rows=sum(len(v) for v in new.values())
    return {'available':True,'from_date':old_s['report_date'],'to_date':new_s['report_date'],'counts':counts,'transfer_matrix':dict(transfers),'items':result,
            'input_count':len(pr_numbers) if explicit_list else len(result),
            'matched_count':sum(1 for x in result if x.get('found_in_reports')),
            'not_found_count':sum(1 for x in result if not x.get('found_in_reports')),
            'explicit_pr_list':explicit_list,
            'diagnostics':{'from_snapshot_id':old_s['id'],'to_snapshot_id':new_s['id'],
                           'from_pending_task_rows_before_department_filter':old_task_rows,
                           'to_pending_task_rows_before_department_filter':new_task_rows,
                           'from_pending_task_rows_in_selected_cohort':old_cohort_rows,
                           'to_pending_task_rows_in_selected_cohort':new_cohort_rows,
                           'from_po_pr_count':len(oldpo),'to_po_pr_count':len(newpo),
                           'selected_storage_locations':storage_values}}

@app.get('/api/build-info')
def build_info():
    return {'build_id':BUILD_ID}

@app.get('/')
def home(request: Request):
    if not _read_auth_user(request.cookies.get('jsw_prpo_session','')):
        from fastapi.responses import RedirectResponse
        return RedirectResponse('/login', status_code=303)
    return FileResponse(BASE/'app'/'static'/'index.html', headers={'Cache-Control':'no-store, no-cache, must-revalidate, max-age=0','Pragma':'no-cache'})

@app.get('/login-preview')
def login_preview():
    return FileResponse(BASE/'app'/'static'/'login_preview.html', headers={'Cache-Control':'no-store, no-cache, must-revalidate, max-age=0','Pragma':'no-cache'})

@app.get('/api/meta')
def meta():
    # Dashboard facts are read exclusively from committed SQL Server snapshots.
    with db() as c:
        s=c.execute('SELECT * FROM snapshot_runs ORDER BY report_date DESC,id DESC LIMIT 1').fetchone()
        dates=[dict(x) for x in c.execute('SELECT id,report_date,file_name,imported_at,pending_rows,po_rows,nfa_rows,pending_source_rows,pending_skipped_rows,po_source_rows,po_skipped_rows,nfa_source_rows,nfa_skipped_rows FROM snapshot_runs ORDER BY report_date')]
    auth_user = _AUTH_USER.get()
    if auth_user and auth_user.get('role') == 'USER_DEPARTMENT':
        # Department users only need the reporting date; do not disclose
        # company-wide row counts, source filenames or import diagnostics.
        latest_public = dict(s) if s else None
        if latest_public:
            for key in ('file_name','pending_rows','po_rows','nfa_rows','pending_source_rows',
                        'pending_skipped_rows','po_source_rows','po_skipped_rows',
                        'nfa_source_rows','nfa_skipped_rows'):
                latest_public.pop(key, None)
        return {'latest':latest_public,
                'snapshots':[{'id':x['id'],'report_date':x['report_date']} for x in dates]}
    if auth_user and auth_user.get('role') != 'SUPER_ADMIN':
        latest_public = dict(s) if s else None
        if latest_public:
            for key in ('file_name','pending_rows','po_rows','nfa_rows','pending_source_rows',
                        'pending_skipped_rows','po_source_rows','po_skipped_rows',
                        'nfa_source_rows','nfa_skipped_rows'):
                latest_public.pop(key, None)
        return {'latest': latest_public,
                'snapshots': [{'id': x['id'], 'report_date': x['report_date']} for x in dates]}
    return {'latest':dict(s) if s else None,'snapshots':dates}

@app.get('/api/dashboard-settings')
def get_dashboard_settings():
    with db() as c: return ensure_settings(c)

@app.post('/api/dashboard-settings')
async def save_dashboard_settings(request: Request):
    require_super_admin()
    payload=await request.json()
    creators=[str(x).strip() for x in payload.get('creators',[]) if str(x).strip()]
    locations=[str(x).strip() for x in payload.get('locations',[]) if str(x).strip()]
    plants=[str(x).strip() for x in payload.get('plants',[]) if str(x).strip()]
    businesses=[str(x).strip() for x in payload.get('business',[]) if str(x).strip()]
    if payload.get('vertical','supply')!='supply': raise HTTPException(400,'Supply default vertical must remain Supply')
    cfg={'vertical':'supply','business':businesses or ['JSW Steel Ltd.'],'locations':locations,'plants':plants,'plant_defaults_configured':True,'creators':list(dict.fromkeys(creators))}
    with db() as c:
        old_row=c.execute("SELECT config_value FROM dashboard_config WHERE config_key='supply_defaults'").fetchone()
        old_cfg=json.loads(old_row[0]) if old_row else None
        ensure_settings(c)
        c.execute("UPDATE dashboard_config SET config_value=? WHERE config_key='supply_defaults'",(json.dumps(cfg),))
        revision=bump_config_revision(c,'supply_defaults_updated',old_cfg,cfg)
        c.commit()
    return {'saved':True,'config_revision':revision,**cfg}

@app.get('/api/filters')
def filters(scope:str='focus',pr_prefix:str='supply',business:str='',location:str='',plant:str=''):
    with db() as c:
        s=latest(c); out={}; extra=scope_sql(scope)
        # Supply defaults are maintained by users in Dashboard Settings.
        cfg=ensure_settings(c)
        supply_default_business=set(cfg.get('business',[])) if pr_prefix=='supply' else set()
        supply_default_locations=set(cfg.get('locations',[])) if pr_prefix=='supply' else set()
        supply_default_plants=set(cfg.get('plants',[])) if pr_prefix=='supply' else set()
        for key,col in [('business','business'),('plant','plant'),('location','location'),('sourcing','sourcing'),('step','step_name'),('tat','tat_status'),('task_owner','task_owner'),('storage_location','storage_location')]:
            prefix_where=[]; prefix_args=[]
            _append_department_pair_scope(prefix_where,prefix_args,'')
            if key=='storage_location':
                add_pr_prefix(prefix_where,prefix_args,pr_prefix)
            for selected, selected_col in ((business,'business'),(location,'location'),(plant,'plant')):
                if selected: add_filter(prefix_where,prefix_args,selected,selected_col)
            add_filter(prefix_where,prefix_args,'|'.join(cfg.get('business') or []),'business')
            add_filter(prefix_where,prefix_args,'|'.join(cfg.get('locations') or []),'location')
            add_filter(prefix_where,prefix_args,'|'.join(cfg.get('plants') or []),'plant')
            if key in ('business','location','plant'): 
                configured=(cfg.get('business',[]) if key=='business' else cfg.get('locations',[]) if key=='location' else cfg.get('plants',[]))
                if configured: add_filter(prefix_where,prefix_args,'|'.join(configured),col)
            prefix_sql=(' AND '+' AND '.join(prefix_where)) if prefix_where else ''
            values=[r[0] for r in c.execute(f"SELECT DISTINCT {col} FROM pending_tasks WHERE snapshot_id=? AND {col} IS NOT NULL AND TRIM({col})<>''"+(" AND storage_location<>'-'" if key=='storage_location' else '')+extra+prefix_sql+f" ORDER BY {col}",(s['id'],*prefix_args))]
            out[key]=[]
            for v in values:
                is_default=(key=='business' and v in supply_default_business) or (key=='location' and v in supply_default_locations) or (key=='plant' and (v in supply_default_plants if supply_default_plants else False))
                out[key].append({'value':v,'label':v,'default':bool(is_default)})
        creator_where_pending=['snapshot_id=?', "pr_creator_name IS NOT NULL", "TRIM(pr_creator_name)<>''", "pr_creator_name<>'-'"]
        creator_args_pending=[s['id']]
        creator_where_po=['snapshot_id=?', "pr_creator_name IS NOT NULL", "TRIM(pr_creator_name)<>''", "pr_creator_name<>'-'"]
        creator_args_po=[s['id']]
        if scope != 'all':
            creator_where_pending.append("business IN ('JSW Steel Ltd.','JSW Green Steel Ltd.','JSW JFE Steel Limited')")
            creator_where_po.append("business IN ('JSW Steel Ltd.','JSW Green Steel Ltd.','JSW JFE Steel Limited')")
        # Cascade creator choices to the selected company, location and plant.
        for value, col in ((business,'business'),(location,'location'),(plant,'plant')):
            selected_values=vals(value)
            if selected_values:
                marks=','.join(['?']*len(selected_values))
                creator_where_pending.append(f'{col} IN ({marks})'); creator_args_pending.extend(selected_values)
                creator_where_po.append(f'{col} IN ({marks})'); creator_args_po.extend(selected_values)
        for clauses,args in ((creator_where_pending,creator_args_pending),(creator_where_po,creator_args_po)):
            if pr_prefix in PROCUREMENT_PREFIXES:
                clauses.append('('+' OR '.join(['pr_number LIKE ?']*len(PROCUREMENT_PREFIXES[pr_prefix]))+')')
                args.extend([x+'%' for x in PROCUREMENT_PREFIXES[pr_prefix]])
            elif pr_prefix == 'other':
                clauses.append("(pr_number NOT LIKE '160%' AND pr_number NOT LIKE '84%' AND pr_number NOT LIKE '084%' AND pr_number NOT LIKE '150%' AND pr_number NOT LIKE '130%')")
        sql='SELECT pr_creator_name FROM pending_tasks WHERE '+' AND '.join(creator_where_pending)+' UNION SELECT pr_creator_name FROM po_records WHERE '+' AND '.join(creator_where_po)+' ORDER BY pr_creator_name'
        available=[r[0] for r in c.execute(sql,creator_args_pending+creator_args_po)]

        # Editable Supply creator cohort configured in Dashboard Settings.
        # Dashboard Settings stores the canonical display names selected by the
        # user. Keep those names unchanged in the filter response. Previously this
        # endpoint replaced a configured name such as "Pooja Patil" with the raw
        # Ariba spelling "Pooja V Patil" when resolving the available data. The
        # front end then compared the raw spelling with the configured label and
        # failed to check the default creator. The SQL creator filter already
        # matches all meaningful name tokens, so "Pooja Patil" correctly finds
        # source rows named "Pooja V Patil" without changing the saved default.
        supply_default_names = cfg.get('creators',[]) if pr_prefix=='supply' else []
        supply_defaults=set(supply_default_names)
        if pr_prefix=='supply':
            # Only show active creator-master names that are present on mapped
            # Supply records in the current snapshot. If no creator is selected,
            # summary() intentionally applies no creator restriction and shows
            # the complete Supply population.
            eligible=[]
            try:
                snaprow=c.execute("SELECT id FROM snapshot_runs ORDER BY report_date DESC,id DESC LIMIT 1").fetchone()
                if snaprow:
                    source_rows=c.execute("""SELECT DISTINCT TRIM(pr_creator_name) creator,TRIM(plant) plant,
                                              TRIM(storage_location) storage_location,TRIM(pr_number) pr_number
                        FROM pending_tasks WHERE snapshot_id=? AND plant IN (?,?,?,?,?,?,?)
                        AND (TRIM(pr_number) LIKE '160%' OR TRIM(pr_number) LIKE '084%')
                        AND pr_creator_name IS NOT NULL AND TRIM(pr_creator_name)<>''
                        AND LOWER(TRIM(pr_creator_name)) NOT IN ('-','na','n/a','none','null','nan','not specified','not available')""",
                        (snaprow['id'],*SUPPLY_PLANT_MASTER.keys())).fetchall()
                    maprow=c.execute("SELECT config_value FROM dashboard_config WHERE config_key='plant_1007_department_mapping'").fetchone()
                    try: assignments=json.loads(maprow[0]).get('assignments') if maprow else None
                    except Exception: assignments=None
                    assignments=assignments or dict(PLANT1007_INITIAL_ASSIGNMENTS)
                    lookup={normalize_storage_location(k):str(v).strip() for k,v in assignments.items()}
                    for rr in source_rows:
                        if str(rr['creator']).strip().isdigit(): continue
                        sk=normalize_storage_location(rr['storage_location']); pc=str(rr['plant']).strip()
                        if pc=='1007': mapped=bool(lookup.get(sk))
                        else: mapped=bool(sk and sk not in DEPARTMENT_UNMAPPED and sk in DEPARTMENT_MAP)
                        if mapped: eligible.append(str(rr['creator']).strip())
            except Exception:
                eligible=[]
            available=sorted(set(supply_default_names).intersection(eligible),key=str.casefold)
        out['pr_creator']=[{'value':v,'label':v,'default':v in supply_defaults} for v in available]
        out['pr_creator_default_count']=len(supply_defaults) if pr_prefix=='supply' else len(available)
        out['pr_creator_default_names']=sorted(supply_default_names,key=str.casefold) if pr_prefix=='supply' else []
        vx=vertical_sql()
        # Workflow vertical options are discovered from the latest imported
        # workflow task values. They are not a PR Creator assignment list.
        try:
            if s:
                observed=c.execute(f"SELECT DISTINCT {vertical_sql()} AS vertical_name FROM pending_tasks WHERE snapshot_id=? ORDER BY vertical_name",(s['id'],)).fetchall()
                out['vertical']=[r['vertical_name'] for r in observed if r['vertical_name']]
            else:
                out['vertical']=[]
        except Exception:
            out['vertical']=[]
        out['procurement_vertical']=['Supply','Service','Capex']
        return out


@app.get('/api/plant/1007/department-mapping')
def get_plant1007_department_mapping():
    with db() as c:
        row=c.execute("SELECT config_value FROM dashboard_config WHERE config_key='plant_1007_department_mapping'").fetchone()
        if row:
            try: cfg=json.loads(row[0])
            except Exception: cfg={'assignments':dict(PLANT1007_INITIAL_ASSIGNMENTS),'departments':sorted(set(PLANT1007_INITIAL_ASSIGNMENTS.values()),key=str.casefold)}
        else:
            cfg={'assignments':dict(PLANT1007_INITIAL_ASSIGNMENTS)}
            c.execute("INSERT INTO dashboard_config(config_key,config_value) VALUES('plant_1007_department_mapping',?)",(json.dumps(cfg),)); c.commit()
        # The register defines the approved starting list. Add any new Plant 1007 locations found in reports as unassigned.
        rows=c.execute("SELECT DISTINCT storage_location FROM pending_tasks WHERE TRIM(COALESCE(plant,''))='1007' AND storage_location IS NOT NULL AND TRIM(storage_location)<>'' AND storage_location<>'-' ORDER BY storage_location COLLATE NOCASE").fetchall()
        locations={normalize_storage_location(k):k for k in PLANT1007_REGISTER}
        for r in rows: locations.setdefault(normalize_storage_location(r[0]),str(r[0]).strip())
        assignments=cfg.get('assignments') or {}
        # Add newly approved defaults only when the user has not already mapped these locations.
        approved_additions={'RMHS ELECTRICAL':'RMHS','RMHS MECHANICAL':'RMHS','COKE MECHANICAL':'Coke Oven 1'}
        existing_keys={normalize_storage_location(k) for k in assignments}
        changed=False
        for label,department in approved_additions.items():
            if normalize_storage_location(label) not in existing_keys:
                assignments[label]=department
                existing_keys.add(normalize_storage_location(label))
                changed=True
        if changed:
            cfg['assignments']=assignments
            cfg['departments']=sorted(set((cfg.get('departments') or []) + list(approved_additions.values())),key=str.casefold)
            c.execute("INSERT INTO dashboard_config(config_key,config_value) VALUES('plant_1007_department_mapping',?) ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value",(json.dumps(cfg),))
            c.commit()
        lookup={normalize_storage_location(k):canonical_plant1007_department(v) for k,v in assignments.items() if str(v).strip()}
        items=[]
        for key,label in sorted(locations.items(),key=lambda x:x[1].casefold()):
            items.append({'storage_location':label,'plant':'1007','department':lookup.get(key,''),'distinct_prs':PLANT1007_REGISTER.get(label,{}).get('distinct_prs',0),'task_rows':PLANT1007_REGISTER.get(label,{}).get('task_rows',0)})
        departments=sorted({canonical_plant1007_department(x) for x in (cfg.get('departments') or []) if str(x).strip()} | {x['department'] for x in items if x['department']},key=str.casefold)
        return {'plant':'1007','items':items,'departments':departments,'unassigned_label':'Plant 1007 — Unassigned','initial_register_count':len(PLANT1007_REGISTER)}

@app.post('/api/plant/1007/department-mapping')
async def save_plant1007_department_mapping(request: Request):
    require_super_admin()
    payload=await request.json(); assignments={}
    departments=sorted({str(x).strip() for x in (payload.get('departments') or []) if str(x).strip()},key=str.casefold)
    for storage,department in (payload.get('assignments') or {}).items():
        key=str(storage or '').strip(); dept=str(department or '').strip()
        if key and dept: assignments[key]=canonical_plant1007_department(dept)
    # Only known Plant 1007 locations may be changed through this endpoint.
    known={normalize_storage_location(x) for x in PLANT1007_REGISTER}
    with db() as c:
        rows=c.execute("SELECT DISTINCT storage_location FROM pending_tasks WHERE TRIM(COALESCE(plant,''))='1007' AND storage_location IS NOT NULL AND TRIM(storage_location)<>'' AND storage_location<>'-'").fetchall()
        known.update(normalize_storage_location(r[0]) for r in rows)
        clean={k:v for k,v in assignments.items() if normalize_storage_location(k) in known}
        oldrow=c.execute("SELECT config_value FROM dashboard_config WHERE config_key='plant_1007_department_mapping'").fetchone()
        oldcfg=json.loads(oldrow[0]) if oldrow else None
        newcfg={'assignments':clean,'departments':departments}
        c.execute("INSERT INTO dashboard_config(config_key,config_value) VALUES('plant_1007_department_mapping',?) ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value",(json.dumps(newcfg),))
        revision=bump_config_revision(c,'plant_1007_department_mapping_updated',oldcfg,newcfg)
        c.commit()
    return {'saved':True,'config_revision':revision,'plant':'1007','assigned_count':len(clean),'unassigned_count':len(known)-len(clean)}

@app.get('/api/admin/department-master')
def get_approved_department_master():
    require_super_admin()
    with db() as c:
        _ensure_department_master(c)
        rows=c.execute("SELECT plant_code,storage_location_code,storage_location_name,department,location_name,supply_pending_rows,mapping_status,reviewer_comments FROM department_storage_master ORDER BY CAST(plant_code AS INTEGER),CAST(storage_location_code AS INTEGER)").fetchall()
        departments=sorted({str(r['department']) for r in rows},key=str.casefold)
        return {'version':DEPARTMENT_MASTER_VERSION,'record_count':len(rows),'confirmed_count':sum(1 for r in rows if r['mapping_status']=='CONFIRMED'),'departments':departments,'items':[dict(r) for r in rows],'unmapped_label':'Unmapped','matching_key':['plant_code','storage_location_code'],'supply_pr_prefixes':['160','084']}


@app.get('/api/department-mapping')
def get_department_mapping():
    with db() as c:
        payload=load_department_mapping(c)
        rows=c.execute("SELECT DISTINCT plant,storage_location_code,storage_location FROM pending_tasks WHERE plant IN (?,?,?,?,?,?,?) AND (pr_number LIKE '160%' OR pr_number LIKE '084%') AND storage_location IS NOT NULL AND TRIM(storage_location)<>'' AND storage_location<>'-' ORDER BY plant,storage_location COLLATE NOCASE", tuple(SUPPLY_PLANT_MASTER.keys())).fetchall()
        items=[{'plant_code':str(r['plant'] or '').strip(),'storage_location_code':str(r['storage_location_code'] or '').strip(),'storage_location':str(r['storage_location']).strip(),'department':department_for_storage(r['storage_location_code'],r['plant'],c)} for r in rows]
        departments=sorted({x['department'] for x in items if x['department']!='Unmapped'},key=str.casefold)
        return {'items':items,'departments':departments,'unmapped_label':'Unmapped'}

@app.post('/api/department-mapping')
async def save_department_mapping(request: Request):
    require_super_admin()
    payload=await request.json()
    assignments={}
    for storage,department in (payload.get('assignments') or {}).items():
        key=normalize_storage_location(storage); dept=str(department or '').strip()
        if key and dept and dept.casefold()!='unmapped / other': assignments[key]=dept
    unmapped=sorted({normalize_storage_location(x) for x in (payload.get('unmapped') or []) if normalize_storage_location(x)})
    stored={'assignments':assignments,'unmapped':unmapped}
    with db() as c:
        oldrow=c.execute("SELECT config_value FROM dashboard_config WHERE config_key='department_mapping'").fetchone()
        oldcfg=json.loads(oldrow[0]) if oldrow else None
        c.execute("INSERT INTO dashboard_config(config_key,config_value) VALUES('department_mapping',?) ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value",(json.dumps(stored),))
        revision=bump_config_revision(c,'department_mapping_updated',oldcfg,stored)
        c.commit()
        load_department_mapping(c)
    return {'saved':True,'config_revision':revision,'assignment_count':len(assignments),'unmapped_count':len(unmapped)}

@app.get('/api/department-options')
def department_options(scope:str='focus',pr_prefix:str='supply'):
    """Return Department -> Storage Location choices across ALL retained historical Supply snapshots.

    This is a discovery list for the Movement Tracker, so it deliberately does not
    depend on whether a department has an active PR in the latest report or whether
    it is part of the creator cohort. The movement result itself is still constrained
    by the selected comparison dates and filters.
    """
    with db() as c:
        where=["p.storage_location IS NOT NULL", "TRIM(p.storage_location)<>''", "p.storage_location<>'-'", "COALESCE(p.pr_number,'')<>''"]
        args=[]
        auth_user = _AUTH_USER.get()
        if auth_user and auth_user.get('role') == 'USER_DEPARTMENT':
            add_filter(where,args,'|'.join((_AUTH_USER.get() or {}).get('storage_locations') or []),'storage_location','p.')
        add_pr_prefix(where,args,pr_prefix,'p.')
        # Keep the company's configured default business boundary, but union every
        # retained report date so departments absent from today's WIP are still selectable.
        cfg=ensure_settings(c)
        businesses=cfg.get('business') or ['JSW Steel Ltd.']
        add_filter(where,args,'|'.join(businesses),'business','p.')
        add_filter(where,args,'|'.join(cfg.get('locations') or []),'location','p.')
        add_filter(where,args,'|'.join(cfg.get('plants') or []),'plant','p.')
        sql="SELECT DISTINCT p.storage_location,p.storage_location_code,p.plant FROM pending_tasks p JOIN snapshot_runs s ON s.id=p.snapshot_id WHERE "+' AND '.join(where)+" AND (p.pr_number LIKE '160%' OR p.pr_number LIKE '084%') ORDER BY p.storage_location COLLATE NOCASE"
        locations=[(r['storage_location'],r['storage_location_code'],r['plant']) for r in c.execute(sql,args)]
        grouped={}
        for value,storage_code,plant_code in locations:
            dept=department_for_storage(storage_code,plant_code,c)
            grouped.setdefault(dept,[]).append(value)
    return {'departments':[{'label':dept,'storage_locations':sorted(set(locs),key=str.casefold)}
                           for dept,locs in sorted(grouped.items(),key=lambda x:x[0].casefold())],
            'history_scope':'all_retained_supply_snapshots','storage_location_count':len(locations)}


@app.get('/api/summary')
def summary(business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',pr_prefix:str='supply',scope:str='focus'):
    """
    Dashboard headline KPIs and distributions use the complete selected procurement cohort.
    PR Creator is intentionally ignored here; it is reserved for PR Search and
    creator-specific views. Task bottlenecks are explicitly task-row counts.
    """
    with db() as c:
        _ensure_supply_admin_tables(c)
        s=latest(c); sid=s['id']
        where=['snapshot_id=?',_supply_creator_exclusion_sql()]; args=[sid]; where.append('1=1'+scope_sql(scope))
        _append_department_pair_scope(where,args,'')
        for v,col in [(business,'business'),(plant,'plant'),(location,'location'),
                      (sourcing,'sourcing'),(step,'step_name'),(tat,'tat_status'),
                      (task_owner,'task_owner'),(storage_location,'storage_location')]:
            add_filter(where,args,v,col)
        cfg=ensure_settings(c)
        auth_user = _AUTH_USER.get()
        # PR Creator is a PR Search / creator-analysis filter only. The main
        # dashboard KPI population always represents the complete Supply cohort.
        add_pr_prefix(where,args,pr_prefix)
        if vertical:
            where.append(vertical_sql()+' IN ('+','.join(['?']*len(vals(vertical)))+')')
            args.extend(vals(vertical))
        w=' AND '.join(where)

        # PO existence is a PR-level fact. Do not filter PO rows by workflow stage,
        # task owner, TAT or exact creator spelling; reconcile against the selected
        # pending PR population instead.
        po_where=['snapshot_id=?',_supply_creator_exclusion_sql('po_records.')]; po_args=[sid]; po_where.append('1=1'+scope_sql(scope))
        _append_department_pair_scope(po_where,po_args,'po_records.',po_table=True)
        # PO existence is checked by PR number within the company/prefix scope.
        # Do not require the PO row's plant/location to match the pending row:
        # PR identity is the reconciliation key.
        add_filter(po_where,po_args,business,'business')
        add_pr_prefix(po_where,po_args,pr_prefix)
        po_ids={r[0] for r in c.execute(
            'SELECT DISTINCT pr_number FROM po_records WHERE '+' AND '.join(po_where),po_args
        ) if r[0]}

        # Separately calculate PO-created PRs for the selected creator / plant /
        # location cohort, including PRs no longer present in Pending Cases.
        po_cohort_where=['snapshot_id=?',_supply_creator_exclusion_sql('o.')]; po_cohort_args=[sid]
        po_cohort_where.append('1=1'+scope_sql(scope))
        _append_department_pair_scope(po_cohort_where,po_cohort_args,'o.',po_table=True)
        for v,col in [(business,'business'),(plant,'plant'),(location,'location')]:
            add_filter(po_cohort_where,po_cohort_args,v,col)
        add_pr_prefix(po_cohort_where,po_cohort_args,pr_prefix)
        if sourcing:
            add_filter(po_cohort_where,po_cohort_args,sourcing,'sourcing')
        if vertical:
            vmap={'GBS':'GBS','LB':'Location Buyer','CPT':'CPC'}
            source_values=[vmap[x] for x in vals(vertical) if x in vmap]
            if source_values:
                add_filter(po_cohort_where,po_cohort_args,'|'.join(source_values),'sourcing')
        # Keep the source procurement classification with each PO-created PR.
        # The dashboard verticals are CPT / GBS / LB, while Ariba's PO sheet
        # records the corresponding sourcing values as CPC / GBS / Location Buyer.
        # Counting PO-created PRs by these source values fixes the former hardcoded
        # zero in the vertical workload chart without inferring a vertical from
        # the PR creator or task owner.
        po_rows_for_vertical=c.execute(
            'SELECT DISTINCT o.pr_number,o.sourcing FROM po_records o WHERE '+' AND '.join(po_cohort_where),po_cohort_args
        ).fetchall()
        # Cumulative PO-created KPI: include every retained Ariba report snapshot,
        # while keeping the conversion-rate cohort above tied to the latest snapshot.
        # PRs repeated in multiple daily reports are counted once by PR number.
        po_history_where=[_supply_creator_exclusion_sql('o.'),'1=1'+scope_sql(scope,'o')]
        po_history_args=[]
        _append_department_pair_scope(po_history_where,po_history_args,'o.',po_table=True)
        for v,col in [(business,'business'),(plant,'plant'),(location,'location')]:
            add_filter(po_history_where,po_history_args,v,col,'o.')
        add_pr_prefix(po_history_where,po_history_args,pr_prefix,'o.')
        if sourcing:
            add_filter(po_history_where,po_history_args,sourcing,'sourcing','o.')
        if vertical:
            vmap={'GBS':'GBS','LB':'Location Buyer','CPT':'CPC'}
            source_values=[vmap[x] for x in vals(vertical) if x in vmap]
            if source_values:
                add_filter(po_history_where,po_history_args,'|'.join(source_values),'sourcing','o.')
        po_history_rows=c.execute(
            'SELECT DISTINCT o.pr_number FROM po_records o WHERE '+' AND '.join(po_history_where),
            po_history_args
        ).fetchall()
        po_created_all_ids={str(r['pr_number']).strip() for r in po_history_rows if r['pr_number']}
        # Resolve the selected storage-location scope before applying it to the
        # cumulative historical PO population. Previously this was initialized
        # below this block, causing UnboundLocalError on /api/summary.
        selected_storage=vals(storage_location)
        if auth_user and auth_user.get('role') == 'USER_DEPARTMENT':
            selected_storage=sorted(set(selected_storage) & set((_AUTH_USER.get() or {}).get('storage_locations') or [])) if selected_storage else list((_AUTH_USER.get() or {}).get('storage_locations') or [])
        if selected_storage and po_created_all_ids:
            hist_marks=','.join(['?']*len(po_created_all_ids))
            hist_storage_rows=c.execute(f"""
                SELECT p.pr_number,p.storage_location,s.report_date,p.task_start_date,p.id
                FROM pending_tasks p JOIN snapshot_runs s ON s.id=p.snapshot_id
                WHERE p.pr_number IN ({hist_marks})
                  AND p.storage_location IS NOT NULL AND TRIM(p.storage_location)<>''
                  AND p.storage_location<>'-'
                ORDER BY s.report_date DESC,s.id DESC,p.task_start_date DESC,p.id DESC
            """,list(po_created_all_ids)).fetchall()
            latest_history_storage={}
            for rr in hist_storage_rows:
                latest_history_storage.setdefault(str(rr['pr_number']),str(rr['storage_location']).strip())
            selected_norm={normalize_storage_location(x) for x in selected_storage}
            po_created_all_ids={pr for pr in po_created_all_ids
                                if normalize_storage_location(latest_history_storage.get(pr,'')) in selected_norm}
        po_created_ids={str(r['pr_number']) for r in po_rows_for_vertical if r['pr_number']}
        source_to_vertical={'CPC':'CPT','GBS':'GBS','LOCATION BUYER':'LB'}
        po_created_vertical_ids={v:set() for v in ('CPT','GBS','LB')}
        for row in po_rows_for_vertical:
            pr=str(row['pr_number'] or '').strip()
            source=str(row['sourcing'] or '').strip().upper()
            vertical_name=source_to_vertical.get(source)
            if pr and vertical_name:
                po_created_vertical_ids[vertical_name].add(pr)
        # Department selection also applies to PO-created PRs. PO Analysis has no
        # Storage Location column, so resolve each PR to its latest known source
        # storage location across retained Pending Cases snapshots. This preserves
        # completed PRs that have disappeared from the latest pending report.
        if selected_storage and po_created_ids:
            marks=','.join(['?']*len(po_created_ids))
            history_rows=c.execute(f"""
                SELECT p.pr_number,p.storage_location,s.report_date,p.task_start_date,p.id
                FROM pending_tasks p JOIN snapshot_runs s ON s.id=p.snapshot_id
                WHERE p.pr_number IN ({marks})
                  AND p.storage_location IS NOT NULL AND TRIM(p.storage_location)<>''
                  AND p.storage_location<>'-'
                ORDER BY s.report_date DESC,s.id DESC,p.task_start_date DESC,p.id DESC
            """,list(po_created_ids)).fetchall()
            latest_storage={}
            for rr in history_rows:
                latest_storage.setdefault(str(rr['pr_number']),str(rr['storage_location']).strip())
            selected_norm={normalize_storage_location(x) for x in selected_storage}
            po_created_ids={pr for pr in po_created_ids
                            if normalize_storage_location(latest_storage.get(str(pr),'')) in selected_norm}
            for vertical_name in po_created_vertical_ids:
                po_created_vertical_ids[vertical_name].intersection_update(po_created_ids)

        raw_rows=[dict(r) for r in c.execute(f"SELECT * FROM pending_tasks WHERE {w} AND (LOWER(TRIM(COALESCE(step_name,''))) NOT LIKE '1.a verify pr details%' AND LOWER(TRIM(COALESCE(step_name,'')))<>'1a. verify pr details')",args)]
        # Distinct PR cohort before PO reconciliation; then remove any PR with a PO.
        raw_prs={r['pr_number'] for r in raw_rows if r.get('pr_number')}
        pending_ids=raw_prs-po_ids
        pending_rows=[r for r in raw_rows if r.get('pr_number') in pending_ids]
        pending=len(pending_ids)

        # Select one latest task row per PR for PR-level dimensions. All active
        # task rows remain available for the bottleneck chart and PR detail.
        latest_by_pr={}
        for r in pending_rows:
            key=r['pr_number']
            rank=(str(r.get('task_start_date') or ''),str(r.get('begin_date') or ''),int(r.get('id') or 0))
            if key not in latest_by_pr or rank>latest_by_pr[key][0]:
                latest_by_pr[key]=(rank,r)
        current_rows=[v[1] for v in latest_by_pr.values()]

        # NA / Unmapped workload: include 1.A Verify PR Details explicitly,
        # plus latest active workflow stages that do not have an approved SLA.
        # This population is separate from the standard pending KPI by design.
        all_rows=[dict(r) for r in c.execute(f"SELECT * FROM pending_tasks WHERE {w}",args)]
        all_prs={r['pr_number'] for r in all_rows if r.get('pr_number')} - po_ids
        all_latest={}
        for r in all_rows:
            pr=r.get('pr_number')
            if not pr or pr not in all_prs: continue
            rank=(str(r.get('task_start_date') or ''),str(r.get('begin_date') or ''),int(r.get('id') or 0))
            if pr not in all_latest or rank>all_latest[pr][0]: all_latest[pr]=(rank,r)
        import re as _re
        tat_sla_days = {'B': 2, 'D': 14, 'G': 5, 'I': 2, 'L': 8, 'N': 5, 'Q': 2}
        na_latest=[]
        for _,r in all_latest.values():
            stage=str(r.get('step_name') or '').strip()
            match_1a=_re.match(r'^(\d+)\s*\.\s*([A-Z])',stage,_re.I)
            match=_re.match(r'^([A-Z0-9]+)\s*[\.)]',stage,_re.I)
            code=(match_1a.group(1)+match_1a.group(2)).upper() if match_1a else (match.group(1).upper() if match else 'OTHER')
            if code=='1A' or code not in tat_sla_days:
                na_latest.append(r)
        na_pr_ids={r['pr_number'] for r in na_latest if r.get('pr_number')}
        na_value_by_pr={}
        for r in na_latest:
            pr=r.get('pr_number')
            if pr: na_value_by_pr[pr]=max(na_value_by_pr.get(pr,0),float(r.get('pr_value') or 0))
        na_unmapped_value=sum(na_value_by_pr.values())

        # Task-wise SLA guide. Limits are the agreed JSW working thresholds;
        # count each PR once against its latest active task row. Unknown stages
        # remain explicitly unconfigured rather than receiving an invented limit.
        tat_sla_breakdown = {}
        for row in current_rows:
            stage = str(row.get('step_name') or '').strip()
            match = _re.match(r'^([A-Z0-9]+)\s*[\.\)]', stage, _re.I)
            code = match.group(1).upper() if match else 'OTHER'
            days = tat_sla_days.get(code)
            item = tat_sla_breakdown.setdefault(code, {'code': code, 'stage': stage, 'allowed_days': days, 'total': 0, 'out': 0, 'within': 0, 'unconfigured': 0})
            item['total'] += 1
            if days is None:
                item['unconfigured'] += 1
            elif int(row.get('tat_days') or 0) > days:
                item['out'] += 1
            else:
                item['within'] += 1
        tat_sla_breakdown = sorted(tat_sla_breakdown.values(), key=lambda x: (x['allowed_days'] is None, -(x['out'] + x['within']), x['code']))

        # Corrected once-per-PR value aggregation (single pass for large daily reports).
        value_by_pr={}
        for row in pending_rows:
            pr=row.get('pr_number')
            if pr:
                value_by_pr[pr]=max(value_by_pr.get(pr,0),float(row.get('pr_value') or 0))
        value=sum(value_by_pr.get(pr,0) for pr in pending_ids)

        # Reconcile the Dashboard TAT KPI to the exact same distinct-PR
        # population used by Ongoing PRs (pending_ids). A PR is Out of TAT if
        # any of its active task rows is marked Out of TAT. Every other pending
        # PR is grouped into Within TAT for this two-bucket KPI, including
        # TAT Will Cross Tomorrow and rows without a supplied TAT status/SLA.
        # NA / Unmapped remains a separate informational drill-down and may
        # overlap Within TAT; it is not an additional mutually-exclusive bucket.
        status_by_pr={}
        for r in pending_rows:
            status_by_pr.setdefault(r['pr_number'],set()).add((r.get('tat_status') or '').strip())
        outtat=sum(1 for statuses in status_by_pr.values() if 'Out of TAT' in statuses)
        tomorrow=sum(1 for statuses in status_by_pr.values() if 'TAT Will Cross Tomorrow' in statuses and 'Out of TAT' not in statuses)
        tat_unclassified=sum(1 for statuses in status_by_pr.values() if not (('Out of TAT' in statuses) or ('Within TAT' in statuses) or ('TAT Will Cross Tomorrow' in statuses)))
        # Derive the remainder, rather than summing source status labels, so
        # Out of TAT + Within TAT always equals the Ongoing PR count exactly.
        within=max(0, pending-len([pr for pr, statuses in status_by_pr.items() if 'Out of TAT' in statuses]))
        tat_distribution=[
            {'label':'Out of TAT','value':outtat},
            {'label':'Within TAT','value':within}
        ]

        # Multi-stage is a distinct-PR count inside the pending-only population.
        stages_per_pr={}
        for r in pending_rows:
            stages_per_pr.setdefault(r['pr_number'],set()).add(r.get('step_name') or '')
        multi_stage=sum(1 for v in stages_per_pr.values() if len(v)>1)

        # One PR is assigned to exactly one current stage: the latest active task
        # row selected above. This makes the workflow-stage distribution reconcile
        # to Pending PRs instead of double-counting PRs with multiple source rows.
        stage_prs={}
        for r in current_rows:
            label=(r.get('step_name') or '').strip() or '#N/A / Missing stage'
            vert=step_vertical(label)
            stage_prs.setdefault((label,vert),0)
            stage_prs[(label,vert)]+=1
        stages=[{'label':k[0],'vertical':k[1],'value':v}
                for k,v in sorted(stage_prs.items(),key=lambda x:(-x[1],x[0][0]))]

        # Assign each pending PR once to its latest active stage's approved vertical.
        vertical_counts={'GBS':0,'LB':0,'CPT':0}
        unmapped_pending=0
        for r in current_rows:
            v=step_vertical(r.get('step_name') or '')
            if v in vertical_counts: vertical_counts[v]+=1
            else: unmapped_pending+=1
        verticals=[{'label':v,'value':vertical_counts[v]} for v in ('CPT','GBS','LB')]
        vertical_workload=[{'vertical':v,'pending_prs':vertical_counts[v],
                            'po_created_prs':len(po_created_vertical_ids[v]),
                            'po_pending_prs':vertical_counts[v]}
                           for v in ('CPT','GBS','LB')]

        # Overall creator distribution, counted once per pending PR. Priyanka's
        # documented '-' source-name exception is attributed using the matching
        # current task owner, while the underlying source value remains unchanged.
        creator_counts={}
        def valid_creator(value):
            value=str(value or '').strip()
            return value if value and value.casefold() not in {'-','na','n/a','none','null','nan','not specified','not available'} else ''
        # Resolve PR creator as a PR-level attribute. Prefer the latest snapshot,
        # but fall back to retained historical task/PO rows when today's export
        # has a blank creator cell. This matches the PR Search attribution logic.
        creator_history_by_pr={}
        missing_creator_prs=list(dict.fromkeys(str(r.get('pr_number') or '') for r in current_rows if not valid_creator(r.get('pr_creator_name'))))
        if missing_creator_prs:
            c.execute('CREATE TEMP TABLE IF NOT EXISTS creator_lookup_prs (pr_number TEXT PRIMARY KEY)')
            c.execute('DELETE FROM creator_lookup_prs')
            c.executemany('INSERT OR IGNORE INTO creator_lookup_prs(pr_number) VALUES(?)',[(x,) for x in missing_creator_prs if x])
            history_rows=c.execute('''
                SELECT p.pr_number,p.pr_creator_name,p.snapshot_id FROM pending_tasks p
                JOIN creator_lookup_prs q ON q.pr_number=p.pr_number
                UNION ALL
                SELECT o.pr_number,o.pr_creator_name,o.snapshot_id FROM po_records o
                JOIN creator_lookup_prs q ON q.pr_number=o.pr_number
                ORDER BY snapshot_id DESC
            ''').fetchall()
            for rr in history_rows:
                candidate=valid_creator(rr['pr_creator_name'])
                if candidate:
                    creator_history_by_pr.setdefault(str(rr['pr_number']),candidate)
        po_creator_by_pr={}
        for rr in c.execute('''SELECT pr_number,MAX(NULLIF(TRIM(pr_creator_name),'')) creator_name
                               FROM po_records WHERE snapshot_id=? GROUP BY pr_number''',(sid,)):
            candidate=valid_creator(rr['creator_name'])
            if candidate: po_creator_by_pr[str(rr['pr_number'])]=candidate
        pending_creator_by_pr={}
        for rr in pending_rows:
            candidate=valid_creator(rr.get('pr_creator_name'))
            if candidate:
                key=str(rr['pr_number'])
                pending_creator_by_pr[key]=max(candidate,pending_creator_by_pr.get(key,''))
        for r in current_rows:
            pr_key=str(r.get('pr_number') or '')
            creator=valid_creator(r.get('pr_creator_name'))
            if not creator:
                creator_id=str(r.get('pr_creator') or '').strip()
                if creator_id=='01095091':
                    creator='Sagar Gupta'
                elif creator_id=='01092322' or 'priyanka k' in str(r.get('task_owner') or '').casefold():
                    creator='Priyanka K Yengandalwar'
            if not creator:
                creator=(pending_creator_by_pr.get(pr_key,'') or po_creator_by_pr.get(pr_key,'') or creator_history_by_pr.get(pr_key,''))
            if creator.lower().startswith('pooja') and 'patil' in creator.lower():
                creator='Pooja Patil'
            if not creator: creator='Not specified'
            creator_counts[creator]=creator_counts.get(creator,0)+1
        creator_prs=[{'label':k,'value':v} for k,v in sorted(creator_counts.items(),key=lambda x:(-x[1],x[0].casefold()))]

        # PR-level breakdowns use the same latest-row-per-PR population.
        def group_current(field, fallback='Unspecified'):
            counts={}
            for r in current_rows:
                label=str(r.get(field) or '').strip() or fallback
                counts[label]=counts.get(label,0)+1
            return [{'label':k,'value':v} for k,v in sorted(counts.items(),key=lambda x:(-x[1],x[0]))]
        # Present pending PRs by readable site, with a distinct-PR breakdown
        # for each plant code underneath the site.
        code_fallbacks = {'1007': 'Dolvi', '1020': 'Salav', '1810': 'Salav', '1811': 'Salav', '1029': 'Anjar Gujrat'}
        site_sets = {}
        code_sets = {}
        for row in current_rows:
            raw_location = str(row.get('location') or '').strip()
            raw_plant = str(row.get('plant') or '').strip()
            loc_norm = raw_location.casefold()
            if 'dolvi' in loc_norm:
                site_key = 'Dolvi'
            elif 'salav' in loc_norm:
                site_key = 'Salav'
            elif 'anjar' in loc_norm or 'gujarat anjar' in loc_norm:
                site_key = 'Anjar Gujrat'
            elif raw_location:
                site_key = raw_location
            else:
                site_key = code_fallbacks.get(raw_plant, f'Plant {raw_plant}' if raw_plant else 'Location not specified')

            pr = str(row.get('pr_number') or '').strip()
            if not pr:
                continue
            site_sets.setdefault(site_key, set()).add(pr)
            if raw_plant:
                code_sets.setdefault((site_key, raw_plant), set()).add(pr)

        plants = []
        for site_name, prs in sorted(site_sets.items(), key=lambda item: (-len(item[1]), item[0].casefold())):
            children = [
                {'label': code, 'value': len(code_prs)}
                for (parent, code), code_prs in code_sets.items()
                if parent == site_name
            ]
            children.sort(key=lambda item: item['label'])
            plants.append({
                'label': site_name,
                'value': len(prs),
                'children': children
            })
        plants = plants[:15]
        storage_prs=group_current('storage_location')
        # Consolidated department counts: count each PR once within a parent
        # department even if multiple active task rows/storage locations exist.
        dept_prs={}
        for r in current_rows:
            pr_number=str(r.get('pr_number') or '').strip()
            if not (pr_number.startswith('160') or pr_number.startswith('084')):
                continue
            sloc=str(r.get('storage_location') or '').strip()
            dept=department_for_storage(r.get('storage_location_code'), r.get('plant'), c)
            dept_prs.setdefault(dept, {'prs':set(), 'locations':set()})
            dept_prs[dept]['prs'].add(str(r.get('pr_number') or ''))
            dept_prs[dept]['locations'].add(sloc)
        department_prs=[{'label':dept,'value':len(v['prs']),
                         'storage_locations':sorted(v['locations'],key=lambda x:x.casefold())}
                        for dept,v in sorted(dept_prs.items(),key=lambda x:(-len(x[1]['prs']),x[0].casefold()))]
        sources=group_current('sourcing')
        procurement_counts={}
        for pr in pending_ids:
            pv=procurement_vertical(pr)
            procurement_counts[pv]=procurement_counts.get(pv,0)+1
        procurement_verticals=[{'label':v,'value':procurement_counts.get(v,0)}
                               for v in ('Supply','Service','Capex','Other / Unclassified')]

        owner_counts={}
        owner_tats={}
        for r in pending_rows:
            owner=(r.get('task_owner') or '').strip() or 'Unassigned'
            owner_counts.setdefault(owner,set()).add(r['pr_number'])
            owner_tats.setdefault(owner,[]).append(int(r.get('tat_days') or 0))
        owners=[{'label':k,'value':len(v),'max_tat':max(owner_tats.get(k) or [0])}
                for k,v in sorted(owner_counts.items(),key=lambda x:(-len(x[1]),x[0]))[:15]]
        oldest=[]
        for r in sorted(current_rows,key=lambda x:int(x.get('tat_days') or 0),reverse=True)[:15]:
            oldest.append({k:r.get(k) for k in ('pr_number','tat_days','total_days','pr_value','plant','sourcing','step_name','task_owner','pr_creator_name')})
        po=len(po_created_ids)
        return {
            'report_date':s['report_date'],'pending_prs':pending,'pending_value':value,
            'po_prs':po,'po_created_all_history':len(po_created_all_ids),'pending_tasks':len(pending_rows),'multi_stage_prs':multi_stage,
            'tat_unclassified_prs':tat_unclassified,'na_unmapped_prs':len(na_pr_ids),'na_unmapped_value':na_unmapped_value,'po_created_prs':po,'po_pending_prs':pending,
            'vertical_workload':vertical_workload,'unmapped_pending_prs':unmapped_pending,'creator_prs':creator_prs,'out_of_tat_tasks':outtat,
            'within_tat_tasks':within,'will_cross_tomorrow':tomorrow,
            'exception_tasks':sum(1 for r in pending_rows if step_vertical(r.get('step_name') or '') not in ('GBS','LB','CPT')),
            'stage_tasks':stages,'vertical_tasks':verticals,'procurement_verticals':procurement_verticals,
            'plant_prs':plants,'storage_prs':storage_prs,'department_prs':department_prs,'sourcing_prs':sources,
            'tat_distribution':tat_distribution,'tat_sla_breakdown':tat_sla_breakdown,'owner_prs':owners,'oldest_prs':oldest
        }

@app.get('/api/vertical-owners')
def vertical_owners(business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',storage_location:str='',pr_creator:str='',vertical:str='',pr_prefix:str='supply',scope:str='focus'):
    """Classify pending PR workload by the latest active workflow stage.

    When Ariba exports multiple active task-owner rows for the same latest stage,
    retain each owner row rather than selecting an arbitrary last database row.
    A PR contributes once to its vertical total; it may appear under multiple
    owners only when the source report genuinely assigns parallel tasks.
    """
    with db() as c:
        _ensure_supply_admin_tables(c)
        sn=latest(c); sid=sn['id']; cfg=ensure_settings(c)
        where=['snapshot_id=?',_supply_creator_exclusion_sql(),"COALESCE(pr_number,'')<>''","(LOWER(TRIM(COALESCE(step_name,''))) NOT LIKE '1.a verify pr details%' AND LOWER(TRIM(COALESCE(step_name,'')))<>'1a. verify pr details')"]; args=[sid]
        where.append('1=1'+scope_sql(scope))
        # USER_DEPARTMENT sees only PRs belonging to its approved plant +
        # storage-location department pairs. Apply this before aggregating
        # owner counts so both totals and owner rows are department-safe.
        _append_department_pair_scope(where,args,'')
        for value,col in [(business,'business'),(plant,'plant'),(location,'location'),
                          (sourcing,'sourcing'),(step,'step_name'),(tat,'tat_status'),
                          (task_owner,'task_owner'),(storage_location,'storage_location')]:
            add_filter(where,args,value,col)
        add_pr_prefix(where,args,pr_prefix)
        if vertical:
            where.append(vertical_sql()+' IN ('+','.join('?' for _ in vals(vertical))+')')
            args.extend(vals(vertical))
        po_where=['snapshot_id=?',_supply_creator_exclusion_sql('po_records.'),'1=1'+scope_sql(scope)]; po_args=[sid]
        _append_department_pair_scope(po_where,po_args,'po_records.',po_table=True)
        add_filter(po_where,po_args,business,'business')
        add_pr_prefix(po_where,po_args,pr_prefix)
        po_ids={r[0] for r in c.execute('SELECT DISTINCT pr_number FROM po_records WHERE '+' AND '.join(po_where),po_args) if r[0]}
        task_rows=[dict(r) for r in c.execute(f'SELECT * FROM pending_tasks WHERE {" AND ".join(where)}',args)]
        pending_ids={r['pr_number'] for r in task_rows if r.get('pr_number')} - po_ids
        task_rows=[r for r in task_rows if r.get('pr_number') in pending_ids]

        # Keep every task row tied at the latest task-start/begin date for a PR.
        # This avoids arbitrary owner assignment when Ariba has parallel tasks.
        latest_rank={}
        for r in task_rows:
            pr=r['pr_number']
            rank=(str(r.get('task_start_date') or ''),str(r.get('begin_date') or ''))
            if pr not in latest_rank or rank>latest_rank[pr]:
                latest_rank[pr]=rank
        current=[r for r in task_rows if (str(r.get('task_start_date') or ''),str(r.get('begin_date') or ''))==latest_rank.get(r['pr_number'])]

        result={v:[] for v in ('CPT','GBS','LB','Unmapped / Review')}
        groups={}
        vertical_prs={v:set() for v in result}
        for r in current:
            v=step_vertical(r.get('step_name') or '')
            if v not in ('CPT','GBS','LB'): v='Unmapped / Review'
            vertical_prs[v].add(r['pr_number'])
            raw_owner=(r.get('task_owner') or '').strip()
            low=raw_owner.casefold()
            if low in ('unclassified','unassigned','not classified'):
                owner='Unclassified by Ariba source'
                owner_filter_value='Unclassified'
            elif not raw_owner or low in ('-','na','n/a','none','null'):
                owner='Task owner not specified in source'
                owner_filter_value='Unassigned'
            else:
                owner=raw_owner
                owner_filter_value=raw_owner
            groups.setdefault((v,owner,owner_filter_value),{})[r['pr_number']]=max(
                groups.setdefault((v,owner,owner_filter_value),{}).get(r['pr_number'],0),
                float(r.get('tat_days') or 0)
            )
        for (v,owner,owner_filter_value),prs in groups.items():
            tats=list(prs.values())
            result[v].append({'owner':owner,'owner_filter_value':owner_filter_value,'prs':len(prs),
                              'avg_tat':round(sum(tats)/len(tats),1) if tats else 0,
                              'max_tat':max(tats or [0])})
        for v in result:
            result[v].sort(key=lambda x:(-x['prs'],x['owner'].lower()))
        totals={v:len(vertical_prs[v]) for v in result}
        return {'report_date':sn['report_date'],'verticals':result,
                'vertical_totals':totals,'pending_prs':len(pending_ids)}


@app.get('/api/unmapped-prs')
def unmapped_prs(business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',pr_prefix:str='supply',scope:str='focus'):
    """List current pending PRs whose latest stage is 1.A or has no configured SLA."""
    with db() as c:
        _ensure_supply_admin_tables(c)
        sn=latest(c); sid=sn['id']; cfg=ensure_settings(c)
        where=['snapshot_id=?',_supply_creator_exclusion_sql(),"COALESCE(pr_number,'')<>''",'1=1'+scope_sql(scope)]; args=[sid]
        _append_department_pair_scope(where,args,'')
        for value,col in [(business,'business'),(plant,'plant'),(location,'location'),(sourcing,'sourcing'),(step,'step_name'),(tat,'tat_status'),(task_owner,'task_owner'),(storage_location,'storage_location')]: add_filter(where,args,value,col)
        # Creator selection is not a dashboard-wide population filter.
        add_pr_prefix(where,args,pr_prefix)
        if vertical:
            vv=vals(vertical); where.append(vertical_sql()+' IN ('+','.join('?' for _ in vv)+')'); args.extend(vv)
        rows=[dict(r) for r in c.execute('SELECT * FROM pending_tasks WHERE '+' AND '.join(where),args)]
        po_where=['snapshot_id=?',_supply_creator_exclusion_sql('po_records.'),'1=1'+scope_sql(scope)]; po_args=[sid]
        _append_department_pair_scope(po_where,po_args,'po_records.',po_table=True)
        add_filter(po_where,po_args,business,'business'); add_pr_prefix(po_where,po_args,pr_prefix)
        po_ids={r[0] for r in c.execute('SELECT DISTINCT pr_number FROM po_records WHERE '+' AND '.join(po_where),po_args) if r[0]}
        latest_rows={}
        for r in rows:
            pr=r.get('pr_number')
            if not pr or pr in po_ids: continue
            rank=(str(r.get('task_start_date') or ''),str(r.get('begin_date') or ''),int(r.get('id') or 0))
            if pr not in latest_rows or rank>latest_rows[pr][0]: latest_rows[pr]=(rank,r)
        import re as _re
        sla={'B','D','G','I','L','N','Q'}; out=[]
        for _,r in latest_rows.values():
            stage=str(r.get('step_name') or '').strip(); m1a=_re.match(r'^(\d+)\s*\.\s*([A-Z])',stage,_re.I); m=_re.match(r'^([A-Z0-9]+)\s*[\.)]',stage,_re.I); code=(m1a.group(1)+m1a.group(2)).upper() if m1a else (m.group(1).upper() if m else 'OTHER')
            if code=='1A' or code not in sla:
                out.append({k:r.get(k) for k in ('pr_number','pr_creator_name','step_name','task_owner','task_start_date','tat_status','tat_days','pr_value','plant','business','location','storage_location','sourcing','state')})
        out.sort(key=lambda x:(str(x.get('step_name') or ''),-int(x.get('tat_days') or 0),str(x.get('pr_number') or '')))
        return {'report_date':sn['report_date'],'total':len(out),'items':out}


@app.get('/api/unmapped-prs.xlsx')
def unmapped_prs_xlsx(business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',pr_prefix:str='supply',scope:str='focus'):
    user = _AUTH_USER.get() or {}
    if user.get('role') not in ('SUPER_ADMIN','ALL_DEPARTMENT'):
        raise HTTPException(403,'NA / Unmapped PR Excel export is available only to Super Admin and All Department users.')
    result = unmapped_prs(business,plant,location,sourcing,step,tat,task_owner,pr_creator,storage_location,vertical,pr_prefix,scope)
    headers=['PR Number','PR Creator','Workflow Task','Task Owner','Department / Storage Location','Plant','Business','Task Start Date','TAT Days','TAT Status','PR Value']
    keys=['pr_number','pr_creator_name','step_name','task_owner','storage_location','plant','business','task_start_date','tat_days','tat_status','pr_value']
    wb=Workbook(); ws=wb.active; ws.title='NA Unmapped Pending PRs'
    ws.append(['JSW STEEL | NA / UNMAPPED PENDING PRs'])
    ws.append([f"Report date: {result.get('report_date','')} | Distinct PRs: {result.get('total',0)}"])
    ws.append(headers)
    for item in result.get('items',[]): ws.append([_excel_safe(item.get(k,'')) for k in keys])
    navy='062B57'; blue='1769AA'; white='FFFFFF'
    for cell in ws[1]: cell.font=Font(bold=True,size=14,color=white); cell.fill=PatternFill('solid',fgColor=navy)
    ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=len(headers))
    for cell in ws[3]: cell.font=Font(bold=True,color=white); cell.fill=PatternFill('solid',fgColor=blue); cell.alignment=Alignment(horizontal='center',wrap_text=True)
    ws.freeze_panes='A4'; ws.auto_filter.ref=f'A3:K{ws.max_row}'
    for i,w in enumerate([18,26,38,25,30,12,22,18,12,16,18],1): ws.column_dimensions[get_column_letter(i)].width=w
    payload=io.BytesIO(); wb.save(payload); data=payload.getvalue()
    with zipfile.ZipFile(io.BytesIO(data),'r') as z:
        if z.testzip(): raise HTTPException(500,'Excel export validation failed.')
    return StreamingResponse(iter([data]),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':f'attachment; filename="JSW_NA_Unmapped_Pending_PRs_{result.get("report_date","")}.xlsx"'})


@app.get('/api/records')
def records(q:str='',business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',sort_by:str='tat_desc',limit:int=100,offset:int=0,pr_prefix:str='supply',scope:str='focus'):
    # A typed PR lookup is a source-report search, not a dashboard-scope search.
    # Search BOTH pending task rows and PO analysis rows, irrespective of creator,
    # company, plant, location or procurement-vertical defaults. A PR present in
    # both source sheets is returned once, with PO details attached to its row.
    # Search the latest source snapshot while respecting the same active filter cohort
    # as the dashboard. The Settings creator cohort is therefore applied to typed/text
    # searches too; clearing the creator selector explicitly opts into all creators.
    if q.strip():
        with db() as c:
            sn=latest(c); sid=sn['id']; cfg=ensure_settings(c)
            tokens=[t for t in re.split(r'[\s,;|]+',q.strip()) if t]
            numeric=bool(tokens) and all(t.isdigit() for t in tokens)
            if numeric:
                c.execute('CREATE TEMP TABLE IF NOT EXISTS requested_pr_numbers (pr_number TEXT PRIMARY KEY)')
                c.execute('DELETE FROM requested_pr_numbers')
                c.executemany('INSERT OR IGNORE INTO requested_pr_numbers(pr_number) VALUES(?)', [(str(x),) for x in tokens])
                cond_p='EXISTS (SELECT 1 FROM requested_pr_numbers q WHERE q.pr_number=p.pr_number)'
                cond_o='EXISTS (SELECT 1 FROM requested_pr_numbers q WHERE q.pr_number=o.pr_number)'
                qp=[]; qo=[]
            else:
                pcols=['pr_number','project_id','rfq','pr_creator_name','task_owner','project_owner','storage_location']
                ocols=['pr_number','project_id','rfq','pr_creator_name','po_creator','po_number']
                cond_p='('+' OR '.join([f"COALESCE(p.{col},'') LIKE ?" for col in pcols])+')'
                cond_o='('+' OR '.join([f"COALESCE(o.{col},'') LIKE ?" for col in ocols])+')'
                qp=[f'%{q.strip()}%']*len(pcols); qo=[f'%{q.strip()}%']*len(ocols)
                # Search creator-ID aliases by their configured display names too.
                qlow=q.casefold()
                if 'sagar' in qlow and 'gupta' in qlow:
                    cond_p=cond_p[:-1] + " OR p.pr_creator='01095091')"
                    cond_o=cond_o[:-1] + " OR o.pr_creator='01095091')"
                if 'priyanka' in qlow:
                    cond_p=cond_p[:-1] + " OR p.pr_creator='01092322')"
                    cond_o=cond_o[:-1] + " OR o.pr_creator='01092322')"

            # Build filters independently for Pending Tasks and PO Analysis.
            _ensure_supply_admin_tables(c)
            pw=['p.snapshot_id=?',cond_p,_supply_creator_exclusion_sql('p.'),"(LOWER(TRIM(COALESCE(p.step_name,''))) NOT LIKE '1.a verify pr details%' AND LOWER(TRIM(COALESCE(p.step_name,'')))<>'1a. verify pr details')",'1=1'+scope_sql(scope,'p')]; pa=[sid]+qp
            _append_department_pair_scope(pw,pa,'p.')
            ow=['o.snapshot_id=?',cond_o,_supply_creator_exclusion_sql('o.'),'1=1'+scope_sql(scope,'o')]; oa=[sid]+qo
            _append_department_pair_scope(ow,oa,'o.',po_table=True)
            for value,col in [(business,'business'),(plant,'plant'),(location,'location'),(sourcing,'sourcing'),(step,'step_name'),(tat,'tat_status'),(task_owner,'task_owner'),(storage_location,'storage_location')]:
                add_filter(pw,pa,value,col,'p.')
            add_creator_filter(pw,pa,pr_creator,'p.',cfg)
            add_pr_prefix(pw,pa,pr_prefix,'p.')
            if vertical:
                vv=vals(vertical); pw.append(vertical_sql('p')+' IN ('+','.join(['?']*len(vv))+')'); pa.extend(vv)
            # PO-only rows can honour PR-level attributes; stage/owner filters are
            # not meaningful for a completed PO-only row, matching the existing list logic.
            for value,col in [(business,'business'),(plant,'plant'),(location,'location'),(sourcing,'sourcing')]:
                add_filter(ow,oa,value,col,'o.')
            add_creator_filter(ow,oa,pr_creator,'o.',cfg)
            add_pr_prefix(ow,oa,pr_prefix,'o.')

            pending_sql=f'''SELECT p.pr_number,MAX(p.project_id) project_id,MAX(p.rfq) rfq,MAX(p.business) business,MAX(p.plant) plant,MAX(p.location) location,
                GROUP_CONCAT(DISTINCT p.sourcing) sourcing,GROUP_CONCAT(DISTINCT COALESCE(NULLIF(trim(p.step_name),''),'#N/A / Missing stage')) current_stage,
                GROUP_CONCAT(DISTINCT {vertical_sql('p')}) verticals,GROUP_CONCAT(DISTINCT CASE WHEN LOWER(TRIM(COALESCE(p.task_owner,'')))='unclassified' THEN 'Task owner not classified in source' WHEN TRIM(COALESCE(p.task_owner,''))='' THEN 'Task owner not specified in source' ELSE p.task_owner END) task_owners,
                MAX(p.tat_status) tat_status,MAX(p.tat_days) tat_days,MAX(p.total_days) total_days,
                COALESCE(
                MAX(CASE WHEN TRIM(COALESCE(p.pr_creator_name,'')) NOT IN ('','-') THEN TRIM(p.pr_creator_name)
                         WHEN p.pr_creator='01095091' THEN 'Sagar Gupta'
                         WHEN p.pr_creator='01092322' THEN 'Priyanka K Yengandalwar' END),
                (SELECT MAX(CASE WHEN TRIM(COALESCE(o.pr_creator_name,'')) NOT IN ('','-') THEN TRIM(o.pr_creator_name)
                                 WHEN o.pr_creator='01095091' THEN 'Sagar Gupta'
                                 WHEN o.pr_creator='01092322' THEN 'Priyanka K Yengandalwar' END)
                 FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) pr_creator_name,
                MAX(p.project_owner) project_owner,MAX(p.pr_value) pr_value,
                COALESCE(MAX(NULLIF(p.material_group,'')),(SELECT MAX(NULLIF(o.material_group,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) material_group,
                COALESCE(MAX(NULLIF(p.description,'')),(SELECT MAX(NULLIF(o.description,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) description,
                COALESCE(MAX(NULLIF(p.purchasing_group,'')),(SELECT MAX(NULLIF(o.purchasing_group,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) purchasing_group,
                COALESCE(MAX(NULLIF(p.pac,'')),(SELECT MAX(NULLIF(o.pac,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) pac,
                COALESCE(MAX(NULLIF(p.pr_document_type,'')),(SELECT MAX(NULLIF(o.pr_document_type,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) pr_document_type,
                COUNT(*) task_rows,GROUP_CONCAT(DISTINCT p.storage_location) storage_location,GROUP_CONCAT(DISTINCT p.storage_location_code) storage_location_codes,
                (SELECT GROUP_CONCAT(DISTINCT o.po_number) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number) po_numbers,
                (SELECT MAX(o.po_date) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number) po_date,
                (SELECT GROUP_CONCAT(DISTINCT o.po_creator) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number) po_creators
                FROM pending_tasks p WHERE {' AND '.join(pw)} GROUP BY p.pr_number'''
            rows=[dict(r) for r in c.execute(pending_sql,pa)]
            seen={str(r['pr_number']) for r in rows}
            ow.append('NOT EXISTS(SELECT 1 FROM pending_tasks p WHERE p.snapshot_id=o.snapshot_id AND p.pr_number=o.pr_number)')
            po_sql=f'''SELECT o.pr_number,MAX(o.project_id) project_id,MAX(o.rfq) rfq,MAX(o.business) business,MAX(o.plant) plant,MAX(o.location) location,
                GROUP_CONCAT(DISTINCT o.sourcing) sourcing,'PO generated' current_stage,'' verticals,GROUP_CONCAT(DISTINCT o.po_creator) task_owners,
                'Completed' tat_status,0 tat_days,0 total_days,MAX(CASE WHEN TRIM(COALESCE(o.pr_creator_name,'')) NOT IN ('','-') THEN TRIM(o.pr_creator_name) WHEN o.pr_creator='01095091' THEN 'Sagar Gupta' WHEN o.pr_creator='01092322' THEN 'Priyanka K Yengandalwar' END) pr_creator_name,NULL project_owner,MAX(o.pr_value) pr_value,MAX(o.material_group) material_group,MAX(o.description) description,MAX(o.purchasing_group) purchasing_group,MAX(o.pac) pac,MAX(o.pr_document_type) pr_document_type,0 task_rows,NULL storage_location,
                GROUP_CONCAT(DISTINCT o.po_number) po_numbers,MAX(o.po_date) po_date,GROUP_CONCAT(DISTINCT o.po_creator) po_creators
                FROM po_records o WHERE {' AND '.join(ow)} GROUP BY o.pr_number'''
            po_rows=[dict(r) for r in c.execute(po_sql,oa)]
            rows.extend(r for r in po_rows if str(r['pr_number']) not in seen)
            for row in rows:
                row['procurement_vertical']=procurement_vertical(row.get('pr_number'))
                codes=[x.strip() for x in str(row.get('storage_location_codes') or '').split(',') if x.strip()]
                departments=sorted({department_for_storage(code,row.get('plant'),c) for code in codes if department_for_storage(code,row.get('plant'),c) not in ('','Unmapped','NA')},key=str.casefold)
                row['department']=', '.join(departments) if departments else 'Unmapped'
            if sort_by=='value_desc': rows.sort(key=lambda x:float(x.get('pr_value') or 0),reverse=True)
            elif sort_by=='value_asc': rows.sort(key=lambda x:float(x.get('pr_value') or 0))
            elif sort_by=='pr_asc': rows.sort(key=lambda x:str(x.get('pr_number') or ''))
            elif sort_by=='pr_desc': rows.sort(key=lambda x:str(x.get('pr_number') or ''),reverse=True)
            elif sort_by=='tat_asc': rows.sort(key=lambda x:float(x.get('tat_days') or 0))
            else: rows.sort(key=lambda x:float(x.get('tat_days') or 0),reverse=True)
            total=len(rows); start=max(offset,0); stop=start+min(max(limit,1),500000)
            return {'total':total,'rows':rows[start:stop],'search_mode':'filtered_source_report','report_date':sn['report_date']}
    
    with db() as c:
        _ensure_supply_admin_tables(c)
        s=latest(c); wh=['p.snapshot_id=?',_supply_creator_exclusion_sql('p.'),"(LOWER(TRIM(COALESCE(p.step_name,''))) NOT LIKE '1.a verify pr details%' AND LOWER(TRIM(COALESCE(p.step_name,'')))<>'1a. verify pr details')"]; a=[s['id']]; wh.append('1=1'+scope_sql(scope,'p')); _append_department_pair_scope(wh,a,'p.')
        for v,col in [(business,'business'),(plant,'plant'),(location,'location'),(sourcing,'sourcing'),(step,'step_name'),(tat,'tat_status'),(task_owner,'task_owner'),(storage_location,'storage_location')]: add_filter(wh,a,v,col,'p.')
        add_creator_filter(wh,a,pr_creator,'p.',ensure_settings(c))
        add_pr_prefix(wh,a,pr_prefix,'p.')
        if vertical:
            wh.append(vertical_sql('p')+' IN ('+','.join(['?']*len(vals(vertical)))+')'); a.extend(vals(vertical))
        if q:
            pr_tokens=[t for t in re.split(r'[\s,;|]+',q.strip()) if t]
            if len(pr_tokens)>1 and all(t.isdigit() for t in pr_tokens):
                wh.append('p.pr_number IN ('+','.join(['?']*len(pr_tokens))+')')
                a.extend(pr_tokens)
            else:
                wh.append('(p.pr_number LIKE ? OR p.project_id LIKE ? OR p.rfq LIKE ? OR p.pr_creator_name LIKE ? OR p.task_owner LIKE ? OR p.project_owner LIKE ? OR p.storage_location LIKE ?)')
                a += [f'%{q}%']*7
        where=' AND '.join(wh)
        rows=[dict(r) for r in c.execute(f'''SELECT p.pr_number,MAX(p.project_id) project_id,MAX(p.rfq) rfq,MAX(p.business) business,MAX(p.plant) plant,MAX(p.location) location,
           GROUP_CONCAT(DISTINCT p.sourcing) sourcing,GROUP_CONCAT(DISTINCT COALESCE(NULLIF(trim(p.step_name),''),'#N/A / Missing stage')) current_stage,GROUP_CONCAT(DISTINCT {vertical_sql('p')}) verticals,GROUP_CONCAT(DISTINCT CASE WHEN LOWER(TRIM(COALESCE(p.task_owner,'')))='unclassified' THEN 'Task owner not classified in source' WHEN TRIM(COALESCE(p.task_owner,''))='' THEN 'Task owner not specified in source' ELSE p.task_owner END) task_owners,
           MAX(p.tat_status) tat_status,MAX(p.tat_days) tat_days,MAX(p.total_days) total_days,COALESCE(
           MAX(CASE WHEN TRIM(COALESCE(p.pr_creator_name,'')) NOT IN ('','-') THEN TRIM(p.pr_creator_name)
                    WHEN p.pr_creator='01095091' THEN 'Sagar Gupta'
                    WHEN p.pr_creator='01092322' THEN 'Priyanka K Yengandalwar' END),
           (SELECT MAX(CASE WHEN TRIM(COALESCE(o.pr_creator_name,'')) NOT IN ('','-') THEN TRIM(o.pr_creator_name)
                            WHEN o.pr_creator='01095091' THEN 'Sagar Gupta'
                            WHEN o.pr_creator='01092322' THEN 'Priyanka K Yengandalwar' END)
            FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number),
           (SELECT MAX(CASE WHEN TRIM(COALESCE(h.pr_creator_name,'')) NOT IN ('','-') THEN TRIM(h.pr_creator_name)
                            WHEN h.pr_creator='01095091' THEN 'Sagar Gupta'
                            WHEN h.pr_creator='01092322' THEN 'Priyanka K Yengandalwar' END)
            FROM pending_tasks h WHERE h.pr_number=p.pr_number)) pr_creator_name,MAX(p.project_owner) project_owner,
           MAX(p.pr_value) pr_value,
           COALESCE(MAX(NULLIF(p.material_group,'')),(SELECT MAX(NULLIF(o.material_group,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) material_group,
           COALESCE(MAX(NULLIF(p.description,'')),(SELECT MAX(NULLIF(o.description,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) description,
           COALESCE(MAX(NULLIF(p.purchasing_group,'')),(SELECT MAX(NULLIF(o.purchasing_group,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) purchasing_group,
           COALESCE(MAX(NULLIF(p.pac,'')),(SELECT MAX(NULLIF(o.pac,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) pac,
           COALESCE(MAX(NULLIF(p.pr_document_type,'')),(SELECT MAX(NULLIF(o.pr_document_type,'')) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number)) pr_document_type,
           COUNT(*) task_rows,GROUP_CONCAT(DISTINCT p.storage_location) storage_location,GROUP_CONCAT(DISTINCT p.storage_location_code) storage_location_codes,
           (SELECT GROUP_CONCAT(DISTINCT o.po_number) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number) po_numbers,
           (SELECT MAX(o.po_date) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number) po_date,
           (SELECT GROUP_CONCAT(DISTINCT o.po_creator) FROM po_records o WHERE o.snapshot_id=p.snapshot_id AND o.pr_number=p.pr_number) po_creators
           FROM pending_tasks p WHERE {where} GROUP BY p.pr_number ORDER BY MAX(COALESCE(p.tat_days,0)) DESC''',a)]
        if not any([step,tat,task_owner,storage_location,vertical]):
            pw=['o.snapshot_id=?',_supply_creator_exclusion_sql('o.'),'NOT EXISTS(SELECT 1 FROM pending_tasks p WHERE p.snapshot_id=o.snapshot_id AND p.pr_number=o.pr_number)']; pa=[s['id']]; pw.append('1=1'+scope_sql(scope,'o')); _append_department_pair_scope(pw,pa,'o.',po_table=True)
            for v,col in [(business,'business'),(plant,'plant'),(location,'location'),(sourcing,'sourcing')]: add_filter(pw,pa,v,col,'o.')
            add_creator_filter(pw,pa,pr_creator,'o.',ensure_settings(c))
            add_pr_prefix(pw,pa,pr_prefix,'o.')
            if q:
                pr_tokens=[t for t in re.split(r'[\s,;|]+',q.strip()) if t]
                if len(pr_tokens)>1 and all(t.isdigit() for t in pr_tokens):
                    pw.append('o.pr_number IN ('+','.join(['?']*len(pr_tokens))+')')
                    pa.extend(pr_tokens)
                else:
                    pw.append('(o.pr_number LIKE ? OR o.project_id LIKE ? OR o.rfq LIKE ? OR o.pr_creator_name LIKE ? OR o.po_creator LIKE ?)')
                    pa += [f'%{q}%']*5
            rows += [dict(r) for r in c.execute('''SELECT o.pr_number,MAX(o.project_id) project_id,MAX(o.rfq) rfq,MAX(o.business) business,MAX(o.plant) plant,MAX(o.location) location,
              GROUP_CONCAT(DISTINCT o.sourcing) sourcing,'PO generated' current_stage,MAX(o.po_creator) task_owners,'Completed' tat_status,0 tat_days,0 total_days,
              MAX(CASE WHEN TRIM(COALESCE(o.pr_creator_name,'')) NOT IN ('','-') THEN TRIM(o.pr_creator_name) WHEN o.pr_creator='01095091' THEN 'Sagar Gupta' WHEN o.pr_creator='01092322' THEN 'Priyanka K Yengandalwar' END) pr_creator_name,NULL project_owner,MAX(o.pr_value) pr_value,MAX(o.material_group) material_group,MAX(o.description) description,MAX(o.purchasing_group) purchasing_group,MAX(o.pac) pac,MAX(o.pr_document_type) pr_document_type,0 task_rows,NULL storage_location,
              GROUP_CONCAT(DISTINCT o.po_number) po_numbers,MAX(o.po_date) po_date,GROUP_CONCAT(DISTINCT o.po_creator) po_creators
              FROM po_records o WHERE '''+' AND '.join(pw)+' GROUP BY o.pr_number',pa)]
        
        for row in rows:
            row['procurement_vertical']=procurement_vertical(row.get('pr_number'))
        if sort_by=='value_desc': rows.sort(key=lambda x:float(x.get('pr_value') or 0),reverse=True)
        elif sort_by=='value_asc': rows.sort(key=lambda x:float(x.get('pr_value') or 0))
        elif sort_by=='tat_asc': rows.sort(key=lambda x:float(x.get('tat_days') or 0))
        elif sort_by=='pr_asc': rows.sort(key=lambda x:str(x.get('pr_number') or ''))
        elif sort_by=='pr_desc': rows.sort(key=lambda x:str(x.get('pr_number') or ''),reverse=True)
        else: rows.sort(key=lambda x:float(x.get('tat_days') or 0),reverse=True)
        total=len(rows); start=max(offset,0); stop=start+min(max(limit,1),500000)
        return {'total':total,'rows':rows[start:stop]}

@app.get('/api/pr/{pr_number}')
def pr_detail(pr_number:str):
    """Fetch PR detail with bounded indexed queries (avoid per-snapshot N+1 queries)."""
    with db() as c:
        _ensure_supply_admin_tables(c)
        if not _department_user_can_access_pr(c, pr_number):
            raise HTTPException(404,'PR not found in your assigned department.')
        if _is_supply_creator_excluded(c,pr_number):
            raise HTTPException(404,'PR is excluded from the active Supply cohort by Super Admin.')
        s=latest(c)
        if not s:
            raise HTTPException(404,'No report is available')
        sid=s['id']
        task_where=['snapshot_id=?','pr_number=?']; task_args=[sid,pr_number]
        _append_department_pair_scope(task_where,task_args,'')
        tasks=[dict(r) for r in c.execute(
            'SELECT * FROM pending_tasks WHERE '+' AND '.join(task_where)+' ORDER BY task_start_date,step_name', task_args)]
        po_where=['snapshot_id=?','pr_number=?']; po_args=[sid,pr_number]
        _append_department_pair_scope(po_where,po_args,'',po_table=True)
        pos=[dict(r) for r in c.execute(
            'SELECT * FROM po_records WHERE '+' AND '.join(po_where)+' ORDER BY po_date,po_number',
            po_args)]

        history_by_date={}
        # Two indexed joins replace 2 queries for every retained snapshot.
        history_where=['pt.pr_number=?']; history_args=[pr_number]
        _append_department_pair_scope(history_where,history_args,'pt.')
        task_history=c.execute(
            """SELECT sr.report_date, pt.step_name,pt.sourcing,pt.task_owner,
                      pt.task_start_date,pt.tat_status,pt.tat_days,pt.state,
                      pt.purchasing_group,pt.pac,pt.material_group,pt.description,pt.pr_document_type
               FROM pending_tasks pt
               JOIN snapshot_runs sr ON sr.id=pt.snapshot_id
               WHERE """+' AND '.join(history_where)+""" ORDER BY sr.report_date""",history_args).fetchall()
        po_history_where=['po.pr_number=?']; po_history_args=[pr_number]
        _append_department_pair_scope(po_history_where,po_history_args,'po.',po_table=True)
        po_history=c.execute(
            """SELECT sr.report_date, po.po_number,po.po_date,po.po_creator,
                      po.purchasing_group,po.pac,po.material_group,po.description,po.pr_document_type
               FROM po_records po
               JOIN snapshot_runs sr ON sr.id=po.snapshot_id
               WHERE """+' AND '.join(po_history_where)+""" ORDER BY sr.report_date""",po_history_args).fetchall()
        for row in task_history:
            d=history_by_date.setdefault(row['report_date'],{'report_date':row['report_date'],'tasks':[],'pos':[]})
            d['tasks'].append({k:row[k] for k in ('step_name','sourcing','task_owner','task_start_date','tat_status','tat_days','state','description')})
        for row in po_history:
            d=history_by_date.setdefault(row['report_date'],{'report_date':row['report_date'],'tasks':[],'pos':[]})
            d['pos'].append({k:row[k] for k in ('po_number','po_date','po_creator','description')})
        history=[history_by_date[k] for k in sorted(history_by_date)]
        if not tasks and not pos and not history:
            raise HTTPException(404,'PR not found in available reports')

        creator_names=normset([x.get('pr_creator_name') for x in tasks+pos
            if x.get('pr_creator_name') and str(x.get('pr_creator_name')).strip() not in ('-','')])
        if not creator_names:
            creator_ids={str(x.get('pr_creator') or '').strip() for x in tasks+pos}
            if '01095091' in creator_ids: creator_names=['Sagar Gupta']
            elif '01092322' in creator_ids: creator_names=['Priyanka K Yengandalwar']
        if not creator_names:
            creator_where=['pr_number=?',"TRIM(COALESCE(pr_creator_name,''))<>''"]; creator_args=[pr_number]
            _append_department_pair_scope(creator_where,creator_args,'')
            creator_rows=c.execute('SELECT pr_creator_name FROM pending_tasks WHERE '+' AND '.join(creator_where),creator_args).fetchall()
            po_creator_where=['pr_number=?',"TRIM(COALESCE(pr_creator_name,''))<>''"]; po_creator_args=[pr_number]
            _append_department_pair_scope(po_creator_where,po_creator_args,'',po_table=True)
            creator_rows += c.execute('SELECT pr_creator_name FROM po_records WHERE '+' AND '.join(po_creator_where),po_creator_args).fetchall()
            creator_names=normset([r[0] for r in creator_rows])
        creator_name=', '.join(creator_names) or 'Not available in source report'
        metadata={}
        for field in ('description',):
            values=[]
            for record in tasks+pos:
                value=record.get(field)
                if value is not None and str(value).strip() and str(value).strip() not in ('-','—'):
                    clean=str(value).strip()
                    if clean not in values: values.append(clean)
            metadata[field]=', '.join(values) or 'Not available in source report'
        task_owner_names=sorted({str(x.get('task_owner') or '').strip()
            for x in tasks if str(x.get('task_owner') or '').strip()})
        task_owner_summary=', '.join(task_owner_names) or ('No active task owner' if tasks else 'No pending task')
        return {'pr_number':pr_number,'pr_creator_name':creator_name,'procurement_metadata':metadata,
                'task_owner_summary':task_owner_summary,'task_owner_names':task_owner_names,
                'pending_tasks':tasks,'po_records':pos,'history':history}

@app.get('/api/dates')
def dates():
    with db() as c: return [r['report_date'] for r in c.execute('SELECT report_date FROM snapshot_runs GROUP BY report_date ORDER BY report_date')]

@app.get('/api/movement')
def movement(from_date:str|None=None,to_date:str|None=None,scope:str='focus',pr_creator:str='',vertical:str='',pr_numbers:str='',business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',storage_location:str='',pr_prefix:str='supply'):
    
    with db() as c:
        snaps=c.execute('SELECT * FROM snapshot_runs ORDER BY report_date,id').fetchall()
        if not snaps: return {'available':False,'message':'No report snapshots loaded','items':[]}
        newest=snaps[-1]
        if to_date: current=snap(c,to_date)
        else: current=newest
        if from_date: previous=snap(c,from_date)
        else:
            target=date.fromisoformat(current['report_date'])-timedelta(days=7)
            previous=c.execute('SELECT * FROM snapshot_runs WHERE report_date<=? AND report_date<? ORDER BY report_date DESC,id DESC LIMIT 1',(target.isoformat(),current['report_date'])).fetchone()
            if not previous: return {'available':False,'message':f'No report dated on or before {target.isoformat()} is available for the weekly baseline.','current_date':current['report_date'],'required_baseline_date':target.isoformat(),'items':[]}
        if previous['report_date']>=current['report_date']: raise HTTPException(400,'Comparison requires an earlier From date than To date')
        filters={'business':business,'plant':plant,'location':location,'sourcing':sourcing,'step':step,'tat':tat,'task_owner':task_owner,'storage_location':storage_location,'pr_prefix':pr_prefix}
        numbers=[x.strip() for x in re.split(r'[,;\s]+',pr_numbers or '') if x.strip()]
        return movement_calc(c,previous,current,scope,pr_creator,vertical,filters,numbers)



@app.post('/api/records/search')
async def records_search_post(request: Request):
    payload = await request.json()
    q = str(payload.get('q') or '')
    sort_by = str(payload.get('sort_by') or 'pr_asc')
    f = payload.get('filters') or {}
    allowed={'business','plant','location','sourcing','step','tat','task_owner','pr_creator','storage_location','vertical','pr_prefix','scope'}
    kwargs={k:str(v or '') for k,v in f.items() if k in allowed}
    # Department scope is enforced inside the query builder from the approved
    # Plant Code + Storage Location Code master; never hardcode a single plant here.
    return await run_in_threadpool(records, q=q, sort_by=sort_by, limit=500000, offset=0, **kwargs)

@app.post('/api/movement/compare')
async def movement_compare_post(request: Request):
    payload = await request.json()
    return await run_in_threadpool(_movement_compare_from_payload, payload)

def _movement_compare_from_payload(payload):
    from_date = payload.get('from_date')
    to_date = payload.get('to_date')
    pr_numbers = payload.get('pr_numbers') or []
    if isinstance(pr_numbers, str):
        pr_numbers = [x for x in re.split(r'[,;\\s|]+', pr_numbers.strip()) if x]
    pr_numbers = list(dict.fromkeys(str(x).strip() for x in pr_numbers if str(x).strip()))
    with db() as c:
        snaps = c.execute('SELECT * FROM snapshot_runs ORDER BY report_date,id').fetchall()
        if not snaps:
            return {'available': False, 'message': 'No report snapshots loaded', 'items': []}
        current = snap(c, to_date) if to_date else snaps[-1]
        if from_date:
            previous = snap(c, from_date)
        else:
            target = date.fromisoformat(current['report_date']) - timedelta(days=7)
            previous = c.execute(
                'SELECT * FROM snapshot_runs WHERE report_date<=? AND report_date<? ORDER BY report_date DESC,id DESC LIMIT 1',
                (target.isoformat(), current['report_date'])
            ).fetchone()
            if not previous:
                return {'available': False, 'message': f'No report dated on or before {target.isoformat()} is available for the weekly baseline.', 'items': []}
        if previous['report_date'] >= current['report_date']:
            raise HTTPException(400, 'Comparison requires an earlier From date than To date')
        departments = payload.get('storage_locations') or payload.get('storage_location') or []
        auth_user = _AUTH_USER.get()
        if auth_user and auth_user.get('role') == 'USER_DEPARTMENT':
            departments = list((_AUTH_USER.get() or {}).get('storage_locations') or [])
        if isinstance(departments, str):
            departments = [x for x in re.split(r'[,;|]+', departments) if x.strip()]
        filters = {'business':'','plant':'','location':'','sourcing':'','step':'','tat':'',
                   'task_owner':'','storage_location':'|'.join(str(x).strip() for x in departments if str(x).strip()),
                   'pr_prefix':'all'}
        if not pr_numbers:
            cfg=ensure_settings(c)
            filters.update({'business':'|'.join(cfg.get('business') or []),
                            'plant':'|'.join(cfg.get('plants') or []),
                            'location':'|'.join(cfg.get('locations') or []),
                            'pr_prefix':cfg.get('vertical') or 'supply'})
            return movement_calc(c, previous, current, 'focus',
                                 '|'.join(cfg.get('creators') or []), '', filters, pr_numbers)
        return movement_calc(c, previous, current, 'all', '', '', filters, pr_numbers)


@app.get('/api/action-center')
def action_center(business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',pr_prefix:str='supply',scope:str='focus'):
    # Priority queue is always calculated from the currently selected dashboard cohort.
    data=records('',business,plant,location,sourcing,step,tat,task_owner,pr_creator,storage_location,vertical,'value_desc',100000,0,pr_prefix,scope)
    rows=data['rows']
    # A PR is eligible for the pending-priority queue only when it has an active
    # pending-task row AND no PO number. A PO-created PR with no pending task must
    # never be presented as a pending/high-value action.
    high_value=sorted([
        r for r in rows
        if r.get('pr_value') is not None
        and int(r.get('task_rows') or 0) > 0
        and not str(r.get('po_numbers') or '').strip()
        and str(r.get('current_stage') or '').strip().casefold() not in ('po generated','no pending task','completed')
    ],key=lambda x:float(x.get('pr_value') or 0),reverse=True)[:15]
    overdue=[r for r in rows if str(r.get('tat_status') or '').lower()=='out of tat']
    overdue=sorted(overdue,key=lambda x:float(x.get('tat_days') or 0),reverse=True)[:15]
    # Keep this endpoint fast: priority and overdue queues are independent of
    # the expensive two-snapshot movement comparison. Movement is loaded separately.
    return {'total_prs':data['total'],'high_value':high_value,'out_of_tat':overdue,
            'stagnant':[],'stagnant_count':None,'comparison_from':None,
            'comparison_to':None,'weekly_available':False}

@app.get('/api/action-center/movement')
def action_center_movement(business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',pr_prefix:str='supply',scope:str='focus'):
    """Load the slower weekly movement/stagnant analysis independently."""
    try:
        d=movement(None,None,scope,pr_creator,vertical,'',business,plant,location,sourcing,step,tat,task_owner,storage_location,pr_prefix)
        if not d.get('available'):
            return {'weekly_available':False,'stagnant':[],'stagnant_count':None,
                    'message':d.get('message') or 'Weekly comparison baseline is not available yet.'}
        rows=records('',business,plant,location,sourcing,step,tat,task_owner,pr_creator,storage_location,vertical,'value_desc',100000,0,pr_prefix,scope)['rows']
        by_pr={r['pr_number']:r for r in rows}
        stagnant=[x for x in d.get('items',[]) if x.get('movement')=='No movement']
        for x in stagnant:
            row=by_pr.get(x['pr_number'],{})
            x['pr_value']=row.get('pr_value'); x['tat_days']=row.get('tat_days')
            x['task_owners']=row.get('task_owners'); x['storage_location']=row.get('storage_location')
        stagnant=sorted(stagnant,key=lambda x:(float(x.get('pr_value') or 0),float(x.get('tat_days') or 0)),reverse=True)[:20]
        return {'weekly_available':True,'stagnant':stagnant,
                'stagnant_count':sum(1 for x in d.get('items',[]) if x.get('movement')=='No movement'),
                'comparison_from':d.get('from_date'),'comparison_to':d.get('to_date')}
    except Exception as exc:
        return {'weekly_available':False,'stagnant':[],'stagnant_count':None,
                'message':f'Movement analysis temporarily unavailable: {exc}'}


@app.get('/api/data-quality')
def data_quality(business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',pr_prefix:str='supply',scope:str='focus'):
    
    with db() as c:
        _ensure_supply_admin_tables(c)
        s=latest(c); where=['snapshot_id=?',_supply_creator_exclusion_sql(),"(LOWER(TRIM(COALESCE(step_name,''))) NOT LIKE '1.a verify pr details%' AND LOWER(TRIM(COALESCE(step_name,'')))<>'1a. verify pr details')"]; args=[s['id']]; where.append('1=1'+scope_sql(scope))
        # Data-quality totals and exception rows must use the same approved
        # department boundary as PR Search for USER_DEPARTMENT accounts.
        _append_department_pair_scope(where,args,'')
        for v,col in [(business,'business'),(plant,'plant'),(location,'location'),(sourcing,'sourcing'),(step,'step_name'),(tat,'tat_status'),(task_owner,'task_owner'),(storage_location,'storage_location')]:
            add_filter(where,args,v,col)
        add_pr_prefix(where,args,pr_prefix)
        w=' AND '.join(where)
        total=c.execute(f'SELECT COUNT(*) FROM pending_tasks WHERE {w}',args).fetchone()[0]
        checks=[
          ('Exception / untracked stages',f"SELECT COUNT(*) FROM pending_tasks WHERE {w} AND (LOWER(TRIM(COALESCE(step_name,''))) IN ('#n/a','arcl') OR TRIM(COALESCE(step_name,''))='')"),
          ('Unmapped workflow stages',f"SELECT COUNT(*) FROM pending_tasks WHERE {w} AND {vertical_sql()}='Unmapped / Review'"),
          ('Missing PR creator',f"SELECT COUNT(*) FROM pending_tasks WHERE {w} AND (TRIM(COALESCE(pr_creator_name,''))='' OR pr_creator_name='-')"),
          ('Missing task owner',f"SELECT COUNT(*) FROM pending_tasks WHERE {w} AND (TRIM(COALESCE(task_owner,''))='' OR task_owner='-')"),
          ('Missing Storage Location',f"SELECT COUNT(*) FROM pending_tasks WHERE {w} AND (TRIM(COALESCE(storage_location,''))='' OR storage_location IN ('-','NA','N/A'))"),
          ('Missing TAT status',f"SELECT COUNT(*) FROM pending_tasks WHERE {w} AND (TRIM(COALESCE(tat_status,''))='' OR tat_status='-')"),
        ]
        items=[{'label':label,'count':c.execute(sql,args).fetchone()[0]} for label,sql in checks]
        exceptions=[dict(r) for r in c.execute(f"""SELECT pr_number,step_name,task_owner,storage_location,pr_creator_name,plant,pr_value
            FROM pending_tasks WHERE {w} AND (LOWER(TRIM(COALESCE(step_name,''))) IN ('#n/a','arcl') OR TRIM(COALESCE(step_name,''))='' OR {vertical_sql()}='Unmapped / Review')
            ORDER BY COALESCE(pr_value,0) DESC LIMIT 100""",args)]
        return {'report_date':s['report_date'],'task_rows':total,'checks':items,'exceptions':exceptions,
                'issue_rows':sum(x['count'] for x in items)}

def _excel_safe(value):
    """Normalize text and prevent report data from becoming spreadsheet formulas."""
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    # XML 1.0 disallows most C0 controls and unpaired surrogate code points.
    text = ''.join(ch for ch in text
                   if ch in '\t\n\r' or ord(ch) >= 32)
    text = ''.join(ch for ch in text
                   if not (0xD800 <= ord(ch) <= 0xDFFF))
    if re.match(r"^[\s]*[=+\-@]", text):
        text = "'" + text
    return text[:32767]


@app.get('/api/weekly-followup.xlsx')
def weekly_followup_xlsx(from_date:str|None=None,to_date:str|None=None,scope:str='focus',pr_creator:str='',vertical:str='',pr_numbers:str='',business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',storage_location:str='',pr_prefix:str='supply'):
    result=movement(from_date,to_date,scope,pr_creator,vertical,pr_numbers,business,plant,location,sourcing,step,tat,task_owner,storage_location,pr_prefix)
    if not result.get('available'):
        raise HTTPException(400,result.get('message','Weekly comparison is unavailable'))

    selected_values=vals(storage_location)
    selected_departments=', '.join(selected_values) if selected_values else 'All Supply Departments'
    wb=Workbook()
    ws=wb.active
    ws.title='Weekly Follow-up'
    headers=[
        'PR Number','Department','PR Value (INR)','PR Creator Name',
        'Movement','PO Status','PO Number','Previous Storage Location(s)','Current Storage Location(s)','Previous Vertical','Current Vertical','Previous Stage','Current Stage',
        'Previous Task Owner(s)','Current Task Owner(s)','Previous Task Rows',
        'Current Task Rows','TAT Days','TAT Status'
    ]

    ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=len(headers))
    ws.cell(1,1,'JSW STEEL | PR-TO-PO WEEKLY FOLLOW-UP')
    ws.merge_cells(start_row=2,start_column=1,end_row=2,end_column=len(headers))
    ws.cell(2,1,_excel_safe(f"Comparison: {result.get('from_date','')} to {result.get('to_date','')}"))
    ws.merge_cells(start_row=3,start_column=1,end_row=3,end_column=len(headers))
    ws.cell(3,1,_excel_safe(f"Selected Department(s): {selected_departments}"))
    ws.merge_cells(start_row=4,start_column=1,end_row=4,end_column=len(headers))
    ws.cell(4,1,f"PRs assessed: {len(result.get('items',[]))}")
    for col,heading in enumerate(headers,1):
        ws.cell(5,col,heading)

    for item in result.get('items',[]):
        dept_now=item.get('current_departments') or ''
        dept_prev=item.get('last_departments') or ''
        dept_display=dept_now or dept_prev or selected_departments
        po_number=item.get('po_numbers') or ''
        po_status=item.get('po_status') or ('PO generated' if str(po_number).strip() else 'Pending')
        values=[
            item.get('pr_number'),dept_display,item.get('pr_value'),item.get('pr_creator_name'),
            item.get('movement'),po_status,po_number,
            item.get('last_storage_locations'),item.get('current_storage_locations'),
            item.get('last_verticals'),item.get('current_verticals'),
            item.get('last_stage'),item.get('current_stage'),
            item.get('previous_task_owners'),item.get('current_task_owners'),
            item.get('last_task_rows'),item.get('current_task_rows'),
            item.get('tat_days'),item.get('tat_status')
        ]
        ws.append([_excel_safe(v) for v in values])

    navy='062B57'
    blue='0866D9'
    white='FFFFFF'
    green='C6EFCE'
    green_text='006100'
    pale_blue='DDEBF7'
    yellow='FFF2CC'
    grey='F1F5F9'
    light_border='DCE5EF'

    # Report title and metadata.
    ws['A1'].font=Font(name='Arial',bold=True,size=16,color=white)
    ws['A1'].fill=PatternFill(fill_type='solid',fgColor=navy)
    ws['A1'].alignment=Alignment(vertical='center')
    ws.row_dimensions[1].height=32
    for r in range(2,5):
        cell=ws.cell(r,1)
        cell.font=Font(name='Arial',bold=(r==3),size=10,color=navy if r==3 else '52677F')
        cell.alignment=Alignment(vertical='center',wrap_text=True)
        ws.row_dimensions[r].height=22

    # Column headings.
    for cell in ws[5]:
        cell.font=Font(name='Arial',bold=True,size=10,color=white)
        cell.fill=PatternFill(fill_type='solid',fgColor=blue)
        cell.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True)
        cell.border=Border(bottom=Side(style='medium',color=navy))
    ws.row_dimensions[5].height=38

    widths=[17,30,18,26,27,17,22,30,30,18,18,36,36,28,28,16,16,12,18]
    for col,width in enumerate(widths,1):
        ws.column_dimensions[get_column_letter(col)].width=width

    # Body formatting and movement status fills.
    for row in ws.iter_rows(min_row=6,max_row=ws.max_row):
        for cell in row:
            cell.font=Font(name='Arial',size=10,color='243447')
            cell.alignment=Alignment(vertical='center',wrap_text=True)
            cell.border=Border(bottom=Side(style='hair',color=light_border))
        row[0].number_format='@'          # PR number stays exact; no scientific notation.
        row[2].number_format='#,##0.00'  # PR value.
        row[17].number_format='0'        # TAT days.
        ws.row_dimensions[row[0].row].height=30

        po_status=str(row[5].value or '').strip().casefold()
        movement_label=str(row[4].value or '').strip().casefold()
        if po_status in ('po generated','generated','po created'):
            for cell in row:
                cell.fill=PatternFill(fill_type='solid',fgColor=green)
            row[5].font=Font(name='Arial',size=10,bold=True,color=green_text)
        if movement_label=='no movement':
            row[4].fill=PatternFill(fill_type='solid',fgColor=grey)
        elif movement_label in ('new pr','po generated','workflow stage changed'):
            row[4].fill=PatternFill(fill_type='solid',fgColor=pale_blue)
        elif movement_label=='ownership transferred':
            row[4].fill=PatternFill(fill_type='solid',fgColor=yellow)

    # Use standard worksheet AutoFilter instead of an OOXML Table object.
    # This is broadly compatible with desktop Excel and avoids table XML repair prompts.
    if ws.max_row >= 5:
        ws.auto_filter.ref=f'A5:S{ws.max_row}'
    ws.freeze_panes='A6'
    ws.sheet_view.showGridLines=False
    ws.sheet_view.zoomScale=80
    ws.sheet_properties.pageSetUpPr.fitToPage=True
    ws.page_setup.orientation='landscape'
    ws.page_setup.paperSize=ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth=1
    ws.page_setup.fitToHeight=0
    ws.print_title_rows='1:5'
    ws.oddHeader.center.text='&BJSW STEEL | PR-TO-PO WEEKLY FOLLOW-UP'
    ws.oddFooter.right.text='Page &P of &N'
    ws.sheet_properties.pageSetUpPr.autoPageBreaks=False

    # Build and validate the OOXML package before sending it to the browser.
    bio=io.BytesIO()
    wb.save(bio)
    payload=bio.getvalue()
    with zipfile.ZipFile(io.BytesIO(payload),'r') as package:
        bad_member=package.testzip()
        if bad_member:
            raise HTTPException(500,f'Excel export validation failed: {bad_member}')
    # Re-open the generated workbook as a second structural validation pass.
    check=load_workbook(io.BytesIO(payload),read_only=False,data_only=False)
    if 'Weekly Follow-up' not in check.sheetnames:
        raise HTTPException(500,'Excel export validation failed: report sheet missing')
    check.close()

    filename=f"JSW_PR_PO_Weekly_Followup_{result.get('from_date','')}_to_{result.get('to_date','')}.xlsx"
    headers_out={'Content-Disposition':f'attachment; filename="{filename}"'}
    return StreamingResponse(iter([payload]),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers=headers_out)


@app.get('/api/creator-report.xlsx')
def creator_report_xlsx(creator:str, pr_prefix:str='supply', scope:str='focus'):
    creator=creator.strip()
    if not creator:
        raise HTTPException(400,'Select a PR Creator before exporting the creator report.')
    # Use the same PR master record logic as PR Search, with all PRs in the selected
    # creator cohort, including PO-only PRs. Keep the report's selected scope/prefix.
    data=records(pr_creator=creator,sort_by='tat_desc',limit=500000,offset=0,
                 pr_prefix=pr_prefix,scope=scope)
    all_rows=data.get('rows',[])
    pending_rows=[x for x in all_rows if not str(x.get('po_numbers') or '').strip()]
    wb=Workbook()
    ws=wb.active; ws.title='Overall PRs'
    pending=wb.create_sheet('Pending PRs')
    headers=['PR Number','PR Creator Name','PR Value','Status','PO Number(s)','TAT Days','TAT Status',
             'Business','Plant','Location','Department','Current Stage','Workflow Vertical',
             'Task Owner(s)','PO Date','PO Creator(s)','Project ID','RFQ']
    keys=['pr_number','pr_creator_name','pr_value','report_status','po_numbers','tat_days','tat_status',
          'business','plant','location','storage_location','current_stage','verticals','task_owners',
          'po_date','po_creators','project_id','rfq']
    def fill_sheet(sheet, rows, heading):
        sheet.append([_excel_safe(f'JSW STEEL | PR CREATOR REPORT — {creator}')])
        sheet.append([_excel_safe(heading+f' | Report rows: {len(rows)}')])
        sheet.append(headers)
        for item in rows:
            item=dict(item)
            item['report_status']='PO generated' if str(item.get('po_numbers') or '').strip() else 'Pending'
            sheet.append([_excel_safe(item.get(k,'')) for k in keys])
        navy='062B57'; blue='0866D9'; white='FFFFFF'
        sheet.merge_cells(start_row=1,start_column=1,end_row=1,end_column=len(headers))
        sheet['A1'].font=Font(bold=True,size=15,color=white); sheet['A1'].fill=PatternFill('solid',fgColor=navy)
        sheet['A2'].font=Font(bold=True,color=navy)
        for cell in sheet[3]:
            cell.font=Font(bold=True,color=white); cell.fill=PatternFill('solid',fgColor=blue)
            cell.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True)
        sheet.freeze_panes='A4'; sheet.auto_filter.ref=f"A3:W{sheet.max_row}"
        widths=[17,28,16,17,22,12,16,24,12,16,24,18,48,24,16,20,38,20,32,16,24,18,18]
        for i,width in enumerate(widths,1): sheet.column_dimensions[get_column_letter(i)].width=width
        for row in sheet.iter_rows(min_row=4):
            for cell in row:
                cell.alignment=Alignment(vertical='top',wrap_text=True)
                cell.border=Border(bottom=Side(style='hair',color='DCE5EF'))
    fill_sheet(ws,all_rows,'Overall PRs (Pending + PO generated)')
    fill_sheet(pending,pending_rows,'Pending PRs only (no PO record)')
    bio=io.BytesIO(); wb.save(bio); bio.seek(0)
    safe=re.sub(r'[^A-Za-z0-9_-]+','_',creator).strip('_') or 'Creator'
    return StreamingResponse(iter([bio.getvalue()]),
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':f'attachment; filename="JSW_PR_Creator_Report_{safe}.xlsx"'})

@app.get('/api/vertical-workload-export.xlsx')
def vertical_workload_export_xlsx(q:str='',business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',sort_by:str='tat_desc',pr_prefix:str='supply',scope:str='focus'):
    """Export all ongoing PRs in CPT, GBS and COMMERCIAL, preserving applied dashboard filters."""
    user = _AUTH_USER.get() or {}
    if user.get('role') not in ('SUPER_ADMIN', 'ALL_DEPARTMENT', 'USER_DEPARTMENT'):
        raise HTTPException(status_code=403, detail='You are not authorized to export the vertical workload.')
    # records() applies the authenticated user's department boundary at query time.
    # USER_DEPARTMENT therefore receives only rows belonging to assigned departments.

    verticals = [('CPT', 'CPT'), ('GBS', 'GBS'), ('LB', 'COMMERCIAL')]
    common = dict(q=q, business=business, plant=plant, location=location, sourcing=sourcing,
                  step=step, tat=tat, task_owner=task_owner, pr_creator=pr_creator,
                  storage_location=storage_location, sort_by=sort_by, limit=500000,
                  offset=0, pr_prefix=pr_prefix, scope=scope)
    rows_by_vertical = {}
    for code, label in verticals:
        result = records(vertical=code, **common)
        rows_by_vertical[label] = result.get('rows', [])

    headers = ['PR Number','PR Value (₹)','Procurement Vertical','PR Creator Name','Business','Plant','Location',
               'Current Stage','Workflow Vertical','Task Owner(s)','PO Status','PO Number(s)','PO Date','PO Creator(s)',
               'Department / Storage Location','Material Description','Project ID','RFQ','TAT Status','TAT Days']
    keys = ['pr_number','pr_value','procurement_vertical','pr_creator_name','business','plant','location',
            'current_stage','verticals','task_owners','po_status','po_numbers','po_date','po_creators',
            'storage_location','description','project_id','rfq','tat_status','tat_days']
    wb = Workbook()
    all_ws = wb.active
    all_ws.title = 'All Verticals'
    navy, blue, white, grey = '062B57', '1769AA', 'FFFFFF', 'D8E2EC'

    def add_sheet(ws, label, rows):
        ws.append([f'JSW STEEL | VERTICAL WORKLOAD — {label}'])
        ws.append([f'Ongoing PR workload | Rows: {len(rows)} | Generated: {date.today().strftime("%d-%b-%Y")}'])
        ws.append(headers)
        for item in rows:
            item = dict(item)
            po = str(item.get('po_numbers') or '').strip()
            values = [_excel_safe(item.get(k, '')) for k in keys]
            values[0] = str(values[0] or '')
            values[8] = str(values[8] or '').replace('LB', 'COMMERCIAL')
            values[10] = 'PO generated' if po else 'Pending'
            raw_date = values[12]
            if raw_date:
                try:
                    values[12] = datetime.datetime.fromisoformat(str(raw_date).replace('Z','+00:00')).date()
                except Exception:
                    try: values[12] = datetime.datetime.strptime(str(raw_date)[:10], '%Y-%m-%d').date()
                    except Exception: pass
            ws.append([_excel_safe(v) for v in values])
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
        ws['A1'].font = Font(name='Aptos Display', bold=True, size=16, color=white)
        ws['A1'].fill = PatternFill('solid', fgColor=navy)
        ws['A1'].alignment = Alignment(vertical='center')
        ws.row_dimensions[1].height = 32
        ws['A2'].font = Font(bold=True, color=navy)
        ws.row_dimensions[2].height = 22
        for cell in ws[3]:
            cell.font = Font(bold=True, color=white, size=10)
            cell.fill = PatternFill('solid', fgColor=blue)
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        ws.row_dimensions[3].height = 34
        widths = [17,18,22,27,23,11,15,38,22,30,16,22,16,24,28,52,18,18,16,12]
        for i, width in enumerate(widths, 1): ws.column_dimensions[get_column_letter(i)].width = width
        for row in ws.iter_rows(min_row=4):
            for cell in row:
                cell.font = Font(name='Aptos', size=10, color='243447')
                cell.alignment = Alignment(vertical='center', wrap_text=True)
                cell.border = Border(bottom=Side(style='hair', color=grey))
            row[0].number_format = '@'
            row[1].number_format = '₹#,##0.00'
            row[12].number_format = 'dd-mm-yyyy'
            row[19].number_format = '0'
            ws.row_dimensions[row[0].row].height = 28
        if ws.max_row >= 4: ws.auto_filter.ref = f'A3:T{ws.max_row}'
        ws.freeze_panes = 'A4'
        ws.sheet_view.showGridLines = False
        ws.sheet_view.zoomScale = 85

    combined = []
    for label in ('CPT', 'GBS', 'COMMERCIAL'):
        combined.extend(rows_by_vertical[label])
    # Keep one PR per workbook sheet even if source workflow rows contain duplicates.
    def unique_prs(rows):
        seen, output = set(), []
        for row in rows:
            key = str(row.get('pr_number') or '').strip()
            if key and key not in seen:
                seen.add(key); output.append(row)
        return output
    combined = unique_prs(combined)
    add_sheet(all_ws, 'ALL VERTICALS (CPT + GBS + COMMERCIAL)', combined)
    for label in ('CPT', 'GBS', 'COMMERCIAL'):
        add_sheet(wb.create_sheet(label), label, unique_prs(rows_by_vertical[label]))

    bio = io.BytesIO(); wb.save(bio); payload = bio.getvalue()
    try:
        with zipfile.ZipFile(io.BytesIO(payload), 'r') as package:
            bad_member = package.testzip()
            if bad_member: raise ValueError(f'Corrupt XLSX member: {bad_member}')
        check = load_workbook(io.BytesIO(payload), read_only=True, data_only=False)
        expected = ['All Verticals', 'CPT', 'GBS', 'COMMERCIAL']
        if check.sheetnames != expected: raise ValueError('Vertical workload workbook is missing a required worksheet.')
        check.close()
    except Exception as exc:
        raise HTTPException(500, f'Vertical workload Excel validation failed: {exc}')
    return StreamingResponse(iter([payload]), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':'attachment; filename="JSW_Vertical_Workload_CPT_GBS_COMMERCIAL.xlsx"'})


@app.get('/api/vertical-owner-export.xlsx')
def vertical_owner_export_xlsx(q:str='',business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',sort_by:str='tat_desc',pr_prefix:str='supply',scope:str='focus'):
    """Export the selected Vertical & Owners drilldown for all three roles.

    USER_DEPARTMENT exports remain restricted by records() to the user's
    assigned department mapping; no cross-department data is returned.
    """
    user = _AUTH_USER.get() or {}
    if user.get('role') not in ('SUPER_ADMIN', 'ALL_DEPARTMENT', 'USER_DEPARTMENT'):
        raise HTTPException(status_code=403, detail='You are not authorized to export this workload.')
    return export_xlsx(q,business,plant,location,sourcing,step,tat,task_owner,pr_creator,storage_location,vertical,sort_by,pr_prefix,scope)


@app.get('/api/export.xlsx')
def export_xlsx(q:str='',business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',sort_by:str='tat_desc',pr_prefix:str='supply',scope:str='focus'):
    data=records(q,business,plant,location,sourcing,step,tat,task_owner,pr_creator,storage_location,vertical,sort_by,500000,0,pr_prefix,scope)
    rows=data.get('rows',[])
    wb=Workbook(); ws=wb.active; ws.title='PR Search Results'
    headers=['PR Number','PR Value (₹)','Procurement Vertical','PR Creator Name','Business','Plant','Location','Current Stage','Workflow Vertical','Task Owner(s)','PO Status','PO Number(s)','PO Date','PO Creator(s)','Department / Storage Location','Material Description','Project ID','RFQ','TAT Status','TAT Days']
    ws.append(['JSW STEEL | PR-TO-PO CONTROL TOWER'])
    ws.append(['FILTERED PR SEARCH EXPORT', f'Rows: {len(rows)}', f'Generated: {date.today().strftime("%d-%b-%Y")}'])
    ws.append(headers)
    keys=['pr_number','pr_value','procurement_vertical','pr_creator_name','business','plant','location','current_stage','verticals','task_owners','po_status','po_numbers','po_date','po_creators','storage_location','description','project_id','rfq','tat_status','tat_days']
    for item in rows:
        po=str(item.get('po_numbers') or '').strip()
        values=[_excel_safe(item.get(k,'')) for k in keys]
        values[0]=str(values[0] or '')  # PR identifiers must never become scientific notation.
        values[8]=str(values[8] or '').replace('LB','COMMERCIAL')
        values[10]='PO generated' if po else 'Pending'
        raw_date=values[12]
        if raw_date:
            try:
                values[12]=datetime.datetime.fromisoformat(str(raw_date).replace('Z','+00:00')).date()
            except Exception:
                try: values[12]=datetime.datetime.strptime(str(raw_date)[:10],'%Y-%m-%d').date()
                except Exception: pass
        ws.append([_excel_safe(v) for v in values])

    navy='062B57'; blue='1769AA'; pale='EAF2F8'; white='FFFFFF'; grey='D8E2EC'
    green_fill=PatternFill('solid',fgColor='C6EFCE')
    green_font=Font(bold=True,color='006100')
    amber_fill=PatternFill('solid',fgColor='FFF2CC')
    amber_font=Font(bold=True,color='9C6500')
    ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=len(headers))
    ws['A1'].font=Font(name='Aptos Display',bold=True,size=17,color=white)
    ws['A1'].fill=PatternFill('solid',fgColor=navy)
    ws['A1'].alignment=Alignment(vertical='center')
    ws.row_dimensions[1].height=34
    ws.merge_cells(start_row=2,start_column=1,end_row=2,end_column=1)
    ws['A2'].font=Font(bold=True,size=11,color=navy)
    ws['B2'].font=Font(bold=True,size=10,color=blue)
    ws['C2'].font=Font(italic=True,size=10,color='64748B')
    ws.row_dimensions[2].height=23
    for cell in ws[3]:
        cell.font=Font(bold=True,color=white,size=10)
        cell.fill=PatternFill('solid',fgColor=blue)
        cell.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True)
        cell.border=Border(bottom=Side(style='medium',color=navy))
    ws.row_dimensions[3].height=34

    widths=[17,18,22,27,23,11,15,38,19,30,16,22,16,24,28,52,18,18,16,12]
    for i,width in enumerate(widths,1):
        ws.column_dimensions[get_column_letter(i)].width=width
    for row in ws.iter_rows(min_row=4,max_row=ws.max_row):
        for cell in row:
            cell.font=Font(name='Aptos',size=10,color='243447')
            cell.alignment=Alignment(vertical='center',wrap_text=True)
            cell.border=Border(bottom=Side(style='hair',color=grey))
        row[1].number_format='₹#,##0.00'
        row[12].number_format='dd-mm-yyyy'
        row[19].number_format='0'
        row[0].number_format='@'
        row[5].number_format='@'
        row[10].alignment=Alignment(horizontal='center',vertical='center')
        if str(row[10].value or '').strip().casefold()=='po generated':
            row[10].fill=green_fill; row[10].font=green_font
        else:
            row[10].fill=amber_fill; row[10].font=amber_font
        ws.row_dimensions[row[0].row].height=30

    # Use the worksheet's native AutoFilter instead of an OOXML Table.
    # This avoids Excel repair prompts in older desktop Excel installations.
    if ws.max_row >= 4:
        ws.auto_filter.ref=f'A3:T{ws.max_row}'
    ws.freeze_panes='A4'
    ws.sheet_view.showGridLines=False
    ws.sheet_properties.pageSetUpPr.fitToPage=True
    ws.page_setup.orientation='landscape'
    ws.page_setup.paperSize=ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth=1
    ws.page_setup.fitToHeight=0
    ws.print_title_rows='1:3'
    ws.sheet_properties.outlinePr.summaryBelow=True
    ws.oddHeader.center.text='&BJSW STEEL | PR-TO-PO CONTROL TOWER'
    ws.oddFooter.right.text='Page &P of &N'
    ws.sheet_view.zoomScale=85
    ws.sheet_format.defaultRowHeight=21
    ws.freeze_panes='A4'
    ws.auto_filter.ref=f'A3:T{ws.max_row}'
    # Validate the generated XLSX package before returning it. This catches
    # malformed OOXML early rather than asking desktop Excel to repair the file.
    bio=io.BytesIO(); wb.save(bio)
    payload=bio.getvalue()
    try:
        with zipfile.ZipFile(io.BytesIO(payload),'r') as package:
            bad_member=package.testzip()
            if bad_member:
                raise ValueError(f'Corrupt XLSX member: {bad_member}')
        check=load_workbook(io.BytesIO(payload),read_only=False,data_only=False)
        if 'PR Search Results' not in check.sheetnames:
            raise ValueError('PR Search Results sheet missing')
        check.close()
    except Exception as exc:
        raise HTTPException(500,f'Excel export validation failed: {exc}')
    return StreamingResponse(iter([payload]),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':'attachment; filename="JSW_PR_PO_Search_Results_Formatted.xlsx"'})

@app.get('/api/export.csv')
def export_csv(q:str='',business:str='',plant:str='',location:str='',sourcing:str='',step:str='',tat:str='',task_owner:str='',pr_creator:str='',storage_location:str='',vertical:str='',sort_by:str='tat_desc',pr_prefix:str='supply',scope:str='focus'):
    out=io.StringIO(); cols=['pr_number','procurement_vertical','business','plant','location','sourcing','current_stage','task_owners','task_rows','tat_status','tat_days','total_days','pr_creator_name','project_owner','storage_location','description','verticals','pr_value','po_numbers','po_date','po_creators','project_id','rfq']
    w=csv.DictWriter(out,fieldnames=cols); w.writeheader()
    data=records(q,business,plant,location,sourcing,step,tat,task_owner,pr_creator,storage_location,vertical,sort_by,100000,0,pr_prefix,scope)
    for row in data['rows']:
        w.writerow({key: _excel_safe(value) if isinstance(value, str) else value for key, value in row.items()})
    return StreamingResponse(iter([out.getvalue()]),media_type='text/csv',headers={'Content-Disposition':'attachment; filename=JSW_PR_PO_Master_Tracker.csv'})


# -------------------- SQL snapshot schema --------------------
def _create_database_schema():
    global _SCHEMA_READY
    with db() as c:
        if os.getenv('JSW_DATABASE_BACKEND', 'sqlserver').strip().lower() == 'sqlserver':
            schema = c.execute('SELECT SCHEMA_NAME() AS name').fetchone()
            if not schema or str(schema['name']).casefold() != 'dbo':
                raise RuntimeError('The configured SQL identity must use dbo as its default schema.')
        c.execute_script("""
        CREATE TABLE IF NOT EXISTS snapshot_runs(
          id INTEGER PRIMARY KEY AUTOINCREMENT, report_date TEXT NOT NULL UNIQUE,
          file_name TEXT NOT NULL, imported_at TEXT NOT NULL,
          pending_rows INTEGER DEFAULT 0, po_rows INTEGER DEFAULT 0,
          nfa_rows INTEGER DEFAULT 0, file_hash TEXT, file_size INTEGER, file_mtime_ns INTEGER,
          pending_source_rows INTEGER DEFAULT 0, pending_skipped_rows INTEGER DEFAULT 0,
          po_source_rows INTEGER DEFAULT 0, po_skipped_rows INTEGER DEFAULT 0,
          nfa_source_rows INTEGER DEFAULT 0, nfa_skipped_rows INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS pending_tasks(
          id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_id INTEGER NOT NULL,
          flag TEXT, project_id TEXT, rfq TEXT, sourcing TEXT, location TEXT,
          business TEXT, plant TEXT, step_name TEXT, pr_number TEXT,
          project_owner TEXT, begin_date TEXT, task_start_date TEXT,
          tat_status TEXT, task_owner TEXT, state TEXT, report TEXT,
          tat_days INTEGER, total_days INTEGER, pr_creator TEXT,
          pr_creator_name TEXT, pr_value REAL, storage_location_code TEXT,
          storage_location TEXT, aggregation_flag TEXT, consolidation_flag TEXT,
          purchasing_group TEXT, pac TEXT, material_group TEXT, description TEXT,
          pr_document_type TEXT
        );
        CREATE TABLE IF NOT EXISTS po_records(
          id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_id INTEGER NOT NULL,
          flag TEXT, project_id TEXT, rfq TEXT, sourcing TEXT, location TEXT,
          business TEXT, plant TEXT, pr_number TEXT, pr_creator TEXT,
          pr_creator_name TEXT, pr_value REAL, aggregation_flag TEXT,
          consolidation_flag TEXT, project_start_date TEXT, state TEXT,
          po_number TEXT, po_creator_id TEXT, po_creator TEXT, po_date TEXT,
          gbs_po_flag TEXT, report TEXT, po_count INTEGER,
          purchasing_group TEXT, pac TEXT, material_group TEXT, description TEXT,
          pr_document_type TEXT
        );
        CREATE TABLE IF NOT EXISTS nfa_denied_cases(
          id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_id INTEGER NOT NULL,
          pr_number TEXT, project_id TEXT, status TEXT, task_name TEXT,
          task_owner TEXT, pr_value REAL, po_number TEXT, raw_json TEXT
        );
        CREATE TABLE IF NOT EXISTS dashboard_config(
          config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_pending_snapshot_pr ON pending_tasks(snapshot_id,pr_number);
        CREATE INDEX IF NOT EXISTS idx_pending_pr_creator_lookup ON pending_tasks(pr_number);
        CREATE INDEX IF NOT EXISTS idx_po_snapshot_pr ON po_records(snapshot_id,pr_number);
        CREATE INDEX IF NOT EXISTS idx_po_pr_creator_lookup ON po_records(pr_number);
        CREATE INDEX IF NOT EXISTS idx_pending_pr_snapshot_history ON pending_tasks(pr_number,snapshot_id);
        CREATE INDEX IF NOT EXISTS idx_po_pr_snapshot_history ON po_records(pr_number,snapshot_id);
        CREATE INDEX IF NOT EXISTS idx_pending_snapshot_owner ON pending_tasks(snapshot_id,task_owner);
        CREATE INDEX IF NOT EXISTS idx_pending_snapshot_storage ON pending_tasks(snapshot_id,storage_location);
        CREATE INDEX IF NOT EXISTS idx_pending_snapshot_plant ON pending_tasks(snapshot_id,plant);
        CREATE INDEX IF NOT EXISTS idx_pending_snapshot_creator ON pending_tasks(snapshot_id,pr_creator_name);
        CREATE INDEX IF NOT EXISTS idx_pending_snapshot_stage ON pending_tasks(snapshot_id,step_name);
        CREATE INDEX IF NOT EXISTS idx_po_snapshot_creator ON po_records(snapshot_id,pr_creator_name);
        """)
        ensure_app_meta(c)
        cols=c.columns('snapshot_runs')
        if "file_hash" not in cols:
            c.execute("ALTER TABLE snapshot_runs ADD COLUMN file_hash TEXT")
        if "file_size" not in cols:
            c.execute("ALTER TABLE snapshot_runs ADD COLUMN file_size INTEGER")
        if "file_mtime_ns" not in cols:
            c.execute("ALTER TABLE snapshot_runs ADD COLUMN file_mtime_ns INTEGER")
        for column in ("pending_source_rows","pending_skipped_rows","po_source_rows","po_skipped_rows","nfa_source_rows","nfa_skipped_rows"):
            if column not in cols:
                c.execute(f"ALTER TABLE snapshot_runs ADD COLUMN {column} INTEGER DEFAULT 0")
        po_cols=c.columns('po_records')
        added_po_metadata=False
        for column in ("purchasing_group","pac","material_group","description","pr_document_type"):
            if column not in po_cols:
                c.execute(f"ALTER TABLE po_records ADD COLUMN {column} TEXT")
                added_po_metadata=True
        if added_po_metadata:
            # Existing PO rows cannot be backfilled because these fields were never stored.
            # Invalidate the source signature so a subsequent standalone administrator-side importer run can replace that snapshot.
            c.execute("UPDATE snapshot_runs SET file_hash=NULL,file_size=NULL,file_mtime_ns=NULL")
        ensure_settings(c)
        load_department_mapping(c)
        _ensure_supply_admin_tables(c)
        _ensure_auth_sessions(c, prune_expired=True)
        # Keep one session per employee even when simultaneous login requests
        # race on separate SQL Server connections. Remove legacy duplicates
        # before enforcing this invariant with a filtered unique index.
        sessions=c.execute("SELECT token_hash,employee_key FROM auth_sessions WHERE employee_key IS NOT NULL ORDER BY created_at DESC,token_hash").fetchall()
        seen_employees=set()
        for session in sessions:
            employee_key=str(session['employee_key'] or '').casefold()
            if employee_key in seen_employees:
                c.execute("DELETE FROM auth_sessions WHERE token_hash=?",(session['token_hash'],))
            else:
                seen_employees.add(employee_key)
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_auth_sessions_employee_unique ON auth_sessions(employee_key) WHERE employee_key IS NOT NULL")
        # Email is the login identity; reject ambiguous account resolution.
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_dashboard_users_email_unique ON dashboard_users(email) WHERE email IS NOT NULL AND email<>''")
        # The product policy is one active Super Admin. Enforce it in SQL too,
        # so two concurrent provisioning commands cannot create two admins.
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_dashboard_users_single_active_super_admin ON dashboard_users(role) WHERE active=1 AND role='SUPER_ADMIN'")
    _SCHEMA_READY = True


def verify_database_schema():
    """Check required tables without performing DDL; safe for runtime identities."""
    global _SCHEMA_READY
    required = (
        'snapshot_runs', 'pending_tasks', 'po_records', 'nfa_denied_cases',
        'dashboard_config', 'app_meta', 'config_audit_log', 'auth_sessions',
        'dashboard_users', 'supply_creator_master', 'department_storage_master',
    )
    with db() as c:
        for table in required:
            c.execute(f'SELECT 1 FROM {table} WHERE 1=0')
        from app.database.migrations import assert_schema_current
        assert_schema_current(c)
        if os.getenv('JSW_DATABASE_BACKEND', 'sqlserver').strip().lower() == 'sqlserver':
            required_unique_indexes = (
                ('dbo.auth_sessions', 'idx_auth_sessions_employee_unique'),
                ('dbo.dashboard_users', 'idx_dashboard_users_email_unique'),
                ('dbo.dashboard_users', 'idx_dashboard_users_single_active_super_admin'),
            )
            for table, index in required_unique_indexes:
                found = c.execute(
                    "SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(?) AND name=? AND is_unique=1 AND has_filter=1",
                    (table, index),
                ).fetchone()
                if not found:
                    raise RuntimeError(f'Required concurrency constraint is missing: {index}.')
    _SCHEMA_READY = True


@app.on_event('startup')
def startup_database_schema():
    # The IT migration runner creates schema. Web startup verifies it without DDL.
    if (os.getenv('JSW_ENVIRONMENT', 'local').strip().lower() == 'production' and
            os.getenv('JSW_COOKIE_SECURE', '1').strip().lower() not in {'1', 'true', 'yes', 'on'}):
        raise RuntimeError('Production startup requires JSW_COOKIE_SECURE=1.')
    try:
        verify_database_schema()
    except Exception as exc:
        raise RuntimeError('SQL schema is missing, incomplete, or at the wrong version. Run migrate_database.py using the configured .env connection first.') from exc

@app.get('/api/config-status')
def config_status():
    with db() as c:
        ensure_app_meta(c)
        row=c.execute("SELECT meta_value FROM app_meta WHERE meta_key='config_revision'").fetchone()
        latest_row=c.execute("SELECT id,report_date,imported_at FROM snapshot_runs ORDER BY report_date DESC,id DESC LIMIT 1").fetchone()
        user=_AUTH_USER.get() or {}
        return {
            'config_revision':int(row[0]) if row else 1,
            'latest_snapshot_id':latest_row['id'] if latest_row else None,
            'latest_report_date':latest_row['report_date'] if latest_row else None,
            'latest_imported_at':latest_row['imported_at'] if latest_row else None,
            'user_role':user.get('role'),
            'server_time':datetime.datetime.now().isoformat(timespec='seconds')
        }

@app.get('/api/config-audit')
def config_audit(limit:int=100):
    require_super_admin()
    limit=max(1,min(int(limit or 100),500))
    with db() as c:
        ensure_app_meta(c)
        rows=c.execute(
            "SELECT revision,actor_employee_id,actor_role,action,changed_at,old_value,new_value "
            "FROM config_audit_log ORDER BY id DESC LIMIT ?",(limit,)
        ).fetchall()
        return {'items':[dict(r) for r in rows]}

@app.get('/api/snapshot-status')
def snapshot_status():
    auth_user = _AUTH_USER.get() or {}
    with db() as c:
        row=c.execute('SELECT id,report_date,imported_at FROM snapshot_runs ORDER BY report_date DESC,id DESC LIMIT 1').fetchone()
        if auth_user.get('role') == 'SUPER_ADMIN':
            snapshots=[dict(r) for r in c.execute('SELECT report_date,file_name,imported_at,pending_rows,po_rows,nfa_rows,pending_source_rows,pending_skipped_rows,po_source_rows,po_skipped_rows,nfa_source_rows,nfa_skipped_rows FROM snapshot_runs ORDER BY report_date')]
        else:
            snapshots=[dict(r) for r in c.execute('SELECT id,report_date FROM snapshot_runs ORDER BY report_date')]
    return {'database':'Microsoft SQL Server (central)',
            'latest_report_date':row['report_date'] if row else None,
            'latest_imported_at':row['imported_at'] if row else None,
            'latest_snapshot_id':row['id'] if row else None,
            'snapshots':snapshots}


# -------------------- Supply Administration Centre (interim) --------------------
SUPPLY_PLANT_MASTER = {
    "1007": "Dolvi", "1020": "Dolvi", "1021": "Dolvi",
    "9041": "Dolvi", "9042": "Dolvi", "1029": "Anjar Gujarat", "1811": "Salav"
}

def _ensure_supply_admin_tables(c):
    _ensure_department_master(c)
    if not _SCHEMA_READY:
        c.execute("""CREATE TABLE IF NOT EXISTS supply_creator_master(
            creator_name TEXT PRIMARY KEY COLLATE NOCASE,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            source TEXT NOT NULL DEFAULT 'MANUAL',
            first_seen TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS dashboard_users(
            employee_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT '',
            plant_codes_json TEXT NOT NULL DEFAULT '[]',
            active INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT ''
        )""")
        user_cols=c.columns('dashboard_users')
        if 'email' not in user_cols:
            c.execute("ALTER TABLE dashboard_users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
        c.execute("CREATE INDEX IF NOT EXISTS idx_dashboard_users_email ON dashboard_users(LOWER(email))")
        # Migrate legacy role values in-place. Existing accounts retain their
        # identity, department, plant scope, active state and email.
        c.execute("UPDATE dashboard_users SET role='ALL_DEPARTMENT' WHERE UPPER(TRIM(role))='VIEWER'")
        c.execute("UPDATE dashboard_users SET role='USER_DEPARTMENT' WHERE UPPER(TRIM(role))='DEPARTMENT_USER'")

def _supply_creator_exclusion_sql(alias='pending_tasks.'):
    """Exclude PRs when an inactive creator is either the original creator or
    the current workflow task owner.

    The outer-table reference is always qualified. This is essential: an
    unqualified PR number inside the nested history lookup can bind to the
    inner table and accidentally exclude every PR.
    """
    a=alias or 'pending_tasks.'
    pr=f"{a}pr_number"
    creator=f"{a}pr_creator_name"
    creator_id=f"{a}pr_creator"
    latest_snapshot="(SELECT id FROM snapshot_runs ORDER BY report_date DESC,id DESC LIMIT 1)"
    return f"""NOT EXISTS (
        SELECT 1 FROM supply_creator_master scm
        WHERE scm.status='INACTIVE' AND (
            LOWER(TRIM(COALESCE({creator},'')))=LOWER(TRIM(scm.creator_name))
            OR EXISTS (SELECT 1 FROM pending_tasks histp
                       WHERE histp.pr_number={pr}
                         AND LOWER(TRIM(COALESCE(histp.pr_creator_name,'')))=LOWER(TRIM(scm.creator_name)))
            OR EXISTS (SELECT 1 FROM po_records histo
                       WHERE histo.pr_number={pr}
                         AND LOWER(TRIM(COALESCE(histo.pr_creator_name,'')))=LOWER(TRIM(scm.creator_name)))
            OR EXISTS (SELECT 1 FROM pending_tasks ownerp
                       WHERE ownerp.pr_number={pr}
                         AND ownerp.snapshot_id={latest_snapshot}
                         AND LOWER(TRIM(COALESCE(ownerp.task_owner,'')))=LOWER(TRIM(scm.creator_name)))
            OR (LOWER(TRIM(scm.creator_name))='sagar gupta' AND TRIM(COALESCE({creator_id},''))='01095091')
            OR (LOWER(TRIM(scm.creator_name))='priyanka k yengandalwar' AND TRIM(COALESCE({creator_id},''))='01092322')
        )
    )"""


def _is_supply_creator_excluded(c, pr_number):
    _ensure_supply_admin_tables(c)
    row=c.execute(f"""SELECT 1 FROM pending_tasks p
        WHERE p.pr_number=? AND NOT ({_supply_creator_exclusion_sql('p.')}) LIMIT 1""",(str(pr_number),)).fetchone()
    if row: return True
    row=c.execute(f"""SELECT 1 FROM po_records o
        WHERE o.pr_number=? AND NOT ({_supply_creator_exclusion_sql('o.')}) LIMIT 1""",(str(pr_number),)).fetchone()
    return bool(row)


def _sync_supply_creator_defaults(c):
    row=c.execute("SELECT config_value FROM dashboard_config WHERE config_key='supply_defaults'").fetchone()
    if not row: return
    try: cfg=json.loads(row[0])
    except Exception: cfg={}
    active=[r[0] for r in c.execute("SELECT creator_name FROM supply_creator_master WHERE status='ACTIVE' ORDER BY creator_name COLLATE NOCASE")]
    cfg['creators']=active
    c.execute("UPDATE dashboard_config SET config_value=? WHERE config_key='supply_defaults'",(json.dumps(cfg),))

def _admin_audit(c, action, details):
    user=_AUTH_USER.get() or {}
    ensure_app_meta(c)
    revision=bump_config_revision(c, action, None, details)
    return revision

def _refresh_supply_creator_discovery(c, force=False):
    """Refresh the centrally cached creator list once per imported snapshot."""
    _ensure_supply_admin_tables(c)
    ensure_app_meta(c)
    row=c.execute("SELECT id FROM snapshot_runs ORDER BY report_date DESC,id DESC LIMIT 1").fetchone()
    if not row:
        return 0
    snapshot_id=int(row['id'])
    marker=c.execute("SELECT meta_value FROM app_meta WHERE meta_key='creator_discovery_snapshot_id'").fetchone()
    if not force and marker and str(marker['meta_value'])==str(snapshot_id):
        return 0
    found=[]
    try:
        rows=c.execute("""SELECT DISTINCT creator,plant,storage_location_code,pr_number FROM (
            SELECT TRIM(pr_creator_name) AS creator,TRIM(plant) AS plant,
                   TRIM(storage_location_code) AS storage_location_code,TRIM(pr_number) AS pr_number
            FROM pending_tasks WHERE snapshot_id=?
            UNION ALL
            SELECT TRIM(po.pr_creator_name) AS creator,TRIM(po.plant) AS plant,
                   COALESCE(TRIM(pt.storage_location_code),'') AS storage_location_code,
                   TRIM(po.pr_number) AS pr_number
            FROM po_records po
            LEFT JOIN pending_tasks pt
              ON pt.snapshot_id=po.snapshot_id AND pt.pr_number=po.pr_number
             AND pt.plant=po.plant
            WHERE po.snapshot_id=?
        ) WHERE plant IN (?,?,?,?,?,?,?)
          AND (pr_number LIKE '160%' OR pr_number LIKE '084%')
          AND creator IS NOT NULL AND creator<>''
          AND LOWER(creator) NOT IN ('-','na','n/a','none','null','nan','not specified','not available')""",
            (snapshot_id,snapshot_id,*SUPPLY_PLANT_MASTER.keys())).fetchall()
        _ensure_department_master(c)
        for rr in rows:
            creator=str(rr['creator'] or '').strip()
            if not creator or creator.isdigit(): continue
            if lookup_department(c, rr['plant'], rr['storage_location_code']) == 'Unmapped': continue
            found.append(creator)
        found=sorted(set(found),key=str.casefold)
    except Exception:
        # Do not advance the snapshot marker on failure; retry on next admin load.
        raise
    now=datetime.datetime.now().isoformat(timespec='seconds')
    for name in found:
        c.execute("""INSERT INTO supply_creator_master(creator_name,status,source,first_seen,updated_at)
            VALUES(?,'ACTIVE','ARIBA_DISCOVERY',?,?)
            ON CONFLICT(creator_name) DO UPDATE SET updated_at=excluded.updated_at""",(name,now,now))
    c.execute("""INSERT INTO app_meta(meta_key,meta_value) VALUES('creator_discovery_snapshot_id',?)
        ON CONFLICT(meta_key) DO UPDATE SET meta_value=excluded.meta_value""",(str(snapshot_id),))
    c.commit()
    return len(found)


@app.get('/api/admin/supply/creators')
def admin_supply_creators():
    require_super_admin()
    with db() as c:
        _ensure_supply_admin_tables(c)
        # Only run discovery once when a new Ariba snapshot appears. Reopening
        # Settings reads the persisted master and never rescans the workbook rows.
        discovery_error=False
        try:
            _refresh_supply_creator_discovery(c, force=False)
        except Exception:
            # Keep the saved master usable if a new-snapshot discovery scan fails.
            discovery_error=True
        # Newly discovered qualifying creators are active by default. The only
        # manual action needed is Exclude; this avoids an unnecessary approval step.
        c.execute("UPDATE supply_creator_master SET status='ACTIVE' WHERE status='PENDING'")
        _sync_supply_creator_defaults(c)
        c.commit()
        masters=[dict(r) for r in c.execute(
            "SELECT creator_name,status,source,first_seen,updated_at FROM supply_creator_master ORDER BY creator_name COLLATE NOCASE")]
        return {"items":masters,"discovery_error":discovery_error}


@app.post('/api/admin/supply/creators/refresh')
def admin_refresh_supply_creators():
    require_super_admin()
    with db() as c:
        count=_refresh_supply_creator_discovery(c, force=True)
        c.execute("UPDATE supply_creator_master SET status='ACTIVE' WHERE status='PENDING'")
        _sync_supply_creator_defaults(c)
        c.commit()
        masters=[dict(r) for r in c.execute(
            "SELECT creator_name,status,source,first_seen,updated_at FROM supply_creator_master ORDER BY creator_name COLLATE NOCASE")]
        return {"items":masters,"discovered_count":count}

@app.post('/api/admin/supply/creators')
async def admin_add_supply_creator(request: Request):
    require_super_admin()
    p=await request.json(); name=str(p.get('name','')).strip()
    if not name or len(name)>160: raise HTTPException(400,'Enter a valid creator name.')
    now=datetime.datetime.now().isoformat(timespec='seconds')
    with db() as c:
        _ensure_supply_admin_tables(c)
        c.execute("""INSERT INTO supply_creator_master(creator_name,status,source,first_seen,updated_at)
            VALUES(?,'ACTIVE','MANUAL',?,?) ON CONFLICT(creator_name) DO UPDATE SET status='ACTIVE',updated_at=excluded.updated_at""",(name,now,now))
        _sync_supply_creator_defaults(c); _admin_audit(c,'SUPPLY_CREATOR_ADDED',{'name':name}); c.commit()
    return {"saved":True,"name":name}

@app.patch('/api/admin/supply/creators/{old_name}')
async def admin_update_supply_creator(old_name: str, request: Request):
    require_super_admin()
    p=await request.json(); new_name=str(p.get('name',old_name)).strip(); status=str(p.get('status','ACTIVE')).upper()
    if status not in ('ACTIVE','INACTIVE','PENDING'): raise HTTPException(400,'Invalid creator status.')
    with db() as c:
        _ensure_supply_admin_tables(c)
        row=c.execute("SELECT * FROM supply_creator_master WHERE creator_name=?",(old_name,)).fetchone()
        if not row: raise HTTPException(404,'Creator not found.')
        if new_name!=old_name:
            c.execute("DELETE FROM supply_creator_master WHERE creator_name=?",(old_name,))
            c.execute("""INSERT INTO supply_creator_master(creator_name,status,source,first_seen,updated_at)
                VALUES(?,?,?,?,?)""",(new_name,status,row['source'],row['first_seen'],datetime.datetime.now().isoformat(timespec='seconds')))
        else:
            c.execute("UPDATE supply_creator_master SET status=?,updated_at=? WHERE creator_name=?",(status,datetime.datetime.now().isoformat(timespec='seconds'),old_name))
        _sync_supply_creator_defaults(c); _admin_audit(c,'SUPPLY_CREATOR_UPDATED',{'old_name':old_name,'new_name':new_name,'status':status}); c.commit()
    return {"saved":True}

@app.get('/api/admin/users')
def admin_list_users():
    require_super_admin()
    with db() as c:
        _ensure_supply_admin_tables(c)
        rows=c.execute("SELECT employee_id,display_name,role,department,plant_codes_json,active,updated_at,email FROM dashboard_users ORDER BY LOWER(email)").fetchall()
        return [{'email':r['email'] or r['employee_id'],'display_name':r['display_name'],'role':r['role'],'department':r['department'],'plant_codes':json.loads(r['plant_codes_json']),'active':bool(r['active']),'updated_at':r['updated_at']} for r in rows]

@app.post('/api/admin/users')
async def admin_save_user(request: Request):
    require_super_admin()
    p=await request.json()
    email=str(p.get('email','')).strip().lower()
    role=normalize_role(p.get('role',''))
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email): raise HTTPException(400,'Enter a valid JSW company email ID.')
    if role not in ('USER_DEPARTMENT','ALL_DEPARTMENT'): raise HTTPException(400,'Employee access supports only USER DEPARTMENT and ALL DEPARTMENT. The single SUPER ADMIN is provisioned separately.')
    # Employee access is department-based, not individually plant-assigned.
    plants=list(SUPPLY_PLANT_MASTER)
    department=str(p.get('department','')).strip()
    if role=='USER_DEPARTMENT' and not department: raise HTTPException(400,'Department User requires a department.')
    if role=='USER_DEPARTMENT':
        with db() as master_conn:
            _ensure_department_master(master_conn)
            approved={str(r[0]).strip().casefold() for r in master_conn.execute("SELECT DISTINCT department FROM department_storage_master WHERE mapping_status='CONFIRMED'")}
        if department.casefold() not in approved: raise HTTPException(400,'Select a department from the approved Supply department master.')
    if role=='ALL_DEPARTMENT': department=''
    # Both employee roles cover all configured plants; department users are
    # constrained by their approved department mapping at query time.
    now=datetime.datetime.now().isoformat(timespec='seconds')
    account_key=email
    with db() as c:
        _ensure_supply_admin_tables(c)
        existing=c.execute("SELECT employee_id,role FROM dashboard_users WHERE LOWER(TRIM(email))=LOWER(?) LIMIT 1",(email,)).fetchone()
        if existing and str(existing['role']).upper()=='SUPER_ADMIN':
            raise HTTPException(400,'The primary Super Admin account is managed separately and cannot be changed here.')
        account_key=str(existing['employee_id']) if existing else email
        c.execute("""INSERT INTO dashboard_users(employee_id,display_name,role,department,plant_codes_json,active,updated_at,email)
            VALUES(?,?,?,?,?,1,?,?) ON CONFLICT(employee_id) DO UPDATE SET display_name=excluded.display_name,
            role=excluded.role,department=excluded.department,plant_codes_json=excluded.plant_codes_json,
            email=excluded.email,active=1,updated_at=excluded.updated_at""",
            (account_key,str(p.get('display_name','')).strip(),role,department,json.dumps(plants),now,email))
        # Any access edit revokes the user's existing browser session. They must
        # authenticate again and receive the newly published role/scope.
        _ensure_auth_sessions(c)
        c.execute("DELETE FROM auth_sessions WHERE LOWER(TRIM(employee_key)) IN (LOWER(?),LOWER(?))", (account_key, email))
        _admin_audit(c,'DASHBOARD_USER_SAVED',{'email':email,'role':role,'department':department,'plants':plants}); c.commit()
    return {"saved":True,"email":email,"role":role,"plant_codes":plants,"session_revoked":True}

@app.post('/api/admin/users/{employee_id}/deactivate')
def admin_deactivate_user(employee_id: str):
    require_super_admin()
    with db() as c:
        _ensure_supply_admin_tables(c)
        target=c.execute("SELECT employee_id,email,role FROM dashboard_users WHERE employee_id=? OR LOWER(TRIM(email))=LOWER(?) LIMIT 1",(employee_id,employee_id)).fetchone()
        if target and str(target['role']).upper()=='SUPER_ADMIN':
            raise HTTPException(400,'The primary Super Admin cannot be deactivated from Employee Access Management.')
        c.execute("UPDATE dashboard_users SET active=0,updated_at=? WHERE employee_id=? OR LOWER(TRIM(email))=LOWER(?)",(datetime.datetime.now().isoformat(timespec='seconds'),employee_id,employee_id))
        _ensure_auth_sessions(c)
        if target:
            c.execute("DELETE FROM auth_sessions WHERE LOWER(TRIM(employee_key)) IN (LOWER(?),LOWER(?))",
                      (target['employee_id'],target['email']))
        _admin_audit(c,'DASHBOARD_USER_DEACTIVATED',{'email':target['email'] if target else employee_id}); c.commit()
    return {"saved":True,"session_revoked":True}

@app.get('/api/admin/audit')
def admin_supply_audit():
    require_super_admin()
    with db() as c:
        _ensure_supply_admin_tables(c); ensure_app_meta(c)
        rows=c.execute("SELECT actor_employee_id,actor_role,action,changed_at,new_value FROM config_audit_log ORDER BY id DESC LIMIT 100").fetchall()
        return [dict(r) for r in rows]
