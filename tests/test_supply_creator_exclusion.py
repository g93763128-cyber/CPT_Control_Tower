from app import legacy


def test_excluded_original_creator_and_current_task_owner_are_qualified():
    clause = legacy._supply_creator_exclusion_sql('p.')
    assert "NOT EXISTS" in clause
    assert "p.pr_creator_name" in clause
    assert "p.pr_number" in clause
    assert "ownerp.task_owner" in clause


def test_exclusion_checks_retained_pending_and_po_history():
    clause = legacy._supply_creator_exclusion_sql('p.')
    assert "FROM pending_tasks histp" in clause
    assert "FROM po_records histo" in clause
    assert "histp.pr_number=p.pr_number" in clause
    assert "histo.pr_number=p.pr_number" in clause


def test_po_only_prs_are_excluded_using_po_alias():
    clause = legacy._supply_creator_exclusion_sql('o.')
    assert "o.pr_creator_name" in clause
    assert "o.pr_number" in clause
    assert "o.pr_creator" in clause


def test_unaliased_default_predicate_qualifies_outer_pending_table():
    clause = legacy._supply_creator_exclusion_sql()
    assert "pending_tasks.pr_creator_name" in clause
    assert "pending_tasks.pr_number" in clause
