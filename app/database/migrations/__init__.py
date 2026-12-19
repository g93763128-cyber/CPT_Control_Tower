"""Idempotent latest-schema bootstrap for JSW PR-to-PO Control Tower.

On startup, run_dashboard.py ensures all 11 required SQL Server tables and
performance indexes exist in the target database (CPTControlTower) with no
versioned migration history or manual schema sync required.
"""
from __future__ import annotations

CURRENT_SCHEMA_VERSION = 1


def assert_schema_current(conn) -> int:
    """Compatibility hook retained for verify_database_schema()."""
    return CURRENT_SCHEMA_VERSION


def ensure_latest_schema() -> dict:
    """Idempotently ensure the latest finalized tables and indexes exist."""
    from app.database.sqlserver import db
    from app.legacy import _create_database_schema

    _create_database_schema()
    with db() as conn:
        conn.execute_script(
            """
            CREATE INDEX IF NOT EXISTS idx_pending_snapshot_biz_plant ON pending_tasks(snapshot_id, business, plant);
            CREATE INDEX IF NOT EXISTS idx_po_snapshot_biz_pr ON po_records(snapshot_id, business, pr_number);
            CREATE TABLE IF NOT EXISTS emergency_cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                s_no INTEGER NULL,
                prr TEXT NULL,
                pr TEXT NULL,
                pr_creator_name TEXT NULL,
                prr_date TEXT NULL,
                pr_release_date TEXT NULL,
                requisitioner_name TEXT NULL,
                storage_location TEXT NULL,
                department TEXT NULL,
                material_code TEXT NULL,
                material_description TEXT NULL,
                pr_qty REAL NULL,
                pr_value REAL NULL,
                po_number TEXT NULL,
                po_status TEXT NULL,
                po_date TEXT NULL,
                vendor TEXT NULL,
                vendor_name TEXT NULL,
                plant TEXT NULL,
                purchase_group TEXT NULL,
                current_status TEXT NULL,
                updated_at TEXT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_emergency_pr ON emergency_cases(pr);
            CREATE INDEX IF NOT EXISTS idx_emergency_dept ON emergency_cases(department);
            CREATE INDEX IF NOT EXISTS idx_emergency_status ON emergency_cases(current_status);
            UPDATE department_storage_master
               SET department='SMS 1', mapping_status='CONFIRMED'
             WHERE storage_location_code='CS-HSM-INST' AND department<>'SMS 1';
            """
        )
    return {"current_version": CURRENT_SCHEMA_VERSION, "applied_now": [], "pending_count": 0, "migration_count": 0}


def run_migrations() -> dict:
    """Alias for ensure_latest_schema()."""
    return ensure_latest_schema()
