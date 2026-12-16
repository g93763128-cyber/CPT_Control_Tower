import pytest
from fastapi import HTTPException
import app.legacy as legacy

@pytest.mark.parametrize('role', ['SUPER_ADMIN', 'ALL_DEPARTMENT', 'USER_DEPARTMENT'])
def test_vertical_owner_export_allowed_for_all_department_roles(role, monkeypatch):
    token = legacy._AUTH_USER.set({'role': role})
    try:
        monkeypatch.setattr(legacy, 'export_xlsx', lambda *args, **kwargs: {'ok': True})
        result = legacy.vertical_owner_export_xlsx()
        assert result == {'ok': True}
    finally:
        legacy._AUTH_USER.reset(token)

def test_complete_vertical_workload_export_has_all_three_vertical_sheets(monkeypatch):
    from io import BytesIO
    from openpyxl import load_workbook

    calls = []
    def fake_records(**kwargs):
        calls.append(kwargs['vertical'])
        code = kwargs['vertical']
        return {'rows': [{
            'pr_number': {'CPT': '160000001', 'GBS': '160000002', 'LB': '160000003'}[code],
            'pr_value': 1000, 'pr_creator_name': 'Test Creator', 'business': 'JSW Steel Ltd.',
            'plant': '1007', 'location': 'Dolvi', 'current_stage': 'Workflow stage',
            'verticals': code, 'task_owners': 'Test Owner', 'tat_days': 5,
            'po_numbers': '', 'procurement_vertical': 'Supply'
        }]}

    monkeypatch.setattr(legacy, 'records', fake_records)
    token = legacy._AUTH_USER.set({'role': 'USER_DEPARTMENT', 'department': 'BF1', 'storage_location_pairs': [{'plant_code':'1007','storage_location_code':'C002'}]})
    try:
        response = legacy.vertical_workload_export_xlsx()
        import asyncio
        async def collect():
            return b''.join([chunk async for chunk in response.body_iterator])
        payload = asyncio.run(collect())
    finally:
        legacy._AUTH_USER.reset(token)

    workbook = load_workbook(BytesIO(payload), read_only=True)
    assert workbook.sheetnames == ['All Verticals', 'CPT', 'GBS', 'COMMERCIAL']
    assert calls == ['CPT', 'GBS', 'LB']
    assert workbook['All Verticals'].max_row == 6
    assert workbook['CPT'].max_row == 4
    assert workbook['GBS'].max_row == 4
    assert workbook['COMMERCIAL'].max_row == 4
    workbook.close()


def test_complete_vertical_workload_export_allowed_for_super_admin_and_all_department(monkeypatch):
    for role in ('SUPER_ADMIN', 'ALL_DEPARTMENT'):
        calls = []
        monkeypatch.setattr(legacy, 'records', lambda **kwargs: calls.append(kwargs['vertical']) or {'rows': []})
        token = legacy._AUTH_USER.set({'role': role})
        try:
            response = legacy.vertical_workload_export_xlsx()
            assert response.media_type == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            assert calls == ['CPT', 'GBS', 'LB']
        finally:
            legacy._AUTH_USER.reset(token)


def test_owner_drilldown_export_button_is_not_hidden_for_department_role():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / 'app' / 'static' / 'js' / 'dashboard.js').read_text(encoding='utf-8')
    assert "if(ownerExport) ownerExport.hidden=false;" in js
