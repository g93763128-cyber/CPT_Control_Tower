import sqlite3
from app import legacy


def make_db():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('''
        CREATE TABLE supply_creator_master(creator_name TEXT PRIMARY KEY COLLATE NOCASE, status TEXT NOT NULL);
        CREATE TABLE pending_tasks(snapshot_id INTEGER, pr_number TEXT, pr_creator_name TEXT, pr_creator TEXT, task_owner TEXT);
        CREATE TABLE po_records(pr_number TEXT, pr_creator_name TEXT, pr_creator TEXT);
        CREATE TABLE snapshot_runs(id INTEGER PRIMARY KEY, report_date TEXT);
        INSERT INTO snapshot_runs(id,report_date) VALUES(1,'2026-12-10');
    ''')
    return c


def test_excluded_original_creator_and_current_task_owner_are_removed():
    c = make_db()
    c.execute("INSERT INTO supply_creator_master VALUES('Avi Singh','INACTIVE')")
    c.execute("INSERT INTO pending_tasks VALUES(1,'160001','Avi Singh','0001','Mahesh Todkar')")
    c.execute("INSERT INTO pending_tasks VALUES(1,'160002','Gourav Kulaste','0002','Avi Singh')")
    clause = legacy._supply_creator_exclusion_sql('p.')
    rows = c.execute(f"SELECT pr_number,task_owner FROM pending_tasks p WHERE {clause}").fetchall()
    assert rows == []


def test_exclusion_uses_retained_history_when_latest_creator_is_blank():
    c = make_db()
    c.execute("INSERT INTO supply_creator_master VALUES('Avi Singh','INACTIVE')")
    c.execute("INSERT INTO pending_tasks VALUES(1,'160003','Avi Singh','0001','Mahesh Todkar')")
    c.execute("INSERT INTO pending_tasks VALUES(1,'160003','','0001','Gourav Kulaste')")
    clause = legacy._supply_creator_exclusion_sql('p.')
    rows = c.execute(f"SELECT pr_number FROM pending_tasks p WHERE {clause}").fetchall()
    assert rows == []


def test_po_only_prs_are_excluded_using_po_creator_history():
    c = make_db()
    c.execute("INSERT INTO supply_creator_master VALUES('Dakshata Damaji Kothekar','INACTIVE')")
    c.execute("INSERT INTO po_records VALUES('084001','Dakshata Damaji Kothekar','0003')")
    c.execute("INSERT INTO po_records VALUES('084002','Kavita Sharma','0004')")
    clause = legacy._supply_creator_exclusion_sql('o.')
    rows = c.execute(f"SELECT pr_number FROM po_records o WHERE {clause} ORDER BY pr_number").fetchall()
    assert [r['pr_number'] for r in rows] == ['084002']


def test_unaliased_default_predicate_qualifies_outer_pending_table():
    c = make_db()
    c.execute("INSERT INTO supply_creator_master VALUES('Avi Singh','INACTIVE')")
    c.execute("INSERT INTO pending_tasks VALUES(1,'160010','Gourav Kulaste','0002','Mahesh Todkar')")
    c.execute("INSERT INTO pending_tasks VALUES(1,'160011','Tejas Narsale','0003','Avi Singh')")
    clause = legacy._supply_creator_exclusion_sql()
    rows = c.execute(f"SELECT pr_number FROM pending_tasks WHERE {clause} ORDER BY pr_number").fetchall()
    assert [r['pr_number'] for r in rows] == ['160010']


def test_po_pr_is_excluded_when_latest_task_owner_is_inactive():
    c = make_db()
    c.execute("INSERT INTO supply_creator_master VALUES('Avi Singh','INACTIVE')")
    c.execute("INSERT INTO po_records VALUES('160020','Gourav Kulaste','0002')")
    c.execute("INSERT INTO pending_tasks VALUES(1,'160020','Gourav Kulaste','0002','Avi Singh')")
    clause = legacy._supply_creator_exclusion_sql('o.')
    rows = c.execute(f"SELECT pr_number FROM po_records o WHERE {clause}").fetchall()
    assert rows == []
