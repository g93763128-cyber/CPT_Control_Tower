"""Authentication API endpoints (local testing mode and JSW LDAPS production mode)."""
from __future__ import annotations

import os
import logging
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.database.sqlserver import DatabaseConfigurationError, DatabaseError

from app.auth.service import (
    LDAPAuthenticationError,
    SESSION_HEARTBEAT_INTERVAL_SECONDS,
    SESSION_IDLE_TIMEOUT_SECONDS,
    SESSION_NETWORK_TIMEOUT_SECONDS,
    authenticate_ldap_sync,
    build_account_payload,
    check_rate_limit,
    clear_rate_limit,
    create_auth_session,
    delete_auth_session,
    find_dashboard_account,
    find_local_account,
    get_auth_provider,
    new_session_token,
    now_utc,
    read_auth_user,
    verify_local_test_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])
_auth_logger = logging.getLogger("jsw_prpo.auth")


@router.get("/config")
def auth_config():
    provider = get_auth_provider()
    return {
        "authProvider": provider,
        "ldapEnabled": provider == "ldap",
    }


@router.post("/login")
async def auth_login(request: Request):
    if int(request.headers.get("content-length") or 0) > 16_384:
        raise HTTPException(status_code=413, detail="Login request is too large.")
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid login request.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid login request.")

    ad_email = str(payload.get("username", "")).strip()
    password = str(payload.get("password", ""))
    client_ip = request.client.host if request.client else "unknown"
    attempt_key, ip_key = check_rate_limit(ad_email, client_ip)

    provider = get_auth_provider()
    env = os.getenv("JSW_ENVIRONMENT", "local").strip().lower()

    if provider == "ldap":
        ldap_started = time.perf_counter()
        _auth_logger.info("LDAP sign-in started")
        try:
            identity = await run_in_threadpool(authenticate_ldap_sync, ad_email, password)
        except LDAPAuthenticationError as exc:
            message = str(exc)
            status = (
                503
                if any(
                    term in message.lower()
                    for term in (
                        "connect",
                        "configuration",
                        "disabled",
                        "could not be loaded",
                        "dependency",
                        "temporarily unavailable",
                    )
                )
                else 401
            )
            # Log the reason category for operators without logging the entered
            # username or password. The browser still receives the generic 401.
            _auth_logger.warning("LDAP sign-in rejected status=%s reason=%s", status, message)
            if status == 401:
                raise HTTPException(
                    status_code=401,
                    detail="Sign-in failed. Check your credentials or contact the administrator.",
                ) from exc
            raise HTTPException(status_code=status, detail="Directory authentication is temporarily unavailable.") from exc
        except Exception as exc:
            _auth_logger.exception("LDAP authentication handler failed")
            raise HTTPException(status_code=503, detail="JSW directory authentication is temporarily unavailable.") from exc

        _auth_logger.info("LDAP bind succeeded duration_ms=%.1f", (time.perf_counter() - ldap_started) * 1000)
        clear_rate_limit(attempt_key, ip_key)
        account_lookup_started = time.perf_counter()
        _auth_logger.info("SQL dashboard account lookup started")
        try:
            account_row = await run_in_threadpool(find_dashboard_account, identity, ad_email)
        except (DatabaseConfigurationError, DatabaseError) as exc:
            _auth_logger.exception(
                "SQL dashboard account lookup failed after %.1f ms",
                (time.perf_counter() - account_lookup_started) * 1000,
            )
            raise HTTPException(
                status_code=503,
                detail="SQL Server is temporarily unavailable during sign-in. Please retry; if this continues, contact IT.",
            ) from exc
        _auth_logger.info(
            "SQL dashboard account lookup finished duration_ms=%.1f found=%s active=%s",
            (time.perf_counter() - account_lookup_started) * 1000,
            bool(account_row),
            bool(account_row and account_row["active"]),
        )
        if not account_row or not bool(account_row["active"]):
            return JSONResponse(
                {
                    "authenticated": True,
                    "accessAssigned": False,
                    "message": "JSW authentication successful. Control Tower access has not yet been assigned. Please contact the Control Tower administrator.",
                }
            )
        account = build_account_payload(
            account_row,
            display_name_fallback=identity.display_name or identity.username,
            email_fallback=identity.email or "",
            auth_provider_label="JSW Active Directory",
        )
    elif provider == "local":
        if env == "production":
            raise HTTPException(
                status_code=503,
                detail="Local testing authentication cannot be used in production. Configure JSW_AUTH_PROVIDER=ldap.",
            )
        if not ad_email or not verify_local_test_password(password):
            raise HTTPException(status_code=401, detail="Sign-in failed. Check your credentials or contact the administrator.")
        account_row = await run_in_threadpool(find_local_account, ad_email)
        if not account_row or not bool(account_row["active"]):
            raise HTTPException(
                status_code=401,
                detail="User is not provisioned or is inactive in SQL Server (dbo.dashboard_users).",
            )
        clear_rate_limit(attempt_key, ip_key)
        account = build_account_payload(
            account_row,
            display_name_fallback=ad_email,
            email_fallback=ad_email,
            auth_provider_label="Local Testing Mode",
        )
    else:
        raise HTTPException(
            status_code=503,
            detail="Unsupported authentication provider. Set JSW_AUTH_PROVIDER to 'local' or 'ldap'.",
        )

    token, digest = new_session_token()
    now = now_utc()
    stamp = now.isoformat()
    employee_key = str(account.get("employeeId") or account.get("email") or "").strip().casefold()
    if not employee_key:
        raise HTTPException(status_code=403, detail="Your account has no valid employee identity. Contact the administrator.")

    session_started = time.perf_counter()
    if provider == "ldap":
        _auth_logger.info("SQL session creation started")
    try:
        await run_in_threadpool(create_auth_session, account, digest, employee_key, now, stamp)
    except (DatabaseConfigurationError, DatabaseError) as exc:
        _auth_logger.error("SQL session creation failed after %.1f ms", (time.perf_counter() - session_started) * 1000)
        raise HTTPException(
            status_code=503,
            detail="SQL Server is temporarily blocking sign-in session creation. Please retry shortly; if it continues, ask IT to check blocking on dbo.auth_sessions.",
        ) from exc
    if provider == "ldap":
        _auth_logger.info("SQL session creation finished duration_ms=%.1f", (time.perf_counter() - session_started) * 1000)
    response = JSONResponse({"authenticated": True, "user": account})
    clear_rate_limit(attempt_key, ip_key)
    cookie_secure = os.getenv("JSW_COOKIE_SECURE", "1" if env == "production" else "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    response.set_cookie(
        "jsw_prpo_session",
        token,
        httponly=True,
        samesite="lax",
        secure=cookie_secure,
        max_age=8 * 60 * 60,
        path="/",
    )
    return response


@router.get("/me")
def auth_me(request: Request):
    user = read_auth_user(request.cookies.get("jsw_prpo_session", ""), touch_activity=True)
    if not user:
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
    return {"authenticated": True, "user": user}


@router.post("/activity")
def auth_activity(request: Request):
    user = read_auth_user(request.cookies.get("jsw_prpo_session", ""), touch_activity=True)
    if not user:
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
    return {"active": True}


@router.post("/heartbeat")
def auth_heartbeat(request: Request):
    user = read_auth_user(request.cookies.get("jsw_prpo_session", ""), touch_heartbeat=True)
    if not user:
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
    return {
        "active": True,
        "heartbeat_interval_seconds": SESSION_HEARTBEAT_INTERVAL_SECONDS,
        "network_timeout_seconds": SESSION_NETWORK_TIMEOUT_SECONDS,
        "idle_timeout_seconds": SESSION_IDLE_TIMEOUT_SECONDS,
    }


@router.post("/logout")
def auth_logout(request: Request):
    token = request.cookies.get("jsw_prpo_session", "")
    delete_auth_session(token)
    response = JSONResponse({"logged_out": True})
    response.delete_cookie("jsw_prpo_session", path="/")
    return response
