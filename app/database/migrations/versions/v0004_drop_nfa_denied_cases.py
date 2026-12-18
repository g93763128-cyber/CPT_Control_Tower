"""Drop unused nfa_denied_cases table from SQL Server."""
from __future__ import annotations


def upgrade() -> None:
    from app.database.sqlserver import db

    with db() as conn:
        conn.execute("IF OBJECT_ID(N'dbo.nfa_denied_cases', N'U') IS NOT NULL DROP TABLE dbo.nfa_denied_cases")
