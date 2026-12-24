from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dashboard_summary_does_not_apply_pr_creator_filter():
    source = (ROOT / 'app' / 'legacy.py').read_text(encoding='utf-8')
    start = source.index("@app.get('/api/summary')")
    end = source.index("@app.get('/api/vertical-owners')", start)
    summary_source = source[start:end]
    assert 'add_creator_filter(' not in summary_source
    assert 'PR Creator is intentionally ignored here' in summary_source


def test_pr_creator_filter_is_removed_from_dashboard_but_creator_drilldown_remains_pr_search_only():
    html = (ROOT / 'app' / 'static' / 'index.html').read_text(encoding='utf-8')
    source = (ROOT / 'app' / 'static' / 'js' / 'dashboard.js').read_text(encoding='utf-8')
    assert 'id="pr_creatorMulti"' not in html
    assert 'PR CREATOR · OPTIONAL' not in html
    assert 'PR Creator is optional and applies only to PR Search' not in html
    assert "const filterKeys=['business','plant','location','sourcing','step','tat','task_owner','storage_location']" in source
    assert "function filterCreator(alias){selectedCreatorForReport=alias" in source
    assert "searchFilters.pr_creator=selectedCreatorForReport" in source
    assert "p.set('pr_creator',selectedCreatorForReport)" in source


def test_super_admin_can_manually_add_creator_and_soft_remove():
    html = (ROOT / 'app' / 'static' / 'index.html').read_text(encoding='utf-8')
    js = (ROOT / 'app' / 'static' / 'js' / 'dashboard.js').read_text(encoding='utf-8')
    backend = (ROOT / 'app' / 'legacy.py').read_text(encoding='utf-8')
    assert 'id="adminNewCreatorName"' in html
    assert 'id="adminAddCreator"' in html
    assert "api('/api/admin/supply/creators',{method:'POST'" in js
    assert "data-creator-action=\"INACTIVE\"" in js
    assert "@app.post('/api/admin/supply/creators')" in backend
    assert "@app.patch('/api/admin/supply/creators/{old_name}')" in backend


def test_creator_exclusion_uses_temp_table_and_is_not_invalidated_by_role_changes():
    backend = (ROOT / 'app' / 'legacy.py').read_text(encoding='utf-8')
    start = backend.index('def _fast_creator_exclusion_sql')
    end = backend.index('def _supply_creator_exclusion_sql', start)
    helper = backend[start:end]
    assert 'rev_key = (dr, inactive_names)' in helper
    assert 'CREATE TEMP TABLE IF NOT EXISTS excluded_supply_creator_prs' in helper
    assert 'NOT EXISTS (SELECT 1 FROM excluded_supply_creator_prs' in helper
    assert 'NOT IN (' not in helper


def test_creator_exclusion_queries_scale_without_expanding_inactive_names_into_sql(monkeypatch):
    from app import legacy

    class Result:
        def __init__(self, rows=()):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class FakeConnection:
        def __init__(self):
            self.queries = []
            self.batches = []

        def execute(self, sql, params=()):
            self.queries.append((sql, params))
            if "SELECT creator_name FROM supply_creator_master" in sql:
                return Result([(f"inactive {index}",) for index in range(2500)])
            if "FROM pending_tasks p" in sql or "FROM po_records o" in sql:
                return Result([("PR-1",)])
            return Result()

        def executemany(self, sql, rows):
            self.batches.append((sql, list(rows)))

    monkeypatch.setitem(legacy._INACTIVE_CREATOR_CACHE, "rev", None)
    monkeypatch.setitem(legacy._INACTIVE_CREATOR_CACHE, "excluded_prs", ())
    monkeypatch.setattr(legacy, "_dashboard_cache_revisions", lambda: (1, 2, 3))
    conn = FakeConnection()

    result = legacy._fast_creator_exclusion_sql(conn, "p.")

    creator_queries = [
        sql for sql, _ in conn.queries
        if "JOIN inactive_supply_creator_names" in sql
    ]
    assert len(creator_queries) == 3
    assert all(" IN (" not in sql for sql in creator_queries)
    assert all(not params for sql, params in conn.queries if sql in creator_queries)
    name_batch = next(rows for sql, rows in conn.batches if "inactive_supply_creator_names" in sql)
    assert len(name_batch) == 2500
    assert result.endswith("excluded_creator.pr_number=p.pr_number)")


def test_movement_creator_filter_uses_temp_table_for_large_cohorts():
    from app import legacy

    class FakeConnection:
        def __init__(self):
            self.batches = []

        def execute(self, sql):
            return sql

        def executemany(self, sql, rows):
            self.batches.append((sql, list(rows)))

    where = []
    conn = FakeConnection()
    names = "|".join(f"Creator {index}" for index in range(2500))

    legacy._add_pr_creator_name_temp_filter(conn, where, names)

    assert where == [
        "EXISTS (SELECT 1 FROM requested_pr_creator_names requested_creator "
        "WHERE requested_creator.creator_name=pr_creator_name)"
    ]
    assert len(conn.batches[0][1]) == 2500
    assert " IN (" not in where[0]


def test_settings_no_longer_contains_visible_dashboard_filter_panel_and_quick_location_is_shared():
    html = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    js = (ROOT / "app/static/js/dashboard.js").read_text(encoding="utf-8")
    assert 'id="locationQuickScope"' in html
    assert "plantChart.insertBefore(quickScope,plantChart.querySelector('#plantBars'))" in js
    assert "if(filters&&legacyFilters)legacyFilters.appendChild(filters)" in js
    assert "window.jswCanQuickLocation=admin||viewer" in js
    assert "window.currentWorkspaceTab" in js


def test_discovered_creator_is_active_by_default_and_can_be_excluded_without_add_to_master():
    js = (ROOT / "app/static/js/dashboard.js").read_text(encoding="utf-8")
    backend = (ROOT / "app/legacy.py").read_text(encoding="utf-8")
    assert 'data-creator-action="INACTIVE"' in js
    assert "Add to master" not in js
    assert "status='ACTIVE' WHERE status='PENDING'" in backend
    assert "VALUES(?,'ACTIVE','ARIBA_DISCOVERY',?,?)" in backend
    assert "ON CONFLICT(creator_name) DO UPDATE SET updated_at=excluded.updated_at" in backend
    assert "either the original PR Creator or current workflow Task Owner" in js


def test_creator_discovery_uses_valid_po_schema_and_joins_pending_storage_mapping():
    backend = (ROOT / "app" / "legacy.py").read_text(encoding="utf-8")
    start = backend.index("def _refresh_supply_creator_discovery")
    end = backend.index("@app.get('/api/admin/supply/creators')", start)
    helper = backend[start:end]
    assert "FROM po_records po" in helper
    assert "pt.storage_location" in helper
    assert "po.storage_location" not in helper
    assert "po.snapshot_id=?" in helper
    assert "creator_discovery_snapshot_id" in helper


def test_creator_list_get_is_cached_and_refresh_is_explicit():
    backend = (ROOT / "app" / "legacy.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "js" / "dashboard.js").read_text(encoding="utf-8")
    start = backend.index("@app.get('/api/admin/supply/creators')")
    end = backend.index("@app.post('/api/admin/supply/creators')", start)
    endpoint = backend[start:end]
    assert "_refresh_supply_creator_discovery(c, force=False)" in endpoint
    assert "@app.post('/api/admin/supply/creators/refresh')" in endpoint
    assert "api('/api/admin/supply/creators/refresh',{method:'POST'})" in js


def test_quick_location_view_is_inside_dashboard_plant_chart_and_not_other_tabs():
    js = (ROOT / "app" / "static" / "js" / "dashboard.js").read_text(encoding="utf-8")
    assert "const plantChart=main.querySelector('#plantBars')?.closest('.panel')" in js
    assert "plantChart.insertBefore(quickScope,plantChart.querySelector('#plantBars'))" in js
    assert "window.currentWorkspaceTab==='overview'" in js
    assert "window.jswCanQuickLocation=admin||viewer" in js
