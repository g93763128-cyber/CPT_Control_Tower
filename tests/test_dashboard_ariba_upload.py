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


def test_standalone_importer_scans_configured_folder_and_accepts_explicit_files():
    root = Path(__file__).resolve().parents[1]
    script = (root / 'import_ariba_reports.py').read_text(encoding='utf-8')
    assert 'nargs="*"' in script
    assert 'JSW_ARIBA_SOURCE_DIR' in script
    assert 'PO_Database' in script
    assert 'import_report_file(path)' in script
    assert 'scan_po_database_folder' not in script


def test_importer_folder_scanning_is_separate_from_dashboard_and_loader():
    root = Path(__file__).resolve().parents[1]
    runner = (root / 'sql_loader' / 'runner.py').read_text(encoding='utf-8')
    assert 'scan_po_database_folder' not in runner
    assert 'JSW_ARIBA_SOURCE_DIR' not in runner
