import asyncio
import json
from starlette.requests import Request
from fastapi import HTTPException
import app.legacy as legacy
from app.auth.permissions import normalize_role


def _request(payload):
    body = json.dumps(payload).encode()
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {'type': 'http.request', 'body': body, 'more_body': False}
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    return Request(
        {'type': 'http', 'method': 'POST', 'path': '/api/admin/users', 'headers': [(b'content-type', b'application/json')]},
        receive,
    )


def test_admin_save_user_requires_valid_email_and_non_super_admin_role():
    token = legacy._AUTH_USER.set({'role': 'SUPER_ADMIN', 'employeeId': '1105520'})
    try:
        try:
            asyncio.run(legacy.admin_save_user(_request({'email': 'invalid', 'role': 'ALL_DEPARTMENT'})))
        except HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError('Invalid email was accepted')

        try:
            asyncio.run(legacy.admin_save_user(_request({'email': 'a@jsw.in', 'role': 'SUPER_ADMIN'})))
        except HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError('SUPER_ADMIN creation via admin_save_user was accepted')
    finally:
        legacy._AUTH_USER.reset(token)


def test_legacy_role_values_normalize_to_canonical_names():
    assert normalize_role('VIEWER') == 'ALL_DEPARTMENT'
    assert normalize_role('DEPARTMENT_USER') == 'USER_DEPARTMENT'
    assert normalize_role('SUPER_ADMIN') == 'SUPER_ADMIN'
