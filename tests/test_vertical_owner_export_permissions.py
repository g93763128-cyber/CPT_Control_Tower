import pytest
from fastapi import HTTPException
import app.legacy as legacy

@pytest.mark.parametrize('role', ['SUPER_ADMIN', 'VIEWER'])
def test_vertical_owner_export_allowed_for_all_department_roles(role, monkeypatch):
    token = legacy._AUTH_USER.set({'role': role})
    try:
        monkeypatch.setattr(legacy, 'export_xlsx', lambda *args, **kwargs: {'ok': True})
        result = legacy.vertical_owner_export_xlsx()
        assert result == {'ok': True}
    finally:
        legacy._AUTH_USER.reset(token)

def test_vertical_owner_export_denied_for_department_user():
    token = legacy._AUTH_USER.set({'role': 'DEPARTMENT_USER'})
    try:
        with pytest.raises(HTTPException) as exc:
            legacy.vertical_owner_export_xlsx()
        assert exc.value.status_code == 403
    finally:
        legacy._AUTH_USER.reset(token)
