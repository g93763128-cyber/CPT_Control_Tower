from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_database_archive_is_not_exposed_in_dashboard_navigation_or_markup():
    html = (ROOT / 'app/static/index.html').read_text(encoding='utf-8')
    assert 'data-tab="data"' not in html
    assert 'id="data"' not in html
    assert 'Historical report archive' not in html
    assert 'Scan folder / Import reports' not in html


def test_dashboard_workspace_does_not_create_database_tab():
    js = (ROOT / 'app/static/js/dashboard.js').read_text(encoding='utf-8')
    assert "makeView('data')" not in js
    assert "views.data.appendChild" not in js
    assert "historyRows" not in js
