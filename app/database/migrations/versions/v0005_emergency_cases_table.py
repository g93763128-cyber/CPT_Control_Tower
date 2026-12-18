"""Create dbo.emergency_cases table for Emergency FY PR-to-PO tracking."""
from __future__ import annotations


def upgrade() -> None:
    from app.database.sqlserver import db

    with db() as conn:
        conn.execute_script(
            """
            CREATE TABLE IF NOT EXISTS emergency_cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                s_no INTEGER,
                tracking_number TEXT,
                pr_number TEXT,
                pr_creator_name TEXT,
                pr_date TEXT,
                pr_release_date TEXT,
                requisitioner_name TEXT,
                storage_location TEXT,
                department TEXT,
                material TEXT,
                material_description TEXT,
                pr_qty REAL,
                total_pr_value REAL,
                po_number TEXT,
                po_status TEXT,
                po_date TEXT,
                vendor TEXT,
                vendor_name TEXT,
                plant TEXT,
                purchase_group TEXT,
                current_status TEXT,
                updated_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_emergency_pr ON emergency_cases(pr_number);
            CREATE INDEX IF NOT EXISTS idx_emergency_dept ON emergency_cases(department);
            CREATE INDEX IF NOT EXISTS idx_emergency_status ON emergency_cases(current_status);
            """
        )
