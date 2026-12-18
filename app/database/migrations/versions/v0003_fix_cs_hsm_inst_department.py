"""Update plant 1007 storage location CS-HSM-INST (1284) department to SMS 1."""
from __future__ import annotations


def upgrade() -> None:
    from app.database.sqlserver import db
    from app.services.department_master import invalidate_department_cache

    with db() as conn:
        conn.execute(
            "UPDATE department_storage_master SET department='SMS 1' "
            "WHERE plant_code='1007' AND (storage_location_code='1284' OR storage_location_name='CS-HSM-INST')"
        )
        conn.execute(
            "UPDATE app_meta SET meta_value=CAST(CAST(meta_value AS INTEGER)+1 AS VARCHAR(64)) "
            "WHERE meta_key='config_revision'"
        )
    invalidate_department_cache()
