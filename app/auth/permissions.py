"""Central role vocabulary and authorization helpers."""
from enum import StrEnum

class Role(StrEnum):
    SUPER_ADMIN = 'SUPER_ADMIN'
    DEPARTMENT_USER = 'DEPARTMENT_USER'
    VIEWER = 'VIEWER'

WRITE_ROLES = {Role.SUPER_ADMIN.value}
ALL_DATA_ROLES = {Role.SUPER_ADMIN.value, Role.VIEWER.value}

def can_manage_settings(user: dict | None) -> bool:
    return bool(user and user.get('role') == Role.SUPER_ADMIN.value)

def can_view_all_data(user: dict | None) -> bool:
    return bool(user and user.get('role') in ALL_DATA_ROLES)
