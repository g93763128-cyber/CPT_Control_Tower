from pathlib import Path

from app.main import app
from app.api.system import capabilities


def test_dashboard_does_not_expose_ariba_excel_import_api():
    route = next((r for r in app.routes if getattr(r, 'path', None) == '/api/admin/import-ariba'), None)
    assert route is None


def test_capabilities_identify_separate_administrator_importer():
    assert capabilities()['workbook_importer'] == 'separate_admin_side_cli_to_sql_server'


def test_dashboard_frontend_has_no_ariba_excel_import_controls_or_api_calls():
    root = Path(__file__).resolve().parents[1]
    html = (root / 'app' / 'static' / 'index.html').read_text(encoding='utf-8')
    js = (root / 'app' / 'static' / 'js' / 'dashboard.js').read_text(encoding='utf-8')
    assert 'Ariba Excel Import' not in html
    assert 'adminPaneImport' not in html
    assert 'aribaWorkbookFiles' not in html
    assert 'uploadAribaReports' not in js
    assert '/api/admin/import-ariba' not in js


