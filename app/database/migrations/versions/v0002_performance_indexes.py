"""Add composite indexes for fast Supply dashboard filtering in SQL Server."""
from __future__ import annotations


def upgrade() -> None:
    from app.database.sqlserver import db

    with db() as conn:
        conn.execute_script(
            """
            CREATE INDEX IF NOT EXISTS idx_pending_snapshot_biz_plant ON pending_tasks(snapshot_id, business, plant);
            CREATE INDEX IF NOT EXISTS idx_po_snapshot_biz_pr ON po_records(snapshot_id, business, pr_number);
            """
        )
