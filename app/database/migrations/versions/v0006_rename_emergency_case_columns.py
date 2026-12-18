"""Rename emergency case fields to match the current source workbook."""
from __future__ import annotations


def upgrade() -> None:
    from app.database.sqlserver import db

    # Keep data in place and tolerate databases where the source columns have
    # already been renamed manually. SQL Server updates dependent indexes when
    # a column is renamed.
    renames = (
        ("tracking_number", "prr"),
        ("pr_number", "pr"),
        ("pr_date", "prr_date"),
        ("material", "material_code"),
        ("total_pr_value", "pr_value"),
    )
    with db() as conn:
        for old_name, new_name in renames:
            conn.execute_script(
                f"""
                IF COL_LENGTH(N'dbo.emergency_cases', N'{old_name}') IS NOT NULL
                   AND COL_LENGTH(N'dbo.emergency_cases', N'{new_name}') IS NULL
                    EXEC sys.sp_rename N'dbo.emergency_cases.{old_name}', N'{new_name}', N'COLUMN';
                """
            )
