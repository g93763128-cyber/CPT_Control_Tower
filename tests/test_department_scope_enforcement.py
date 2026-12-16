import pytest
from fastapi import HTTPException
import app.legacy as legacy


def test_pending_query_department_scope_uses_approved_plant_storage_pairs():
    token = legacy._AUTH_USER.set({
        'role': 'USER_DEPARTMENT', 'department': 'BF1',
        'storage_location_pairs': [
            {'plant_code': '1007', 'storage_location_code': 'C001'},
            {'plant_code': '1020', 'storage_location_code': 'C002'},
        ],
    })
    try:
        where, args = [], []
        legacy._append_department_pair_scope(where, args, 'p.')
        assert len(where) == 1
        assert 'p.plant=? AND p.storage_location_code=?' in where[0]
        assert args == ['1007', 'C001', '1020', 'C002']
    finally:
        legacy._AUTH_USER.reset(token)


def test_po_query_department_scope_uses_pr_pending_task_mapping():
    token = legacy._AUTH_USER.set({'role': 'USER_DEPARTMENT', 'department': 'BF1'})
    try:
        where, args = [], []
        legacy._append_department_pair_scope(where, args, 'o.', po_table=True)
        sql = where[0]
        assert 'EXISTS (SELECT 1 FROM pending_tasks dept_pt' in sql
        assert 'JOIN department_storage_master dept_map' in sql
        assert 'dept_pt.pr_number=o.pr_number' in sql
        assert 'dept_pt.snapshot_id=o.snapshot_id' not in sql
        assert 'dept_pt.pr_number=o.pr_number' in sql
        assert args == ['BF1']
    finally:
        legacy._AUTH_USER.reset(token)


def test_department_user_without_approved_pairs_is_fail_closed():
    token = legacy._AUTH_USER.set({'role': 'USER_DEPARTMENT', 'department': 'BF1', 'storage_location_pairs': []})
    try:
        where, args = [], []
        legacy._append_department_pair_scope(where, args, 'p.')
        assert where == ['1=0']
        assert args == []
    finally:
        legacy._AUTH_USER.reset(token)


def test_na_unmapped_export_only_for_super_admin_and_all_department(monkeypatch):
    for role in ('SUPER_ADMIN', 'ALL_DEPARTMENT'):
        token = legacy._AUTH_USER.set({'role': role})
        try:
            monkeypatch.setattr(legacy, 'unmapped_prs', lambda *a, **k: {'report_date':'2026-12-14','total':0,'items':[]})
            response = legacy.unmapped_prs_xlsx()
            assert response.media_type == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        finally:
            legacy._AUTH_USER.reset(token)
    token = legacy._AUTH_USER.set({'role':'USER_DEPARTMENT','department':'BF1'})
    try:
        with pytest.raises(HTTPException) as exc:
            legacy.unmapped_prs_xlsx()
        assert exc.value.status_code == 403
    finally:
        legacy._AUTH_USER.reset(token)


def test_vertical_owner_endpoint_applies_department_pair_scope():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / 'app' / 'legacy.py').read_text(encoding='utf-8')
    start = source.index("@app.get('/api/vertical-owners')")
    end = source.index("@app.get('/api/unmapped-prs')", start)
    endpoint = source[start:end]
    assert "_append_department_pair_scope(where,args,'')" in endpoint
    assert "_append_department_pair_scope(po_where,po_args,'po_records.',po_table=True)" in endpoint


def test_data_quality_endpoint_applies_department_pair_scope():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / 'app' / 'legacy.py').read_text(encoding='utf-8')
    start = source.index("@app.get('/api/data-quality')")
    end = source.index("def _excel_safe", start)
    endpoint = source[start:end]
    assert "_append_department_pair_scope(where,args,'')" in endpoint


def test_data_quality_report_is_rendered_and_loaded_in_dashboard():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / 'app' / 'static'
    html = (root / 'index.html').read_text(encoding='utf-8')
    js = (root / 'js' / 'dashboard.js').read_text(encoding='utf-8')
    assert 'id="dataQualityReport"' in html
    assert 'id="qualitySummary"' in html and 'id="qualityRows"' in html
    assert 'loadQuality()' in js
    assert "'/api/data-quality?'" in js
