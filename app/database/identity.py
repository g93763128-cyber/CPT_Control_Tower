"""Identity-to-application-user contract; AD identity never grants a role by itself."""
from dataclasses import dataclass

@dataclass(frozen=True)
class ApplicationAccess:
    employee_id: str
    role: str
    department: str | None
    plants: tuple[str, ...]
    active: bool

def resolve_access(conn, identity_values: list[str]) -> ApplicationAccess | None:
    """Resolve only pre-provisioned users; caller supplies a DB-API connection."""
    for identity in identity_values:
        row = conn.execute('''SELECT employee_id, role, department, plants_json, is_active
                              FROM app_users WHERE LOWER(login_identity)=LOWER(?) LIMIT 1''', (identity,)).fetchone()
        if row:
            import json
            if not bool(row['is_active']):
                return None
            return ApplicationAccess(str(row['employee_id']), str(row['role']), row['department'],
                                     tuple(json.loads(row['plants_json'] or '[]')), True)
    return None
