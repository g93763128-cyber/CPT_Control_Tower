#!/usr/bin/env python3
"""Provision the single initial Super Admin directly in central SQL Server.

Run on the approved application server after IT has configured its private .env.
No password is stored; AD continues to authenticate the employee.
"""
from __future__ import annotations
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys

BASE_DIR = Path(__file__).resolve().parent
PLANTS = ["1007", "1020", "1021", "9041", "9042", "1029", "1811"]


def main() -> int:
    try:
        from dotenv import load_dotenv
        # Values injected by the service manager or IT take precedence over .env.
        load_dotenv(BASE_DIR / ".env", override=False)
    except ImportError:
        pass
    parser = argparse.ArgumentParser(description="Provision the initial JSW Control Tower Super Admin in SQL Server.")
    parser.add_argument(
        "--email",
        default="gourav.kulaste@jsw.in",
        help="Registered JSW AD email for the initial Super Admin (default: gourav.kulaste@jsw.in).",
    )
    args = parser.parse_args()
    email = args.email.strip().lower()
    if not re.fullmatch(r"[^\s@]+@jsw\.in", email, flags=re.IGNORECASE):
        print("ERROR: Enter a valid JSW AD email address ending in @jsw.in.")
        return 2

    try:
        from app.core.config import validate_production_settings
        validate_production_settings()
        from app.database.migrations import ensure_latest_schema
        ensure_latest_schema()
        from app.database.sqlserver import connect
        c = connect()
        try:
            other_admins = c.execute(
                "SELECT email FROM dashboard_users WHERE UPPER(role)='SUPER_ADMIN' AND active=1 AND LOWER(TRIM(COALESCE(email,'')))<>LOWER(TRIM(?))",
                (email,),
            ).fetchall()
            if other_admins:
                raise RuntimeError("A different active Super Admin already exists. The single-admin policy prevents creating another account.")
            existing = c.execute(
                "SELECT employee_id,display_name,role,department,plant_codes_json,active,email FROM dashboard_users WHERE LOWER(TRIM(email))=LOWER(TRIM(?))",
                (email,),
            ).fetchall()
            if len(existing) > 1:
                raise RuntimeError("More than one account already uses this email. No changes were committed.")
            employee_id = str(existing[0]["employee_id"]) if existing else email
            key_owner = c.execute("SELECT email FROM dashboard_users WHERE employee_id=?", (employee_id,)).fetchone()
            if key_owner and str(key_owner["email"] or "").strip().lower() not in ("", email):
                raise RuntimeError("The selected account key belongs to a different email.")
            old_record = dict(existing[0]) if existing else None
            now = dt.datetime.now().isoformat(timespec="seconds")
            c.execute("""INSERT INTO dashboard_users(
                employee_id,display_name,role,department,plant_codes_json,active,updated_at,email)
                VALUES(?,?,?,?,?,1,?,?) ON CONFLICT(employee_id) DO UPDATE SET
                display_name=excluded.display_name, role=excluded.role,
                department=excluded.department, plant_codes_json=excluded.plant_codes_json,
                active=1, updated_at=excluded.updated_at, email=excluded.email""",
                (employee_id, str(existing[0]["display_name"] or "") if existing else "", "SUPER_ADMIN", "ALL", json.dumps(PLANTS), now, email))
            c.execute("UPDATE app_meta SET meta_value=CAST(meta_value AS INTEGER)+1 WHERE meta_key='config_revision'")
            meta = c.execute("SELECT meta_value FROM app_meta WHERE meta_key='config_revision'").fetchone()
            revision = int(meta["meta_value"]) if meta else 1
            c.execute("""INSERT INTO config_audit_log(
                revision,actor_employee_id,actor_role,action,changed_at,old_value,new_value)
                VALUES(?,?,?,?,?,?,?)""", (revision, employee_id, "BOOTSTRAP", "INITIAL_SUPER_ADMIN_PROVISIONED", now,
                json.dumps(old_record, ensure_ascii=False, default=str) if old_record else None,
                json.dumps({"employee_id":employee_id,"email":email,"role":"SUPER_ADMIN","department":"ALL","plant_codes":PLANTS,"active":1}, ensure_ascii=False)))
            c.commit()
            verified = c.execute("SELECT employee_id,role,active,plant_codes_json FROM dashboard_users WHERE LOWER(TRIM(email))=LOWER(TRIM(?))", (email,)).fetchone()
            if not verified or verified["role"] != "SUPER_ADMIN" or not verified["active"]:
                raise RuntimeError("Post-write verification failed. Contact IT before retrying.")
            print("SUCCESS: Super Admin provisioned in SQL Server.")
            print(f"Email: {email}\nRole: {verified['role']}\nPlants: {', '.join(json.loads(verified['plant_codes_json']))}")
            return 0
        except Exception:
            if getattr(c, "in_transaction", False):
                c.rollback()
            raise
        finally:
            c.close()
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
