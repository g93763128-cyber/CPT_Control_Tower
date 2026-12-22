"""Authentication, session lifecycle, and role-context helpers.

Supports two auth providers via JSW_AUTH_PROVIDER:
- 'local' (default outside production): hides/bypasses JSW LDAP/AD for local
  SQL Server testing on the same device. Pre-provisioned active users in
  dbo.dashboard_users can sign in directly.
- 'ldap' (required in production): binds against JSW Active Directory via LDAPS
  and maps the verified identity to dbo.dashboard_users.
"""
from __future__ import annotations

import contextvars
import datetime
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from typing import Any

from fastapi import HTTPException

from app.auth.permissions import normalize_role
from app.core.config import PLANT_GROUPS, settings
from app.database.sqlserver import UniqueConstraintError, db

_auth_logger = logging.getLogger("jsw_prpo.auth")

# Load LDAP authentication once at startup; keep import failures isolated so
# local testing mode works even if ldap3 is not needed.
_LDAP_IMPORT_ERROR: Exception | None = None
try:
    from app.auth.ldap_auth import LDAPAuthenticationError
    from app.auth.ldap_auth import authenticate as _ldap_authenticate
except Exception as _ldap_exc:
    _LDAP_IMPORT_ERROR = _ldap_exc

    class LDAPAuthenticationError(Exception):
        pass

    def _ldap_authenticate(email: str, password: str):
        raise LDAPAuthenticationError(
            "LDAP authentication module could not be loaded. Check server dependencies and application logs."
        ) from _LDAP_IMPORT_ERROR


AUTH_USER: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("jsw_auth_user", default=None)

SESSION_NETWORK_TIMEOUT_SECONDS = 5 * 60
SESSION_IDLE_TIMEOUT_SECONDS = 30 * 60
SESSION_HEARTBEAT_INTERVAL_SECONDS = 30
LOGIN_WINDOW_SECONDS = 300
LOGIN_MAX_ATTEMPTS = 8
LOGIN_MAX_IP_ATTEMPTS = 40
_LOGIN_ATTEMPTS: dict[tuple[str, str], list[float]] = {}
_LOGIN_ATTEMPTS_LOCK = threading.Lock()

ALL_PLANT_CODES = [code for codes in PLANT_GROUPS.values() for code in codes]


def now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def get_auth_provider() -> str:
    env = os.getenv("JSW_ENVIRONMENT", settings.environment).strip().lower()
    default = "ldap" if env == "production" else "local"
    return os.getenv("JSW_AUTH_PROVIDER", default).strip().lower()


def is_ldap_active() -> bool:
    return get_auth_provider() == "ldap"


def get_current_user() -> dict[str, Any] | None:
    return AUTH_USER.get()


def require_super_admin() -> dict[str, Any]:
    user = AUTH_USER.get()
    if not user or normalize_role(user.get("role")) != "SUPER_ADMIN":
        raise HTTPException(status_code=403, detail="Super Admin permission required.")
    return user


def check_rate_limit(ad_email: str, client_ip: str) -> tuple[tuple[str, str], tuple[str, str]]:
    attempt_key = ("account", ad_email.casefold())
    ip_key = ("ip", client_ip)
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
            for key, _ in oldest[: len(_LOGIN_ATTEMPTS) - 8_000]:
                _LOGIN_ATTEMPTS.pop(key, None)
        if (
            len(_LOGIN_ATTEMPTS.get(attempt_key, [])) >= LOGIN_MAX_ATTEMPTS
            or len(_LOGIN_ATTEMPTS.get(ip_key, [])) >= LOGIN_MAX_IP_ATTEMPTS
        ):
            raise HTTPException(status_code=429, detail="Too many sign-in attempts. Try again in a few minutes.")
        _LOGIN_ATTEMPTS.setdefault(attempt_key, []).append(now_mono)
        _LOGIN_ATTEMPTS.setdefault(ip_key, []).append(now_mono)
    return attempt_key, ip_key


def clear_rate_limit(attempt_key: tuple[str, str], ip_key: tuple[str, str]) -> None:
    with _LOGIN_ATTEMPTS_LOCK:
        _LOGIN_ATTEMPTS.pop(attempt_key, None)
        _LOGIN_ATTEMPTS.pop(ip_key, None)


def prune_expired_sessions(c, now: datetime.datetime | None = None) -> None:
    now = now or now_utc()
    network_cutoff = (now - datetime.timedelta(seconds=SESSION_NETWORK_TIMEOUT_SECONDS)).isoformat()
    idle_cutoff = (now - datetime.timedelta(seconds=SESSION_IDLE_TIMEOUT_SECONDS)).isoformat()
    c.execute(
        "DELETE FROM auth_sessions WHERE expires_at<=? OR COALESCE(last_seen_at,created_at) < ? OR COALESCE(last_activity_at,created_at) < ?",
        (now.isoformat(), network_cutoff, idle_cutoff),
    )


def read_auth_user(token: str, *, touch_activity: bool = False, touch_heartbeat: bool = False) -> dict[str, Any] | None:
    if not token:
        return None
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = now_utc()
    network_cutoff = (now - datetime.timedelta(seconds=SESSION_NETWORK_TIMEOUT_SECONDS)).isoformat()
    idle_cutoff = (now - datetime.timedelta(seconds=SESSION_IDLE_TIMEOUT_SECONDS)).isoformat()
    with db() as c:
        row = c.execute(
            "SELECT user_json,last_seen_at,last_activity_at,expires_at FROM auth_sessions WHERE token_hash=?",
            (digest,),
        ).fetchone()
        if not row:
            return None
        if (
            str(row["expires_at"] or "") <= now.isoformat()
            or str(row["last_seen_at"] or "") < network_cutoff
            or str(row["last_activity_at"] or "") < idle_cutoff
        ):
            c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (digest,))
            c.commit()
            return None
        try:
            user = json.loads(row["user_json"])
        except Exception:
            return None

        # The employee registry is authoritative. A role, department, plant-scope,
        # or active-status change invalidates the old session on its next request.
        employee_id = str(user.get("employeeId") or "").strip()
        email = str(user.get("email") or "").strip().lower()
        account = c.execute(
            "SELECT employee_id,role,department,plant_codes_json,active,email FROM dashboard_users "
            "WHERE LOWER(TRIM(employee_id))=LOWER(TRIM(?)) OR LOWER(TRIM(email))=LOWER(TRIM(?)) LIMIT 1",
            (employee_id, email),
        ).fetchone()
        if not account or not bool(account["active"]):
            c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (digest,))
            c.commit()
            return None
        try:
            current_plants = json.loads(account["plant_codes_json"] or "[]")
        except Exception:
            current_plants = []
        current_role = str(account["role"]).upper()
        scope_changed = current_role == "USER_DEPARTMENT" and str(account["department"] or "") != str(
            user.get("department") or ""
        )
        plant_scope_changed = current_role != "SUPER_ADMIN" and sorted(map(str, current_plants)) != sorted(
            map(str, user.get("plantCodes") or [])
        )
        if current_role != str(user.get("role") or "").upper() or scope_changed or plant_scope_changed:
            c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (digest,))
            c.commit()
            return None

        stamp = now.isoformat()
        if touch_heartbeat:
            c.execute("UPDATE auth_sessions SET last_seen_at=? WHERE token_hash=?", (stamp, digest))
            c.commit()
        elif touch_activity:
            c.execute(
                "UPDATE auth_sessions SET last_seen_at=?,last_activity_at=? WHERE token_hash=?",
                (stamp, stamp, digest),
            )
            c.commit()
        return user


def find_dashboard_account(identity, ad_email: str):
    with db() as c:
        email_candidates = [
            ad_email,
            identity.email,
            *(x for x in (identity.identities or []) if "@" in str(x)),
        ]
        seen: set[str] = set()
        for candidate in email_candidates:
            candidate = str(candidate or "").strip()
            if not candidate or candidate.casefold() in seen:
                continue
            seen.add(candidate.casefold())
            row = c.execute(
                """SELECT employee_id,display_name,role,department,plant_codes_json,active,email
                   FROM dashboard_users
                   WHERE LOWER(TRIM(email))=LOWER(TRIM(?))
                   LIMIT 1""",
                (candidate,),
            ).fetchone()
            if row:
                return row
        employee_candidates = [identity.employee_no, identity.username, *list(identity.identities or [])]
        seen.clear()
        for candidate in employee_candidates:
            candidate = str(candidate or "").strip()
            if not candidate or candidate.casefold() in seen:
                continue
            seen.add(candidate.casefold())
            row = c.execute(
                """SELECT employee_id,display_name,role,department,plant_codes_json,active,email
                   FROM dashboard_users
                   WHERE LOWER(TRIM(employee_id))=LOWER(TRIM(?))
                   LIMIT 1""",
                (candidate,),
            ).fetchone()
            if row:
                return row
    return None


def find_local_account(login_identifier: str):
    """Look up a pre-provisioned user in SQL Server for local testing mode."""
    ident = str(login_identifier or "").strip()
    if not ident:
        return None
    with db() as c:
        return c.execute(
            """SELECT employee_id,display_name,role,department,plant_codes_json,active,email
               FROM dashboard_users
               WHERE LOWER(TRIM(email))=LOWER(TRIM(?))
                  OR LOWER(TRIM(employee_id))=LOWER(TRIM(?))
               LIMIT 1""",
            (ident, ident),
        ).fetchone()


def build_account_payload(account_row, *, display_name_fallback: str = "", email_fallback: str = "", auth_provider_label: str) -> dict[str, Any]:
    try:
        assigned_plants = json.loads(account_row["plant_codes_json"] or "[]")
    except Exception:
        assigned_plants = []
    role = normalize_role(account_row["role"])
    if role not in ("SUPER_ADMIN", "USER_DEPARTMENT", "ALL_DEPARTMENT"):
        raise HTTPException(status_code=403, detail="Your Control Tower role is invalid. Contact the administrator.")
    if role == "SUPER_ADMIN":
        assigned_plants = list(ALL_PLANT_CODES)
    return {
        "role": role,
        "employeeId": str(account_row["employee_id"]),
        "plant": "ALL" if role == "SUPER_ADMIN" else (assigned_plants[0] if assigned_plants else ""),
        "plantCode": assigned_plants[0] if assigned_plants else "",
        "plantCodes": assigned_plants,
        "department": "ALL" if role in ("SUPER_ADMIN", "ALL_DEPARTMENT") else str(account_row["department"] or ""),
        "displayName": str(account_row["display_name"] or display_name_fallback),
        "email": str(account_row["email"] or email_fallback),
        "authProvider": auth_provider_label,
    }


def create_auth_session(account: dict[str, Any], digest: str, employee_key: str, now: datetime.datetime, stamp: str) -> None:
    network_cutoff = (now - datetime.timedelta(seconds=SESSION_NETWORK_TIMEOUT_SECONDS)).isoformat()
    idle_cutoff = (now - datetime.timedelta(seconds=SESSION_IDLE_TIMEOUT_SECONDS)).isoformat()
    with db() as c:
        # Keep a lock held by another dashboard request from leaving sign-in
        # pending indefinitely. SQL Server resets this when the pooled handle is
        # returned, and we also reset it explicitly below.
        c.execute("SET LOCK_TIMEOUT 5000")
        try:
            # A nonblocking read lets us reject a currently active session
            # without first trying to delete/lock its row (heartbeats update it).
            existing = c.execute(
                "SELECT expires_at,last_seen_at,last_activity_at,created_at "
                "FROM auth_sessions WITH (NOLOCK) WHERE employee_key=?",
                (employee_key,),
            ).fetchone()
            if existing:
                expires_at = str(existing["expires_at"] or "")
                last_seen = str(existing["last_seen_at"] or existing["created_at"] or "")
                last_activity = str(existing["last_activity_at"] or existing["created_at"] or "")
                if expires_at > now.isoformat() and last_seen >= network_cutoff and last_activity >= idle_cutoff:
                    raise HTTPException(
                        status_code=409,
                        detail="This account already has an active Control Tower session on another browser or device. Log out there, or wait for the session to expire.",
                    )

            c.execute("BEGIN IMMEDIATE")
            if existing:
                # The key predicate uses the employee unique index; cleanup is
                # limited to this account instead of scanning every session.
                c.execute("DELETE FROM auth_sessions WHERE employee_key=?", (employee_key,))
            try:
                c.execute(
                    "INSERT INTO auth_sessions(token_hash,user_json,expires_at,created_at,employee_key,last_seen_at,last_activity_at) VALUES(?,?,?,?,?,?,?)",
                    (
                        digest,
                        json.dumps(account),
                        (now + datetime.timedelta(hours=8)).isoformat(),
                        stamp,
                        employee_key,
                        stamp,
                        stamp,
                    ),
                )
            except UniqueConstraintError as exc:
                c.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="This account already has an active Control Tower session. Log out there, or wait for the session to expire.",
                ) from exc
            c.commit()
        finally:
            try:
                c.execute("SET LOCK_TIMEOUT -1")
            except Exception:
                c.rollback()


def delete_auth_session(token: str) -> None:
    if not token:
        return
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with db() as c:
        c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (digest,))
        c.commit()


def verify_local_test_password(password: str) -> bool:
    if not password:
        return False
    expected = os.getenv("JSW_LOCAL_TEST_PASSWORD", settings.local_test_password or "")
    if expected:
        return hmac.compare_digest(password, expected)
    return True


def authenticate_ldap_sync(ad_email: str, password: str):
    if _LDAP_IMPORT_ERROR is not None:
        _auth_logger.exception("LDAP authentication module import failed", exc_info=_LDAP_IMPORT_ERROR)
    return _ldap_authenticate(ad_email, password)


def new_session_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return token, digest
