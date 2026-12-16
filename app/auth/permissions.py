"""Canonical role vocabulary and authorization helpers."""
from enum import StrEnum


class Role(StrEnum):
    SUPER_ADMIN = 'SUPER_ADMIN'
    ALL_DEPARTMENT = 'ALL_DEPARTMENT'
    USER_DEPARTMENT = 'USER_DEPARTMENT'


# Backward compatibility for databases and clients created before the role
# vocabulary was aligned. New writes and API responses always use canonical names.
_ROLE_ALIASES = {
    'VIEWER': Role.ALL_DEPARTMENT.value,
    'DEPARTMENT_USER': Role.USER_DEPARTMENT.value,
    'ALL_DEPARTMENT': Role.ALL_DEPARTMENT.value,
    'USER_DEPARTMENT': Role.USER_DEPARTMENT.value,
    'SUPER_ADMIN': Role.SUPER_ADMIN.value,
}


def normalize_role(value: object) -> str:
    return _ROLE_ALIASES.get(str(value or '').strip().upper(), str(value or '').strip().upper())


WRITE_ROLES = {Role.SUPER_ADMIN.value}
ALL_DATA_ROLES = {Role.SUPER_ADMIN.value, Role.ALL_DEPARTMENT.value}


def can_manage_settings(user: dict | None) -> bool:
    return bool(user and normalize_role(user.get('role')) == Role.SUPER_ADMIN.value)


def can_view_all_data(user: dict | None) -> bool:
    return bool(user and normalize_role(user.get('role')) in ALL_DATA_ROLES)
