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
import sys

BASE_DIR = Path(__file__).resolve().parent
PLANTS = ["1007", "1020", "1021", "9041", "9042", "1029", "1811"]


def main() -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv(BASE_DIR / ".env", override=True)
    except ImportError:
        pass
    parser = argparse.ArgumentParser(description="Provision the initial JSW Control Tower Super Admin in SQL Server.")
    parser.add_argument("--email", required=True, help="Registered JSW AD email for the initial Super Admin.")
    args = parser.parse_args()
    email = args.email.strip().lower()
    if not email or "@" not in email or any(ch.isspace() for ch in email):
        print("ERROR: Enter a valid JSW AD email address.")
        return 2

    try:
        from app.database.sqlserver import connect
        c = connect()
        try:
            c.execute("""CREATE TABLE IF NOT EXISTS dashboard_users(
                employee_id TEXT PRIMARY KEY, display_name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL, department TEXT NOT NULL DEFAULT '',
                plant_codes_json TEXT NOT NULL DEFAULT '[]', active INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL, email TEXT NOT NULL DEFAULT '')""")
            c.execute("CREATE INDEX IF NOT EXISTS idx_dashboard_users_email ON dashboard_users(LOWER(email))")
            c.execute("""CREATE TABLE IF NOT EXISTS app_meta(
                meta_key TEXT PRIMARY KEY, meta_value TEXT NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS config_audit_log(
                id INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER NOT NULL,
                actor_employee_id TEXT, actor_role TEXT, action TEXT NOT NULL,
                changed_at TEXT NOT NULL, old_value TEXT, new_value TEXT)""")

            other_admins = c.execute(
                "SELECT email FROM dashboard_users WHERE UPPER(role)='SUPER_ADMIN' AND active=1 AND LOWER(TRIM(email))<>LOWER(TRIM(?))",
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
            meta = c.execute("SELECT meta_value FROM app_meta WHERE meta_key='config_revision'").fetchone()
            revision = int(meta["meta_value"]) + 1 if meta else 1
            c.execute("""INSERT INTO app_meta(meta_key,meta_value) VALUES('config_revision',?)
                ON CONFLICT(meta_key) DO UPDATE SET meta_value=excluded.meta_value""", (str(revision),))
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
