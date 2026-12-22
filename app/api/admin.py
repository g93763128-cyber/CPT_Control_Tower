"""Super Admin employee access and configuration audit endpoints."""
from __future__ import annotations

import datetime
import json
import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.auth.permissions import normalize_role
from app.database.sqlserver import db

router = APIRouter(tags=["admin"])


class AdminUserOut(BaseModel):
    email: str
    display_name: str | None = None
    role: str
    department: str | None = None
    plant_codes: list[str]
    active: bool
    updated_at: str | None = None


class AuditLogEntry(BaseModel):
    actor_employee_id: str | None = None
    actor_role: str | None = None
    action: str | None = None
    changed_at: str | None = None
    new_value: str | None = None


def _legacy():
    # Lazy import avoids circular imports while reusing shared RBAC/audit helpers.
    from app import legacy
    return legacy


@router.get("/api/admin/users", response_model=list[AdminUserOut])
def admin_list_users():
    leg = _legacy()
    leg.require_super_admin()
    with db() as c:
        leg._ensure_supply_admin_tables(c)
        rows = c.execute(
            "SELECT employee_id,display_name,role,department,plant_codes_json,active,updated_at,email "
            "FROM dashboard_users ORDER BY LOWER(email)"
        ).fetchall()
        return [
            {
                "email": r["email"] or r["employee_id"],
                "display_name": r["display_name"],
                "role": r["role"],
                "department": r["department"],
                "plant_codes": json.loads(r["plant_codes_json"]),
                "active": bool(r["active"]),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]


@router.post("/api/admin/users")
async def admin_save_user(request: Request):
    leg = _legacy()
    leg.require_super_admin()
    p = await request.json()
    email = str(p.get("email", "")).strip().lower()
    role = normalize_role(p.get("role", ""))
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(400, "Enter a valid JSW company email ID.")
    if role not in ("USER_DEPARTMENT", "ALL_DEPARTMENT"):
        raise HTTPException(
            400,
            "Employee access supports only USER DEPARTMENT and ALL DEPARTMENT. The single SUPER ADMIN is provisioned separately.",
        )
    plants = list(leg.SUPPLY_PLANT_MASTER)
    department = str(p.get("department", "")).strip()
    if role == "USER_DEPARTMENT" and not department:
        raise HTTPException(400, "Department User requires a department.")
    if role == "USER_DEPARTMENT":
        with db() as master_conn:
            leg._ensure_department_master(master_conn)
            approved = {
                str(r[0]).strip().casefold()
                for r in master_conn.execute(
                    "SELECT DISTINCT department FROM department_storage_master WHERE mapping_status='CONFIRMED'"
                )
            }
        if department.casefold() not in approved:
            raise HTTPException(400, "Select a department from the approved Supply department master.")
    if role == "ALL_DEPARTMENT":
        department = ""
    now = datetime.datetime.now().isoformat(timespec="seconds")
    with db() as c:
        leg._ensure_supply_admin_tables(c)
        existing = c.execute(
            "SELECT employee_id,role FROM dashboard_users WHERE LOWER(TRIM(email))=LOWER(?) LIMIT 1",
            (email,),
        ).fetchone()
        if existing and str(existing["role"]).upper() == "SUPER_ADMIN":
            raise HTTPException(400, "The primary Super Admin account is managed separately and cannot be changed here.")
        account_key = str(existing["employee_id"]) if existing else email
        c.execute(
            """INSERT INTO dashboard_users(employee_id,display_name,role,department,plant_codes_json,active,updated_at,email)
               VALUES(?,?,?,?,?,1,?,?) ON CONFLICT(employee_id) DO UPDATE SET display_name=excluded.display_name,
               role=excluded.role,department=excluded.department,plant_codes_json=excluded.plant_codes_json,
               email=excluded.email,active=1,updated_at=excluded.updated_at""",
            (account_key, str(p.get("display_name", "")).strip(), role, department, json.dumps(plants), now, email),
        )
        leg._ensure_auth_sessions(c)
        c.execute(
            "DELETE FROM auth_sessions WHERE LOWER(TRIM(employee_key)) IN (LOWER(?),LOWER(?))",
            (account_key, email),
        )
        leg._admin_audit(c, "DASHBOARD_USER_SAVED", {"email": email, "role": role, "department": department, "plants": plants})
        c.commit()
    return {"saved": True, "email": email, "role": role, "plant_codes": plants, "session_revoked": True}


@router.post("/api/admin/users/{employee_id}/deactivate")
def admin_deactivate_user(employee_id: str):
    leg = _legacy()
    leg.require_super_admin()
    with db() as c:
        leg._ensure_supply_admin_tables(c)
        target = c.execute(
            "SELECT employee_id,email,role FROM dashboard_users WHERE employee_id=? OR LOWER(TRIM(email))=LOWER(?) LIMIT 1",
            (employee_id, employee_id),
        ).fetchone()
        if target and str(target["role"]).upper() == "SUPER_ADMIN":
            raise HTTPException(400, "The primary Super Admin cannot be deactivated from Employee Access Management.")
        c.execute(
            "UPDATE dashboard_users SET active=0,updated_at=? WHERE employee_id=? OR LOWER(TRIM(email))=LOWER(?)",
            (datetime.datetime.now().isoformat(timespec="seconds"), employee_id, employee_id),
        )
        leg._ensure_auth_sessions(c)
        if target:
            c.execute(
                "DELETE FROM auth_sessions WHERE LOWER(TRIM(employee_key)) IN (LOWER(?),LOWER(?))",
                (target["employee_id"], target["email"]),
            )
        leg._admin_audit(c, "DASHBOARD_USER_DEACTIVATED", {"email": target["email"] if target else employee_id})
        c.commit()
    return {"saved": True, "session_revoked": True}


@router.post("/api/admin/users/{employee_id}/activate")
def admin_activate_user(employee_id: str):
    leg = _legacy()
    leg.require_super_admin()
    with db() as c:
        leg._ensure_supply_admin_tables(c)
        target = c.execute(
            "SELECT employee_id,email,role FROM dashboard_users WHERE employee_id=? OR LOWER(TRIM(email))=LOWER(?) LIMIT 1",
            (employee_id, employee_id),
        ).fetchone()
        if not target:
            raise HTTPException(404, "Employee account not found.")
        c.execute(
            "UPDATE dashboard_users SET active=1,updated_at=? WHERE employee_id=? OR LOWER(TRIM(email))=LOWER(?)",
            (datetime.datetime.now().isoformat(timespec="seconds"), employee_id, employee_id),
        )
        leg._admin_audit(c, "DASHBOARD_USER_REACTIVATED", {"email": target["email"] or employee_id})
        c.commit()
    return {"saved": True}


@router.post("/api/admin/users/{employee_id}/delete")
@router.delete("/api/admin/users/{employee_id}")
def admin_delete_user(employee_id: str):
    leg = _legacy()
    leg.require_super_admin()
    with db() as c:
        leg._ensure_supply_admin_tables(c)
        target = c.execute(
            "SELECT employee_id,email,role FROM dashboard_users WHERE employee_id=? OR LOWER(TRIM(email))=LOWER(?) LIMIT 1",
            (employee_id, employee_id),
        ).fetchone()
        if not target:
            raise HTTPException(404, "Employee account not found.")
        if str(target["role"]).upper() == "SUPER_ADMIN":
            raise HTTPException(400, "The primary Super Admin cannot be removed from Employee Access Management.")
        leg._ensure_auth_sessions(c)
        c.execute(
            "DELETE FROM auth_sessions WHERE LOWER(TRIM(employee_key)) IN (LOWER(?),LOWER(?))",
            (target["employee_id"], target["email"]),
        )
        c.execute(
            "DELETE FROM dashboard_users WHERE employee_id=? OR LOWER(TRIM(email))=LOWER(?)",
            (employee_id, employee_id),
        )
        leg._admin_audit(c, "DASHBOARD_USER_DELETED", {"email": target["email"] or employee_id})
        c.commit()
    return {"deleted": True, "session_revoked": True}


@router.get("/api/admin/audit", response_model=list[AuditLogEntry])
def admin_supply_audit():
    leg = _legacy()
    leg.require_super_admin()
    with db() as c:
        leg._ensure_supply_admin_tables(c)
        leg.ensure_app_meta(c)
        rows = c.execute(
            "SELECT actor_employee_id,actor_role,action,changed_at,new_value "
            "FROM config_audit_log ORDER BY id DESC LIMIT 100"
        ).fetchall()
        return [dict(r) for r in rows]
