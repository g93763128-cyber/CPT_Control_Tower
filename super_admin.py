#!/usr/bin/env python3
"""Safely provision the confirmed JSW AD email as the initial Control Tower Super Admin.

- Reads only JSW_DATA_DIR from the local .env (never prints or modifies .env).
- Makes a SQLite online backup before changing the access registry.
- Does not store an AD password or perform an LDAP bind.
- Idempotent: running it again updates the same email assignment.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_EMAIL = "gourav.kulaste@jsw.in"
PLANTS = ["1007", "1020", "1021", "9041", "9042", "1029", "1811"]


def resolve_database() -> Path:
    # Load .env if python-dotenv is installed. Do not print values.
    try:
        from dotenv import load_dotenv
        load_dotenv(BASE_DIR / ".env", override=True)
    except ImportError:
        pass

    raw = os.environ.get("JSW_DATA_DIR", "PO_Database")
    data_dir = Path(raw).expanduser()
    if not data_dir.is_absolute():
        data_dir = BASE_DIR / data_dir
    return data_dir.resolve() / "jsw_prpo.db"


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision the initial JSW Control Tower Super Admin.")
    parser.add_argument("--email", default=DEFAULT_EMAIL, help="Registered JSW AD email (default: confirmed admin email).")
    args = parser.parse_args()
    email = args.email.strip().lower()
    if not email or "@" not in email or any(ch.isspace() for ch in email):
        print("ERROR: Enter a valid JSW AD email address.")
        return 2

    db_path = resolve_database()
    if not db_path.is_file():
        print(f"ERROR: Database not found: {db_path}")
        print("Check JSW_DATA_DIR in your existing .env. No files were changed.")
        return 2

    backup_dir = BASE_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"jsw_prpo_before_super_admin_{stamp}.db"

    source = sqlite3.connect(str(db_path), timeout=60)
    source.row_factory = sqlite3.Row
    try:
        # Online backup is safe with a live WAL-mode SQLite database.
        backup = sqlite3.connect(str(backup_path))
        try:
            source.backup(backup)
        finally:
            backup.close()

        source.execute("PRAGMA busy_timeout=60000")
        source.execute("BEGIN IMMEDIATE")

        source.execute("""CREATE TABLE IF NOT EXISTS dashboard_users(
            employee_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT '',
            plant_codes_json TEXT NOT NULL DEFAULT '[]',
            active INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT ''
        )""")
        columns = {row["name"] for row in source.execute("PRAGMA table_info(dashboard_users)")}
        if "email" not in columns:
            source.execute("ALTER TABLE dashboard_users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
        source.execute("CREATE INDEX IF NOT EXISTS idx_dashboard_users_email ON dashboard_users(LOWER(email))")

        # Prefer the existing row for this email, retaining its employee_id.
        existing = source.execute(
            "SELECT employee_id, display_name, role, department, plant_codes_json, active, email "
            "FROM dashboard_users WHERE LOWER(TRIM(email))=LOWER(TRIM(?)) LIMIT 2",
            (email,),
        ).fetchall()
        if len(existing) > 1:
            raise RuntimeError("More than one account already uses this email. No account changes were committed.")
        employee_id = str(existing[0]["employee_id"]) if existing else email

        # Do not overwrite an unrelated account if the chosen key is already occupied.
        key_owner = source.execute(
            "SELECT email FROM dashboard_users WHERE employee_id=? LIMIT 1", (employee_id,)
        ).fetchone()
        if key_owner and str(key_owner["email"] or "").strip().lower() not in ("", email):
            raise RuntimeError("The selected account key belongs to a different email. No account changes were committed.")

        old_record = dict(existing[0]) if existing else None
        now = dt.datetime.now().isoformat(timespec="seconds")
        source.execute(
            """INSERT INTO dashboard_users(
                   employee_id,display_name,role,department,plant_codes_json,active,updated_at,email
               ) VALUES(?,?,?,?,?,1,?,?)
               ON CONFLICT(employee_id) DO UPDATE SET
                   display_name=excluded.display_name,
                   role=excluded.role,
                   department=excluded.department,
                   plant_codes_json=excluded.plant_codes_json,
                   active=1,
                   updated_at=excluded.updated_at,
                   email=excluded.email""",
            (employee_id, (str(existing[0]["display_name"] or "") if existing else ""), "SUPER_ADMIN", "ALL", json.dumps(PLANTS), now, email),
        )

        source.execute("""CREATE TABLE IF NOT EXISTS app_meta(
            meta_key TEXT PRIMARY KEY, meta_value TEXT NOT NULL
        )""")
        source.execute("""CREATE TABLE IF NOT EXISTS config_audit_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            revision INTEGER NOT NULL,
            actor_employee_id TEXT,
            actor_role TEXT,
            action TEXT NOT NULL,
            changed_at TEXT NOT NULL,
            old_value TEXT,
            new_value TEXT
        )""")
        meta = source.execute(
            "SELECT meta_value FROM app_meta WHERE meta_key='config_revision'"
        ).fetchone()
        revision = int(meta["meta_value"]) + 1 if meta else 1
        source.execute(
            """INSERT INTO app_meta(meta_key,meta_value) VALUES('config_revision',?)
               ON CONFLICT(meta_key) DO UPDATE SET meta_value=excluded.meta_value""",
            (str(revision),),
        )
        source.execute(
            """INSERT INTO config_audit_log(
                   revision,actor_employee_id,actor_role,action,changed_at,old_value,new_value
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                revision, employee_id, "BOOTSTRAP", "INITIAL_SUPER_ADMIN_PROVISIONED", now,
                json.dumps(old_record, ensure_ascii=False, default=str) if old_record else None,
                json.dumps({
                    "employee_id": employee_id, "email": email, "role": "SUPER_ADMIN",
                    "department": "ALL", "plant_codes": PLANTS, "active": 1
                }, ensure_ascii=False),
            ),
        )
        source.commit()

        verified = source.execute(
            """SELECT employee_id,display_name,role,department,plant_codes_json,active,email
               FROM dashboard_users WHERE LOWER(TRIM(email))=LOWER(TRIM(?))""",
            (email,),
        ).fetchone()
        if not verified or verified["role"] != "SUPER_ADMIN" or not verified["active"]:
            raise RuntimeError("Post-write verification failed. Restore the backup before retrying.")
        print("SUCCESS: Super Admin access has been provisioned.")
        print(f"Email: {email}")
        print(f"Role: {verified['role']}")
        print(f"Plants: {', '.join(json.loads(verified['plant_codes_json']))}")
        print(f"Database: {db_path}")
        print(f"Backup: {backup_path}")
        print("Next: restart run_server.py, then sign in using your JSW AD email and current AD password.")
        return 0
    except Exception as exc:
        if source.in_transaction:
            source.rollback()
        print(f"ERROR: {exc}")
        print(f"A pre-change backup was created at: {backup_path}")
        return 1
    finally:
        source.close()


if __name__ == "__main__":
    raise SystemExit(main())
